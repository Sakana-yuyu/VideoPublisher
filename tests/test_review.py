"""人工审核只使用隔离库、假回复框和模拟回执。"""

import time
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace

import pytest
from test_publisher import Problem, main, wait

import comment_review  # isort: skip
from comment_pages import Comment  # isort: skip

pytest_plugins = ["test_publisher"]
VIDEOS = {"dy": "1234567890123456789", "bili": "BV12345678ab", "xhs": "ab" * 12}


def api(s, op, **data):
    return s.action({"op": "comment_" + op, **data})


def prepare(s, monkeypatch, key="dy"):
    video = VIDEOS[key]
    provider = api(s, "provider_save", protocol="ollama", name="演示", model="example")
    ident = api(
        s,
        "save",
        platform=key,
        url=video,
        rules={"provider": provider, "context": "这条视频的背景"},
    )
    api(
        s,
        "batch_enable",
        platform=key,
        selected=api(s, "status"),
        confirmed=True,
        provider=provider,
        version=1,
    )
    s.db.execute(
        "UPDATE monitors SET since=?,due=? WHERE id=?",
        (time.time() - 30, time.time() + 3600, ident),
    )
    row = s.rows("SELECT * FROM monitors")[0]
    assert row["mode"] == "review"
    items = [
        Comment(str(i), time.time() - 10 + i, "问题" + str(i), "guest", "观众", False)
        for i in range(4)
    ]
    items.extend(
        [
            replace(items[0], cid="me", uid="me"),
            replace(items[0], cid="old", created=1),
            replace(items[0], cid="answered", has_reply=True),
            replace(items[0], cid="child", parent="x"),
        ]
    )
    calls = []

    def generate(config, text):
        assert config["provider"] == provider and config["context"] == "这条视频的背景"
        calls.append(text)
        return "草稿" + text if text != "问题3" else None

    monkeypatch.setattr(s.comments.store, "generate", generate)
    fake = SimpleNamespace(account="me", read=lambda **kwargs: items, threads=[])
    monkeypatch.setattr(
        comment_review.platforms, "browser", lambda *a, **kw: nullcontext(None)
    )
    monkeypatch.setattr(comment_review.comment_pages, "VideoPage", lambda *a: fake)
    for _ in range(2):
        s.comments.process(row, fake)
    for _ in range(5):
        s.tick()
        for _ in range(200):
            if not s.comments.review.generating:
                break
            time.sleep(0.01)
    assert calls == ["问题0", "问题1", "问题2", "问题3"]
    assert not s.rows("SELECT * FROM comment_receipts")
    data = api(s, "feed", status="waiting_review")
    assert data["counts"] == {"review": 3, "manual": 1}
    entries = [
        {**r, "original": r["reply"], "revision": row["revision"]}
        for r in reversed(data["rows"])
    ]
    return row, entries, fake, items


@pytest.mark.parametrize("key", list(VIDEOS))
def test_batch_review(service, monkeypatch, key):
    row, entries, view, _items = prepare(service, monkeypatch, key)
    a, b, c, d = entries
    assert a["reply"] == "草稿问题0" and d["reply"] == ""
    a["reply"] = "人工编辑"
    api(service, "review_save", items=[a])
    assert (
        "人工编辑".encode()
        not in service.rows("SELECT reply FROM comment_inbox WHERE cid='0'")[0]["reply"]
    )
    api(service, "review_skip", items=[b])
    with pytest.raises(Problem):
        api(service, "review_send", items=[c, a], confirmed=True)
    with pytest.raises(Problem):
        api(service, "review_send", items=[c])
    with pytest.raises(Problem):
        api(service, "review_send", items=[d], confirmed=True)
    with pytest.raises(Problem):
        api(service, "review_send", items=[c, c], confirmed=True)
    assert not service.rows("SELECT * FROM comment_inbox WHERE kind='queued'")
    a["original"] = a["reply"]
    d["reply"] = "人工补充"
    assert api(service, "review_send", items=[a, d], confirmed=True) == 2
    with pytest.raises(Problem):
        api(service, "review_send", items=[a], confirmed=True)
    sent = []
    view.prepare = lambda item, text: lambda: sent.append((item.cid, text)) is None
    for _ in range(3):
        service.tick()
        wait(service)
    assert sent == [("0", "人工编辑"), ("3", "人工补充")]
    assert api(service, "feed", status="dismissed")["rows"][0]["cid"] == "1"
    assert api(service, "providers")["reviews"] == 1
    service.comments.process(row, view)
    assert len(sent) == 2


@pytest.mark.parametrize(
    "changed", ["handled", "body", "pause", "missing", "uncertain", "restart"]
)
def test_stale_approval(service, monkeypatch, changed):
    row, entries, view, items = prepare(service, monkeypatch)
    api(service, "review_send", items=entries[:1], confirmed=True)
    sent = []
    view.prepare = lambda item, text: lambda: sent.append(item.cid) or False
    if changed == "handled":
        items[0] = replace(items[0], has_reply=True)
    if changed == "body":
        items[0] = replace(items[0], text="已更改")
    if changed == "pause":
        api(service, "pause", id=row["id"])
    if changed == "missing":
        items.pop(0)
    if changed == "restart":
        restart = main.Service(service.root)
        assert api(restart, "providers")["reviews"] == 4
        restart.db.close()
    for _ in range(2):
        service.tick()
        wait(service)
    assert not service.rows("SELECT * FROM comment_inbox WHERE kind='queued'")
    assert sent == (["0"] if changed == "uncertain" else [])
    if changed == "uncertain":
        assert not api(service, "status")[0]["enabled"]
        assert api(service, "feed", status="unknown")["rows"][0]["cid"] == "0"
    if changed in ("missing", "body"):
        assert api(service, "feed", status="blocked")["rows"][0]["cid"] == "0"
        assert "未通过发送前核对" in api(service, "status")[0]["note"]


def test_restore_dismissed(service, monkeypatch):
    row, entries, view, _items = prepare(service, monkeypatch)
    a, b, c, d = entries
    api(service, "review_skip", items=[b, d])
    assert api(service, "providers")["reviews"] == 2
    assert api(service, "feed", status="dismissed")["counts"] == {"dismissed": 2}
    with pytest.raises(Problem):
        api(service, "review_restore", items=[])
    with pytest.raises(Problem):
        api(service, "review_restore", items=[a])
    with pytest.raises(Problem):
        api(service, "review_restore", items=[b, b])
    assert api(service, "review_restore", items=[b, d]) == 2
    data = api(service, "feed", status="waiting_review")
    assert data["counts"] == {"review": 3, "manual": 1}
    restored = {r["cid"]: r for r in data["rows"]}
    assert restored["1"]["reply"] == "草稿问题1"
    assert restored["3"]["reply"] == ""
    with pytest.raises(Problem):
        api(service, "review_restore", items=[b])
    sent = []
    view.prepare = lambda item, text: lambda: sent.append((item.cid, text)) is None
    assert api(service, "review_send", items=[b], confirmed=True) == 1
    for _ in range(3):
        service.tick()
        wait(service)
    assert sent == [("1", "草稿问题1")]
    assert api(service, "feed", status="sent")["rows"][0]["cid"] == "1"
    with pytest.raises(Problem):
        api(service, "review_restore", items=[b])
