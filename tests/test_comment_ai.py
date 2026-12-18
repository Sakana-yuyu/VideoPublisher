"""使用模拟的 HTTPS 连接核对各中转协议。不连接真实服务。"""

import json

import pytest
from test_publisher import Problem

import comment_ai as ai  # isort: skip

TEXT = '{"reply":"目前仅支持电脑端哦。"}'


@pytest.mark.parametrize(
    "protocol,path,header,reply",
    [
        (
            "chat",
            "/v1/chat/completions",
            "Authorization",
            {"choices": [{"message": {"content": TEXT}, "finish_reason": "stop"}]},
        ),
        (
            "responses",
            "/v1/responses",
            "Authorization",
            {
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": TEXT}],
                    }
                ],
            },
        ),
        (
            "claude",
            "/v1/messages",
            "x-api-key",
            {"stop_reason": "end_turn", "content": [{"type": "text", "text": TEXT}]},
        ),
        (
            "gemini",
            "/v1/models/demo:generateContent",
            "x-goog-api-key",
            {
                "candidates": [
                    {"finishReason": "STOP", "content": {"parts": [{"text": TEXT}]}}
                ]
            },
        ),
    ],
)
def test_generation(monkeypatch, protocol, path, header, reply):
    class Connection:
        def __init__(self, host, port, timeout):
            assert host == "example.org"

        def request(self, method, endpoint, body, headers):
            assert method == "POST" and endpoint == path
            assert headers[header].endswith("test-secret")
            assert "test-secret" not in body.decode() and "手机" in body.decode()
            assert "只支持电脑端" in body.decode()

        def getresponse(self):
            return self

        status = 200

        def read(self, size):
            return json.dumps(reply).encode()

        def close(self):
            pass

    monkeypatch.setattr(ai.http.client, "HTTPSConnection", Connection)
    cfg = {"context": "只支持电脑端", "instruction": "直接", "provider": 1}
    server = {"protocol": protocol, "model": "demo", "base": "https://example.org/v1"}
    assert (
        ai.generate(cfg, "手机上能用吗？", server, "test-secret")
        == "目前仅支持电脑端哦。"
    )


@pytest.mark.parametrize(
    "text", ["", "多行\n内容", "密码1234", "https://example.com", "长" * 121]
)
def test_reject(text):
    assert (
        ai.parse(
            "chat", {"choices": [{"message": {"content": json.dumps({"reply": text})}}]}
        )
        is None
    )


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"choices": []},
        {"choices": [{"finish_reason": "length", "message": {"content": TEXT}}]},
    ],
)
def test_invalid(bad):
    with pytest.raises(Problem):
        ai.parse("chat", bad)


@pytest.mark.parametrize(
    "base",
    [
        "http://example.org",
        "https://user@example.org",
        "https://example.org?key=x",
        "https://example.org/#x",
    ],
)
def test_unsafe_address(base):
    with pytest.raises(Problem):
        ai.settings({"name": "测试", "protocol": "chat", "model": "demo", "base": base})
