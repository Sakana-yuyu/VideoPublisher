"""静默同步、重启恢复及模型目录，使用隔离库和模拟服务。"""

import json
import time

import pytest
from test_publisher import main, wait

import comment_ai  # isort: skip
import comment_center  # isort: skip

pytest_plugins = ["test_publisher"]


def test_restart(tmp_path):
    app = main.Service(tmp_path)
    app.state("dy", "已连接")
    app.state("bili", "检测中")
    app.state("xhs", "请重新登录")
    app.action({"op": "comment_interval", "minutes": 30})
    app.db.close()
    other = main.Service(tmp_path)
    try:
        assert other.action({"op": "status"})["accounts"] == {
            "dy": "已连接",
            "bili": "待检测",
            "xhs": "请重新登录",
        }
        assert other.action({"op": "comment_providers"})["minutes"] == 30
    finally:
        other.db.close()


def test_read_only_timer(service, monkeypatch):
    calls = []

    def sync(app, key, show, progress, **kwargs):
        calls.append((key, show))
        return "已归档"

    monkeypatch.setattr(comment_center, "sync", sync)
    assert service.comments.minutes == 10
    service.state("xhs", "未登录")
    service.state("dy", "待检测")
    service.state("bili", "请重新登录")
    service.comments.next_poll = 0
    service.active.add("dy")
    service.tick()
    assert not calls
    service.active.clear()
    service.comments.next_poll = 0
    service.tick()
    wait(service)
    assert calls == [("dy", False)]
    assert service.action({"op": "status"})["accounts"]["dy"] == "已连接"
    service.comments.next_poll = 0
    service.tick()
    wait(service)
    assert len(calls) == 1
    service.db.execute("UPDATE sync_state SET checked=0")
    service.action({"op": "comment_interval", "minutes": 0})
    service.tick()
    wait(service)
    assert len(calls) == 1
    with pytest.raises(main.Problem):
        service.action({"op": "comment_interval", "minutes": -1})
    service.action({"op": "comment_interval", "minutes": 5})
    service.tick()
    wait(service)
    service.action({"op": "comment_sync_inbox", "platform": "dy", "show": True})
    wait(service)
    assert calls == [("dy", False)] * 3
    assert not service.rows("SELECT * FROM comment_receipts")
    assert not service.rows("SELECT * FROM monitors WHERE enabled=1")


@pytest.mark.parametrize(
    "protocol,header",
    [
        ("chat", "Authorization"),
        ("responses", "Authorization"),
        ("claude", "x-api-key"),
        ("gemini", "x-goog-api-key"),
    ],
)
def test_discovery(monkeypatch, protocol, header):
    paths = []

    class Connection:
        status = 200

        def __init__(self, host, port, timeout):
            assert host == "example.org"

        def request(self, method, path, body, headers):
            assert method == "GET" and body is None
            assert headers[header].endswith("demo-key")
            paths.append(path)

        def getresponse(self):
            return self

        def read(self, size):
            if protocol == "gemini":
                data = {
                    "models": [
                        {"name": "models/demo"},
                        {
                            "name": "models/embed",
                            "supportedGenerationMethods": ["embedContent"],
                        },
                    ]
                }
                if len(paths) == 1:
                    data["nextPageToken"] = "next"
            else:
                data = {"data": [{"id": "demo"}, {"id": "demo"}, {"id": "bad id"}]}
                if protocol == "claude" and len(paths) == 1:
                    data.update(has_more=True, last_id="next")
            return json.dumps(data).encode()

        def close(self):
            pass

    monkeypatch.setattr(comment_ai.http.client, "HTTPSConnection", Connection)
    assert comment_ai.discover(protocol, "https://example.org/v1", "demo-key") == [
        "demo"
    ]
    assert paths[0] == "/v1/models"
    if protocol == "gemini":
        assert paths[1] == "/v1/models?pageToken=next"
    if protocol == "claude":
        assert paths[1] == "/v1/models?after_id=next"


def test_saved_secret_scope(service, monkeypatch):
    info = {
        "op": "comment_provider_save",
        "protocol": "chat",
        "name": "示例",
        "model": "demo",
        "base": "https://example.org/v1",
        "secret": "demo-key",
    }
    ident = service.action(info)
    info.update(op="comment_models", id=ident, version=1, secret="")
    calls = []

    def discover(*args):
        calls.append(args)
        return ["demo"]

    monkeypatch.setattr(comment_ai, "discover", discover)
    for changed in (
        {"base": "https://other.example/v1"},
        {"protocol": "responses"},
        {"version": 2},
    ):
        with pytest.raises(main.Problem):
            service.action({**info, **changed})
    job = service.action(info)
    for _ in range(100):
        result = service.action({"op": "comment_models_result", "job": job})
        if result:
            break
        time.sleep(0.01)
    assert result == {"models": ["demo"]}
    assert calls == [("chat", "https://example.org/v1", "demo-key")]
    assert "demo-key" not in str(service.action({"op": "comment_providers"}))
