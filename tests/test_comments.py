"""用路由拦截模拟作品页及平台回执，所有测试都禁止访问真实账号。"""

import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from test_publisher import Problem, main

import comment_ai  # isort: skip
import comments  # isort: skip
from comment_pages import WRITE, Comment, VideoPage, parse_comment  # isort: skip

pytest_plugins = ["test_publisher"]

IDS = {"dy": "1234567890123456789", "xhs": "ab" * 12, "bili": "BV12345678ab"}
RULES = {
    "provider": 1,
    "context": "教程在置顶评论中",
    "instruction": "回答简短",
}


@pytest.fixture(autouse=True)
def cloud_model(monkeypatch, service):
    call(
        service,
        "provider_save",
        name="测试",
        protocol="chat",
        base="https://example.org/v1",
        model="demo",
        secret="dummy",
    )

    def generate(config, text, server, secret):
        assert server["id"] == 1 and secret == "dummy"
        assert config == RULES
        return None if text in ("无", "未命中") else "请看置顶"

    monkeypatch.setattr(comment_ai, "generate", generate)


def call(s, op, **args):
    return s.action(dict(op="comment_" + op, **args))


def setup(s, key="dy"):
    ident = call(s, "save", platform=key, url=IDS[key], rules=RULES)
    assert not call(s, "status")[0]["enabled"]
    call(
        s, "enable", id=ident, mode="auto", confirmed=True, video=IDS[key], rules=RULES
    )
    s.db.execute("UPDATE monitors SET since=? WHERE id=?", (time.time() - 30, ident))
    return s.rows("SELECT * FROM monitors WHERE id=?", (ident,))[0]


def test_video_library_and_atomic_selection(service):
    a, b = IDS["dy"], "2234567890123456789"
    with pytest.raises(Problem):
        call(service, "import", platform="dy", links=a + "\ninvalid")
    assert not call(service, "status")
    assert call(service, "import", platform="dy", links=f"{a}\n{b}\n{a}")["added"] == 2
    rows = call(service, "status")
    for r in rows:
        call(
            service,
            "save",
            platform="dy",
            id=r["id"],
            url=r["video"],
            rules=dict(RULES, context="背景" + r["video"]),
        )
    assert service.comments.store.add("dy", [(a, "标题", "新简介")])["added"] == 0
    db = main.Service(service.root)
    try:
        current = call(db, "status")
        assert all(i["rules"]["context"] == "背景" + i["video"] for i in current)
        options = {"platform": "dy", "provider": 1, "version": 1, "confirmed": True}
        for invalid in ([current[0], rows[1]], [current[0]] * 2):
            with pytest.raises(Problem):
                call(db, "batch_enable", selected=invalid, **options)
            assert not any(i["enabled"] for i in call(db, "status"))
        assert call(db, "batch_enable", selected=current, **options) == 2
        with pytest.raises(Problem):
            call(db, "batch_enable", selected=current, **options)
        active = call(db, "status")
        assert all(
            i["enabled"] and i["rules"]["context"] == "背景" + i["video"]
            for i in active
        )
        assert call(db, "batch_pause", platform="dy", selected=active) == 2
        assert not any(i["enabled"] for i in call(db, "status"))
    finally:
        db.db.close()


def test_cloud_secrets_and_version(service):
    p = call(service, "providers")["providers"][0]
    assert "secret" not in p
    assert b"dummy" not in service.rows("SELECT secret FROM cloud_models")[0]["secret"]
    with pytest.raises(Problem, match="密钥"):
        call(service, "provider_save", **dict(p, base="https://other.example.org/v1"))
    call(service, "provider_save", **dict(p, model="demo2"))
    with pytest.raises(Problem, match="刷新"):
        call(service, "provider_save", **p)
    assert call(service, "providers")["providers"][0]["version"] == 2


def test_inbox_dedup_and_encryption(service):
    row = setup(service)
    now = time.time()
    items = [
        Comment("a", now - 2, "真实问题", "other", "访客", False),
        Comment("b", now - 35, "历史问题", "other", "访客", False),
        Comment("c", now - 3, "作者评论", "me", "作者", False),
        Comment("d", now - 4, "已有回复", "other", "访客", True),
    ]
    submitted = []
    view = SimpleNamespace(
        read=lambda: items,
        account="me",
        prepare=lambda item, reply: lambda: submitted.append(item.cid) is None,
    )
    for _ in range(2):
        service.comments.process(row, view)
    assert submitted == ["a"]
    stored = service.rows("SELECT body,reply FROM comment_inbox WHERE cid='a'")[0]
    assert (
        items[0].text.encode() not in stored["body"]
        and "请看置顶".encode() not in stored["reply"]
    )
    history = call(service, "history", platform="dy", video=row["video"])["rows"]
    assert len(history) == 4
    assert {h["cid"]: h["status"] for h in history} == {
        "a": "sent",
        "b": "history",
        "c": "self",
        "d": "handled",
    }
    assert history[0]["body"] == items[0].text and history[0]["reply"] == "请看置顶"


def test_collect_without_model_and_history_pages(service, monkeypatch):
    call(service, "provider_delete", id=1, version=1)
    call(service, "import", platform="dy", links=IDS["dy"])
    row = call(service, "status")[0]
    now = time.time()
    items = [
        Comment(str(i), now - i - 1, "评论" + str(i), "u", "观众", False)
        for i in range(31)
    ]

    @contextmanager
    def browser(*args, **kwargs):
        yield None

    view = SimpleNamespace(account="me", read=lambda: items)
    monkeypatch.setattr(main.platforms, "browser", browser)
    monkeypatch.setattr(comments.comment_pages, "VideoPage", lambda *args: view)
    for _ in range(2):
        call(service, "collect", id=row["id"], video=row["video"])
        for _ in range(200):
            status = call(service, "status")[0]
            if not status["testing"]:
                break
            time.sleep(0.01)
        assert (
            not status["testing"] and not status["enabled"] and not status["receipts"]
        )
        assert status["total"] == 31 and "未调用模型" in status["note"]
    first, second = [
        call(service, "history", platform="dy", video=row["video"], page=i)
        for i in (0, 1)
    ]
    assert first["more"] and not second["more"]
    assert [r["body"] for r in first["rows"] + second["rows"]] == [
        c.text for c in items
    ]
    assert {r["status"] for r in first["rows"] + second["rows"]} == {"history"}


def test_ai_preview_and_skip(service, monkeypatch):
    job = call(service, "preview", rules=RULES, text="哪儿能看到呀")
    for _ in range(100):
        result = call(service, "result", job=job)
        if result:
            break
        time.sleep(0.01)
    assert result == {"reply": "请看置顶"}
    assert not call(service, "status")
    row = setup(service)
    attempts = []

    def generate(config, text, *_):
        attempts.append(text)

    monkeypatch.setattr(comment_ai, "generate", generate)
    view = SimpleNamespace(
        read=lambda: [Comment("a", time.time() - 2, "不相关", "1", "观众", False)]
    )
    for _ in range(2):
        service.comments.process(row, view)
    assert attempts == ["不相关"]
    assert call(service, "status")[0]["receipts"][0]["status"] == "skipped"


def test_legacy_paused(service):
    legacy = '[{"keywords":"旧词","reply":"旧回复"}]'
    service.db.execute(
        "INSERT INTO monitors(platform,video,rules,enabled) VALUES('dy',?,?,1)",
        (IDS["dy"], legacy),
    )
    comments.CommentService(service)
    item = call(service, "status")[0]
    assert not item["enabled"] and item["legacy"][0]["reply"] == "旧回复"
    with pytest.raises(Problem, match="旧版"):
        call(
            service,
            "enable",
            id=item["id"],
            confirmed=True,
            video=IDS["dy"],
            rules=item["rules"],
        )
    call(service, "save", id=item["id"], platform="dy", url=IDS["dy"], rules=RULES)
    assert call(service, "status")[0]["rules"] == RULES


def test_pause_during_inference(service, monkeypatch):
    row = setup(service)

    def generate(*args):
        call(service, "pause", id=row["id"])
        return "不能发送"

    monkeypatch.setattr(comment_ai, "generate", generate)
    service.comments.process(
        row,
        SimpleNamespace(
            read=lambda: [Comment("c", time.time() - 2, "内容", "u", "观众", False)]
        ),
    )
    assert not service.rows("SELECT * FROM comment_receipts")


def test_links_and_secrets():
    assert (
        comments.target("dy", "https://www.douyin.com/user/self?modal_id=" + IDS["dy"])[
            0
        ]
        == IDS["dy"]
    )
    for key, video in IDS.items():
        host, path, _ = comments.TARGETS[key]
        for bad in [
            "http://" + host + "/" + path + "/" + video,
            "https://" + host + "@example.org/" + path + "/" + video,
            "file:///etc/passwd",
            "https://" + host + "/" + path + "/" + video + "/x",
        ]:
            with pytest.raises(Problem):
                comments.target(key, bad)
        assert comments.target(
            key, "https://" + host + "/" + path + "/" + video + "/?utm_source=xx"
        ) == (video, b"")
    v, encrypted = comments.target(
        "xhs",
        "https://www.xiaohongshu.com/discovery/item/"
        + IDS["xhs"]
        + "?xsec_token=local_test&other=discard",
    )
    assert v == IDS["xhs"] and b"local_test" not in encrypted
    assert comments.protect(encrypted, True) == b"xsec_token=local_test"


def test_rules(service):
    assert comments.validate(RULES) == RULES
    for rules in [
        [],
        [{"keywords": " ", "reply": "a"}],
        dict(RULES, context=""),
        dict(RULES, provider=0),
        dict(RULES, instruction="长" * 601),
        [{"keywords": "q", "reply": "a\nb"}],
    ]:
        with pytest.raises(Problem):
            comments.validate(rules)
    row = setup(service)
    with pytest.raises(Problem):
        setup(service)
    with pytest.raises(Problem):
        call(service, "delete", id=row["id"])
    service.comments.pause_platform("dy", "切换账号")
    with pytest.raises(Problem):
        call(service, "enable", id=row["id"], video=IDS["dy"], rules=RULES)
    service.state("dy", "未登录")
    with pytest.raises(Problem):
        call(
            service,
            "enable",
            id=row["id"],
            confirmed=True,
            video=IDS["dy"],
            rules=RULES,
        )
    changed = dict(RULES, instruction="只需要一句话")
    call(service, "save", id=row["id"], platform="dy", url=IDS["dy"], rules=changed)
    assert call(service, "status")[0]["rules"] == changed


def test_cutoff_receipt_restart_and_recreation(service):
    row = setup(service)
    calls = []

    def prepare(c, reply):
        def submit():
            assert (
                service.rows("SELECT status FROM comment_receipts")[-1]["status"]
                == "sending"
            )
            calls.append((c.cid, reply))
            return c.cid == "new"

        return submit

    def item(cid, offset=1, text="教程和步骤", blocked=False):
        return Comment(cid, row["since"] + offset, text, "guest", "访客", blocked)

    items = [
        item("old", -100),
        item("boundary", 0),
        item("ignored", text="无"),
        item("self", blocked=True),
        item("new"),
        item("new"),
        item("unknown"),
    ]
    page = SimpleNamespace(read=lambda: items, prepare=prepare)
    with pytest.raises(Problem, match="不会重发"):
        service.comments.process(row, page)
    assert calls == [("new", "请看置顶"), ("unknown", "请看置顶")]
    again = main.Service(service.root)
    try:
        again.comments.process(row, page)
        assert len(calls) == 2
        call(again, "pause", id=row["id"])
        call(again, "delete", id=row["id"])
        new = setup(again)
        again.comments.process(new, page)
        assert len(calls) == 2
        assert call(again, "status")[0]["uncertain"] == 1
        again.db.execute("UPDATE comment_receipts SET status='sending' WHERE cid='new'")
        comments.CommentService(again)
        state = call(again, "status")[0]
        assert state["uncertain"] == 2 and not state["enabled"]
    finally:
        again.db.close()


def test_busy_pause_and_shutdown(service):
    row = setup(service)
    service.active.add("dy")
    service.tick()
    assert call(service, "status")[0]["note"] == "等待首次检查"

    def prepare(*args):
        call(service, "pause", id=row["id"])
        return lambda: pytest.fail("暂停后不允许发送")

    service.comments.process(
        row,
        SimpleNamespace(
            read=lambda: [Comment("a", time.time() - 1, "教程", "8", "小明", False)],
            prepare=prepare,
        ),
    )
    assert not service.rows("SELECT * FROM comment_receipts")
    call(service, "enable", id=row["id"], confirmed=True, video=IDS["dy"], rules=RULES)
    assert not service.comments.live(row)
    service.shutdown.set()
    assert not service.comments.live(service.rows("SELECT * FROM monitors")[0])


def website(page, key, owner="1", wrong=False, modern=False):
    video = IDS[key]
    host, path, _ = comments.TARGETS[key]
    url = f"https://{host}/{path}/{video}"
    stamp = int(time.time()) - 3
    text = "教程和步骤"
    reply = "请看置顶"
    parent = "900" if wrong else "77"
    requests = []
    send = """<button onclick="fetch('/test/WRITE',{method:'POST',body:document.querySelector('textarea, [contenteditable]').value||document.querySelector('[contenteditable]').innerText})">发送</button>"""
    if key == "dy":
        data = {
            "cid": "77",
            "user": {"sec_uid": "2", "nickname": "小明"},
            "text": text,
            "create_time": stamp,
            "aweme_id": video,
        }
        reads = {
            "/comment/list/?aweme_id=" + video: {"status_code": 0, "comments": [data]},
            "/user/profile/self/": {"user": {"sec_uid": "1"}},
        }
        receipt = {
            "status_code": 0,
            "comment": {"cid": "123", "reply_id": parent, "text": reply},
        }
        html = f"""<a data-e2e="video-author" href="/user/{owner}">我</a>
        <div data-e2e="comment-item"><a href="/user/2">小明</a><div data-e2e="comment-content">{text}</div>
        <button onclick="box.hidden=false">回复</button><div hidden id="box"><textarea></textarea>{send}</div></div>"""
    elif key == "xhs":
        data = {
            "id": "77",
            "user_info": {"user_id": "2", "nickname": "小明"},
            "content": text,
            "create_time": stamp * 1000,
            "note_id": video,
        }
        reads = {
            "/comment/page?note_id=" + video: {"code": 0, "data": {"comments": [data]}},
            "/user/selfinfo": {"data": {"user_id": "1"}},
        }
        receipt = {
            "code": 0,
            "data": {
                "comment": {
                    "id": "123",
                    "target_comment": {"id": parent},
                    "content": reply,
                }
            },
        }
        html = f"""<div id="noteContainer"><div class="author-container"><a href="/user/profile/{owner}">作者</a></div></div>
        <div class="parent-comment"><div class="comment-item" id="comment-77"><span class="content">{text}</span>
        <div class="interactions"><button class="reply" onclick="box.hidden=false">回复</button></div></div></div>
        <div class="bottom" id="box" hidden><div class="input-box"><p contenteditable="true" data-placeholder="回复 小明："></p></div>{send}</div>"""
    else:
        data = {
            "rpid": 77,
            "member": {"mid": 2, "uname": "小明"},
            "content": {"message": text},
            "ctime": stamp,
            "oid": 88,
        }
        reads = {
            "/reply/wbi/main?oid=88&type=1": {"code": 0, "data": {"replies": [data]}},
            "/web-interface/nav": {"data": {"isLogin": True, "mid": 1}},
        }
        receipt = {
            "code": 0,
            "data": {
                "reply": {
                    "rpid": 123,
                    "parent": int(parent),
                    "content": {"message": reply},
                }
            },
        }
        html = f"""<script>window.__INITIAL_STATE__={{videoData:{{bvid:'{video}',aid:88,owner:{{mid:{owner}}}}}}}</script>
        <div id="comment"><bili-comment-thread-renderer data-rpid="77"><span class="reply-content">{text}</span>
        <button class="reply-btn" onclick="box.hidden=false">回复</button><div id="box" hidden><textarea></textarea>{send}</div></bili-comment-thread-renderer></div>"""
    if modern and key == "dy":
        html = f"""<a data-e2e="video-author" href="/user/{owner}">我</a>
        <div data-e2e="comment-list"><div><div data-e2e="comment-item">
        <div class="comment-item-info-wrap"><a href="/user/2">小明</a></div>
        <div><span>{text}</span><div>作者赞过</div></div>
        <div onclick="setTimeout(()=>box.hidden=false,620)">回复</div>
        <div hidden id="box"><div class="public-DraftEditor-content" contenteditable="true"></div>
        <div class="commentInput-right-ct"><span><svg width="36" height="36"><path d="M17.5 30C23.851 30 29 24.851 29 10"/></svg></span></div></div>
        <div data-e2e="comment-item"><a href="/user/2">小明</a><span>{text}</span></div></div></div></div>"""
    elif modern and key == "bili":
        html = f"""<script>window.__INITIAL_STATE__={{videoData:{{bvid:'{video}',aid:88,owner:{{mid:{owner}}}}}}}</script>
        <div id="commentapp"><div class="brt-editor" contenteditable="true">主评论草稿</div>
        <bili-comment-thread-renderer id="thread"></bili-comment-thread-renderer></div>
        <script>
        const threadRoot=document.getElementById("thread").attachShadow({{mode:'open'}});
        threadRoot.innerHTML='<bili-comment-renderer></bili-comment-renderer><div id="reply-container" hidden><bili-comment-box><div class="brt-editor" contenteditable="true"></div><div id="pub"><button>发布</button></div></bili-comment-box></div>';
        const root=threadRoot.querySelector("bili-comment-renderer").attachShadow({{mode:'open'}});
        root.innerHTML='<a href="//space.bilibili.com/2">小明</a><bili-rich-text></bili-rich-text><bili-comment-action-buttons-renderer><div id="reply">回复</div></bili-comment-action-buttons-renderer>';
        root.querySelector('bili-rich-text').attachShadow({{mode:'open'}}).innerHTML='<p id="contents">{text}</p>';
        root.querySelector('#reply').onclick=()=>threadRoot.querySelector('#reply-container').hidden=false;
        </script>"""
    elif modern and key == "xhs":
        html = html.replace(
            '<div id="noteContainer">',
            '<div id="noteContainer" class="note-container"><div class="author-wrapper"><div class="author"><a href="/user/profile/2">访客</a></div></div>',
        )
        html += '<div class="reply-container"><div class="list-container"><div class="comment-item comment-item-sub" id="comment-88">楼中楼</div></div></div>'
    if modern:
        html += """
        <script>
        window.sendClicks=0;window.typed=false;window.offlineAtInput=false;
        document.addEventListener('click',e=>{if(e.composedPath().some(n=>n.id==='pub'||n.classList?.contains('commentInput-right-ct')||n.tagName==='BUTTON'&&n.innerText==='发送'))window.sendClicks++},true);
        document.addEventListener('input',e=>{if(e.composedPath()[0].innerText.trim()==='请看置顶'){window.typed=true;window.offlineAtInput=!navigator.onLine}},true);
        </script>"""
    html = (
        '<!doctype html><meta charset="utf-8">'
        + html.replace("/test/WRITE", WRITE[key])
        + "<script>"
        + "".join(f"fetch('{p}');" for p in reads)
        + "</script>"
    )

    def intercept(route):
        req = route.request
        path = req.url.split(host)[-1]
        if req.url == url:
            route.fulfill(content_type="text/html", body=html)
        elif path in reads:
            route.fulfill(json=reads[path])
        elif path == WRITE[key]:
            requests.append(req.post_data)
            route.fulfill(json=receipt)
        else:
            route.abort()

    page.route("**/*", intercept)
    assert not parse_comment(key, data, "1").has_reply
    assert parse_comment(key, data, "2").has_reply
    assert parse_comment(
        key,
        {
            **data,
            {"dy": "reply_comment_total", "bili": "rcount", "xhs": "sub_comment_count"}[
                key
            ]: 1,
        },
        "1",
    ).has_reply
    return VideoPage(page, key, url, video), requests


@pytest.mark.parametrize("key", IDS)
def test_modern_rehearsal(chrome, service, key, monkeypatch):
    page = chrome.new_page(service_workers="block")
    try:
        row = setup(service, key)
        call(service, "pause", id=row["id"])
        row = service.rows("SELECT * FROM monitors")[0]
        _, requests = website(page, key, modern=True)

        @contextmanager
        def offline(folder, key, show=False, navigate=True):
            assert not show and not navigate
            yield page

        monkeypatch.setattr(main.platforms, "browser", offline)
        service.comments.run(row, rehearsal=True)
        result = call(service, "status")[0]
        assert "已断网试填并清空" in result["note"], result
        assert not result["enabled"] and not result["receipts"] and not requests
        assert page.evaluate("()=>[sendClicks,typed,offlineAtInput]") == [0, True, True]
        assert (
            page.locator("[contenteditable=true]").all_inner_texts()[-1].strip() == ""
        )
        if key == "bili":
            assert (
                page.locator("#commentapp > .brt-editor").inner_text() == "主评论草稿"
            )
        assert page.locator(comments.comment_pages.ROWS[key]).count() == 1
    finally:
        page.close()


@pytest.mark.parametrize("key", IDS)
def test_ui_reply(chrome, service, key):
    page = chrome.new_page(service_workers="block")
    try:
        row = setup(service, key)
        view, requests = website(page, key)
        assert service.comments.process(row, view) == "本轮已回复 1 条"
        assert requests == ["请看置顶"]
        assert call(service, "status")[0]["sent"] == 1
    finally:
        page.close()


def test_foreign_video(chrome):
    page = chrome.new_page(service_workers="block")
    try:
        view, requests = website(page, "dy", owner="3")
        with pytest.raises(Problem, match="属于当前账号"):
            view.read()
        assert requests == []
    finally:
        page.close()


def test_worker_wrong_parent(chrome, service, monkeypatch):
    page = chrome.new_page(service_workers="block")
    row = setup(service, "bili")
    _, requests = website(page, "bili", wrong=True)

    @contextmanager
    def offline(folder, key, show=False, navigate=True):
        assert not show and not navigate
        yield page

    monkeypatch.setattr(main.platforms, "browser", offline)
    try:
        service.comments.run(row)
        state = call(service, "status")[0]
        assert (
            not state["enabled"]
            and state["uncertain"] == 1
            and requests == ["请看置顶"]
        )
    finally:
        page.close()


def test_round_limit_and_next_tick(service):
    row = setup(service)
    items = [
        Comment(str(i), time.time() - 2, "教程", "user", "访客", False)
        for i in range(5)
    ]
    view = SimpleNamespace(read=lambda: items, prepare=lambda *args: lambda: True)
    service.comments.process(row, view)
    assert call(service, "status")[0]["sent"] == 3
    service.comments.process(row, view)
    state = call(service, "status")[0]
    assert state["sent"] == 5 and len(state["receipts"]) == 5
    assert all("text" not in r for r in state["receipts"])


def test_rehearsal_rpc_isolation(service, monkeypatch):
    row = setup(service)
    args = {"id": row["id"], "rules": RULES, "video": IDS["dy"]}
    with pytest.raises(Problem, match="暂停"):
        call(service, "test", **args)
    call(service, "pause", id=row["id"])
    seen = []

    def capture(current, *, rehearsal=False):
        seen.append((current["id"], rehearsal))

    monkeypatch.setattr(service.comments, "run", capture)
    call(service, "test", **args)
    for _ in range(100):
        if seen:
            break
        time.sleep(0.01)
    assert seen == [(row["id"], True)]
    state = call(service, "status")[0]
    assert state["testing"] and not state["enabled"]
    with pytest.raises(Problem, match="试填"):
        call(service, "enable", confirmed=True, **args)


def test_no_match_never_touches_form(service):
    row = setup(service)
    view = SimpleNamespace(
        read=lambda: [
            Comment("1", 1, "未命中", "a", "人", False),
            Comment("2", 2, "教程", "me", "自己", True),
        ],
        account="me",
    )
    assert (
        service.comments.test_form(row, view)
        == "读取 2 条一级评论，AI 未生成可用回复，未试填"
    )


def test_rehearsal_no_button_still_cleans(chrome, service):
    page = chrome.new_page(service_workers="block")
    try:
        row = setup(service)
        view, requests = website(page, "dy", modern=True)
        page.add_init_script(
            "document.addEventListener('DOMContentLoaded',()=>document.querySelector('.commentInput-right-ct').remove())"
        )
        with pytest.raises(Problem, match="发送控件"):
            service.comments.test_form(row, view)
        assert page.evaluate("()=>[sendClicks,typed,offlineAtInput]") == [0, True, True]
        assert (
            not requests
            and not page.locator("[contenteditable=true]").inner_text().strip()
        )
    finally:
        page.close()


def test_scheduler_respects_login_challenge(service, monkeypatch):
    setup(service)

    @contextmanager
    def verify(folder, key, show=False, navigate=True):
        assert not show and not navigate
        raise main.platforms.LoginRequired("请重新登录")
        yield

    monkeypatch.setattr(main.platforms, "browser", verify)
    service.tick()
    for _ in range(100):
        if not service.active:
            break
        time.sleep(0.02)
    assert not service.active
    assert not call(service, "status")[0]["enabled"]
    assert service.action({"op": "status"})["accounts"]["dy"] == "请重新登录"
