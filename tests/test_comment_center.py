"""仅使用隔离库、模拟平台响应和本机假模型，不访问真实账号。"""

import json
import time

import pytest
from test_publisher import main

import comment_ai  # isort: skip
import comment_catalog  # isort: skip
import comment_center  # isort: skip
import comment_feed  # isort: skip
import comments  # isort: skip
import publisher_mcp as mcp  # isort: skip
from comment_pages import Comment  # isort: skip

pytest_plugins = ["test_publisher"]
BV = "BV12345678ab"
DY = "1234567890123456789"
XHS = "ab" * 12


def submission(s, k, title, check=False):
    form = json.dumps({"title": title, "desc": "这是单条视频简介", "tags": ["演示"]})
    task = s.db.execute(
        "INSERT INTO tasks VALUES(NULL,?,'digest',?,'',0,?,'running','',?)",
        (k, form, int(check), time.time()),
    ).lastrowid
    s.change(task, "submitted", "已提交")
    return task


@pytest.mark.parametrize("key,video", [("dy", DY), ("xhs", XHS), ("bili", BV)])
def test_publish_bind(service, key, video):
    title = "安装教程"
    ident = submission(service, key, title)
    assert service.rows("SELECT task FROM publish_watch") == [{"task": ident}]
    item_title = title + " 这是单条视频简介 #演示" if key == "dy" else title
    service.comments.store.add(key, [(video, item_title, "旧背景")])
    row = service.action({"op": "comment_status"})[0]
    assert row["published"] == ident and not row["enabled"]
    assert row["rules"]["context"] == "安装教程\n这是单条视频简介\n#演示"
    service.action(
        {
            "op": "comment_save",
            "platform": key,
            "url": video,
            "id": row["id"],
            "rules": {"context": "保留"},
        }
    )
    service.comments.store.add(key, [(video, item_title, "新简介")])
    assert service.action({"op": "comment_status"})[0]["rules"]["context"] == "保留"


def test_ambiguous_and_rehearsal(service):
    submission(service, "dy", "同名")
    submission(service, "dy", "检查", True)
    service.comments.store.add(
        "dy", [(DY, "同名", "1"), ("2" * 19, "同名", "2"), ("3" * 19, "检查", "3")]
    )
    assert not service.rows("SELECT * FROM published_links")
    assert len(service.rows("SELECT * FROM publish_watch")) == 1


def test_feed_threads_and_unknown(service):
    now = time.time()

    def entry(cid, mid, root):
        return {
            "bvid": BV,
            "rpid": cid,
            "root": root,
            "type": 1,
            "member": {"mid": mid, "uname": "文字昵称"},
            "ctime": now - 5,
            "content": {"message": "示例正文"},
        }

    group = comment_center.bili_rows([entry(10, 8, 0), entry(11, 9, 10)], "9")
    row = {"platform": "bili", "video": BV, "since": now - 8}
    for _ in range(2):
        service.comments.store.ingest(row, group[BV], "9")
    args = (service.rows, comments.protect)
    assert comment_feed.feed(*args, query="示例正文")["counts"] == {
        "handled": 1,
        "thread": 1,
    }
    assert comment_feed.feed(*args, parent="10")["rows"][0]["cid"] == "11"
    assert not comment_feed.feed(*args, status="unreplied")["rows"]
    assert comment_feed.statistics(service.rows)["total"] == 2
    assert (
        "文字昵称".encode()
        not in service.rows("SELECT author FROM comment_people")[0]["author"]
    )


def test_mcp_no_send(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    root = tmp_path / "local.videopublisher.desktop/publisher"
    app = main.Service(root)
    try:
        app.state("dy", "已连接")
        app.comments.store.add("dy", [(DY, "标题", "只支持电脑端")])
        row = app.rows("SELECT * FROM monitors")[0]
        app.comments.store.ingest(
            row, [Comment("1", time.time() - 5, "支持手机吗", "g", "观众", False)], "me"
        )
        assert mcp.list_my_videos("dy")[0]["video"] == DY
        assert mcp.search_comments("手机")["rows"][0]["cid"] == "1"

        def local(path, body=None):
            if path == "/api/tags":
                return {"models": [{"name": "demo"}, {"name": "other:cloud"}]}
            assert "只支持电脑端" in body["messages"][0]["content"]
            return {"done": True, "message": {"content": '{"reply":"只支持电脑哦"}'}}

        monkeypatch.setattr(comment_ai, "local_request", local)
        assert mcp.list_local_models() == ["demo"]
        assert mcp.preview_reply("dy", DY, "1", "demo") == {
            "reply": "只支持电脑哦",
            "sent": False,
        }
        assert mcp.sync_comments("dy")["requested"] > 0
        monkeypatch.setattr(comment_center, "sync", lambda *a, **kw: "只读完成")
        app.tick()
        for _ in range(100):
            if not app.active:
                break
            time.sleep(0.01)
        assert mcp.get_sync_status("dy")[0]["note"] == "只读完成"
        assert not app.rows("SELECT * FROM comment_receipts")
        assert not app.rows("SELECT * FROM monitors WHERE enabled=1")
    finally:
        app.db.close()


def test_catalog_dates_and_repeated_sync(service):
    stamp = 1797609716
    assert comment_catalog.publication_time("2026-12-18 23:57") == 1797609420
    assert comment_catalog.publication_time("无", 0) is None
    dy = {"items": [{"id": DY, "video_info": {"duration": 1}, "create_time": stamp}]}
    xhs = {
        "data": {
            "notes": [
                {
                    "id": XHS,
                    "video_info": {"duration": 1},
                    "time": "2026-12-18 23:57",
                    "visible_time": stamp * 1000,
                }
            ]
        }
    }
    bili = {
        "data": {"arc_audits": [{"Archive": {"bvid": BV, "ptime": stamp, "ctime": 1}}]}
    }
    for key, data in [("dy", dy), ("xhs", xhs), ("bili", bili)]:
        assert next(iter(comment_catalog.extract(key, data)))[-1] == stamp
    store = service.comments.store
    newer = "2" * 19
    unknown = "3" * 19
    store.add(
        "dy",
        [
            (newer, "新", "原背景", stamp),
            (DY, "旧", "旧背景", stamp - 90),
            (unknown, "待同步", ""),
        ],
    )
    store.add("dy", [(newer, "新", "更新", None)])
    state = service.action({"op": "comment_status"})
    assert [v["video"] for v in state] == [newer, DY, unknown]
    assert (
        state[0]["rules"]["context"] == "原背景" and state[0]["published_at"] == stamp
    )
    assert state[-1]["published_at"] is None
    store.add("dy", [(unknown, "待同步", "", stamp + 10)])
    assert service.action({"op": "comment_status"})[0]["video"] == unknown


def test_per_video_pages(service):
    other = "2" * 19
    for video in [DY, other]:
        service.comments.store.ingest(
            {"platform": "dy", "video": video, "since": time.time()},
            [Comment(str(i), 1000 + i, video, "u", "读者", False) for i in range(7)],
            "owner",
        )
    pages = [
        service.action(
            {"op": "comment_video_page", "platform": "dy", "video": DY, "page": n}
        )
        for n in range(3)
    ]
    assert [len(p["rows"]) for p in pages] == [3, 3, 1]
    assert [p["more"] for p in pages] == [True, True, False]
    assert [c["cid"] for p in pages for c in p["rows"]] == list("6543210")
    assert all(
        c["author"] == "读者" and c["body"] == DY for p in pages for c in p["rows"]
    )


def test_local_analysis(monkeypatch):
    monkeypatch.setattr(comment_ai, "local_models", lambda: ["local"])

    def analyze(path, data):
        assert path == "/api/chat" and data["model"] == "local"
        assert "安装" in data["messages"][1]["content"]
        return {"done": True, "message": {"content": "安装相关问题"}}

    monkeypatch.setattr(comment_ai, "local_request", analyze)
    assert comment_ai.analyze("local", ["安装教程在哪？"]) == "安装相关问题"
    with pytest.raises(main.Problem):
        comment_ai.analyze("local", ["文本"] * 31)


def test_stop_backfill(service, monkeypatch):
    def read(*args, stop, **kwargs):
        assert stop.wait(3)
        return "已停止"

    monkeypatch.setattr(comment_center, "sync", read)
    service.action({"op": "comment_backfill"})
    assert service.action({"op": "comment_providers"})["backfill"]
    service.action({"op": "comment_stop_backfill"})
    for _ in range(200):
        if not service.active:
            break
        time.sleep(0.01)
    meta = service.action({"op": "comment_providers"})
    assert not meta["backfill"] and meta["inbox"]["bili"]["note"] == "已停止"
    assert not service.rows("SELECT * FROM comment_receipts")


def test_local_protocol(service, monkeypatch):
    ident = service.action(
        {
            "op": "comment_provider_save",
            "protocol": "ollama",
            "name": "本机",
            "base": "https://example.org",
            "secret": "discard",
            "model": "demo",
        }
    )
    server = service.comments.store.server(ident)
    assert server["secret"] == b"" and server["base"] == comment_ai.LOCAL
    monkeypatch.setattr(comment_ai, "local_models", list)
    with pytest.raises(main.Problem, match="未找到本地"):
        service.comments.store.generate(
            {"context": "背景", "instruction": "简短", "provider": ident}, "hi"
        )
