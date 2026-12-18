"""通过 Playwright 操作视频页。仅观察网页自身加载的评论数据，不构造接口请求。"""

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

from media import Problem
from platforms import LoginRequired, challenge, visible, words
from playwright.sync_api import Error


@dataclass(frozen=True)
class Comment:
    cid: str
    created: float
    text: str
    uid: str
    name: str
    has_reply: bool
    parent: str = ""


# 仅在指定作品页中找一级评论。B 站新版评论使用开放的 Shadow DOM。
ROWS = {
    "dy": '[data-e2e="comment-item"]:not([data-e2e="comment-item"] [data-e2e="comment-item"])',
    "xhs": ".parent-comment > .comment-item, .comments-container > .list-container > .comment-item:not(.comment-item-sub)",
    "bili": "bili-comment-thread-renderer, .root-reply-container",
}
TEXT = {
    "dy": '[data-e2e="comment-content"], .comment-content, .comment-text, .comment-item-info-wrap + div > span:first-child',
    "xhs": ".content .note-text, .content:not(:has(.note-text))",
    "bili": "bili-comment-renderer bili-rich-text p#contents, .root-reply .reply-content, .reply-content",
}
AUTHOR = {
    "dy": '[data-e2e="video-author"] a[href*="/user/"], a[data-e2e="video-author"],[data-e2e="user-info"] a[href*="/user/"]',
    "xhs": '.note-container .author-container a[href*="/user/profile/"], #noteContainer .author-container a[href*="/user/profile/"]',
    "bili": '.up-info-container a[href*="space.bilibili.com"], .up-info a[href*="space.bilibili.com"]',
}
SELF = {
    "dy": '[data-e2e="user-avatar"] a[href*="/user/"],a[data-e2e="user-avatar"],[data-e2e="topbar-user"] a[href*="/user/"]',
    "xhs": '.side-bar a[href*="/user/profile/"]:has-text("我"), .user.side-bar-component a[href*="/user/profile/"]',
    "bili": '.header-avatar-wrap a[href*="space.bilibili.com"],a.header-entry-avatar',
}
HOSTS = {"dy": "douyin.com", "xhs": "xiaohongshu.com", "bili": "bilibili.com"}
WRITE = {"dy": "/comment/publish", "xhs": "/comment/post", "bili": "/reply/add"}
EDITOR = "textarea, [contenteditable=true], input[type=text]"
PANEL = '.reply-box, .reply-input, .comment-input, .input-box, .bottom, .comments-el, .reply-box-container, bili-comment-reply-box, bili-comment-box, [data-e2e="comment-input"]'
BUTTON = 'button, .submit, .send, .reply-box-send, #pub, [role=button], [data-e2e="comment-post"]'


def clean(value):
    return re.sub(r"\s+", "", value or "")


def user(key, data):
    field = {"dy": "sec_uid", "xhs": "user_id", "bili": "mid"}[key]
    return str(data.get(field) or (data.get("userId") if key == "xhs" else "") or "")


def parse_comment(key, obj, owner):
    if key == "dy":
        cid, stamp, body, profile = (
            obj.get(k) for k in ("cid", "create_time", "text", "user")
        )
        count = obj.get("reply_comment_total", 0)
        nested = obj.get("reply_comment") or []
        replied = obj.get("is_author_replied") or obj.get("author_replied")
    elif key == "xhs":
        cid, stamp, body, profile = (
            obj.get(k) for k in ("id", "create_time", "content", "user_info")
        )
        count = obj.get("sub_comment_count", 0)
        nested = obj.get("sub_comments") or []
        replied = "is_author" in (obj.get("show_tags") or [])
    else:
        cid = obj.get("rpid_str") or obj.get("rpid")
        stamp, body, profile = (
            obj.get("ctime"),
            (obj.get("content") or {}).get("message"),
            obj.get("member"),
        )
        count = obj.get("rcount", 0)
        nested = obj.get("replies") or []
        replied = (obj.get("up_action") or {}).get("reply")
    profile = profile or {}
    uid = user(key, profile)
    if not cid or not stamp or not uid or not isinstance(body, str):
        raise Problem("评论编号、时间或作者不完整，已暂停")
    name = profile.get("nickname") or profile.get("uname") or ""
    stamp = float(stamp)
    # 同一秒内无法精确确认先后时，按旧评论处理。
    if stamp >= 10**12:
        stamp /= 1000
    blocked = bool(replied or uid == owner or int(count or 0) > len(nested))
    for sub in nested:
        sub_uid = user(
            key, sub.get("user") or sub.get("user_info") or sub.get("member") or {}
        )
        if not sub_uid or sub_uid == owner:
            blocked = True
    return Comment(str(cid), stamp, body, uid, name, blocked)


class VideoPage:
    def __init__(self, page, key, url, video):
        self.page, self.key, self.url, self.video = page, key, url, video
        self.pending = []
        self.account = self.author = self.oid = ""
        self.batches = []
        self.comments = {}
        self.threads = []
        self.more = False
        page.on("response", self.observe)

    def observe(self, response):
        parts = urlsplit(response.url)
        domain = HOSTS[self.key]
        if parts.scheme != "https" or not (
            parts.hostname == domain or (parts.hostname or "").endswith("." + domain)
        ):
            return
        if any(
            s in parts.path
            for s in (
                "/comment/list",
                "/comment/page",
                "/reply/main",
                "/reply/wbi/main",
                "/web-interface/nav",
                "/web-interface/view",
                "/user/self",
                "/user/profile/self",
                "/aweme/detail",
                WRITE[self.key],
            )
        ):
            self.pending.append(response)

    def drain(self):
        batch, self.pending = self.pending, []
        for response in batch:
            link = urlsplit(response.url)
            path = link.path.rstrip("/")
            query = parse_qs(link.query)
            if response.status in (401, 403, 429):
                raise Problem("平台限制访问或需要验证，已暂停")
            if not response.ok:
                continue
            try:
                obj = response.json()
            except (Error, ValueError):
                continue
            if not isinstance(obj, dict):
                continue
            data = obj.get("data") or {}
            if self.key == "dy":
                if path.endswith("/user/profile/self"):
                    self.account = user("dy", obj.get("user") or {})
                if path.endswith("/aweme/detail"):
                    detail = obj.get("aweme_detail") or {}
                    if str(detail.get("aweme_id")) == self.video:
                        self.author = user("dy", detail.get("author") or {})
                if (
                    path.endswith("/comment/list")
                    and query.get("aweme_id") == [self.video]
                    and obj.get("status_code") == 0
                ):
                    self.more = bool(obj.get("has_more"))
                    self.batches.append(("", obj.get("comments") or []))
            elif self.key == "xhs":
                if "/user/self" in path and isinstance(data, dict):
                    self.account = user("xhs", data) or self.account
                if (
                    path.endswith("/comment/page")
                    and query.get("note_id") == [self.video]
                    and obj.get("code") == 0
                ):
                    self.more = bool(data.get("has_more"))
                    self.batches.append(("", data.get("comments") or []))
            else:
                if path.endswith("/web-interface/nav") and data.get("isLogin"):
                    self.account = user("bili", data)
                if "/web-interface/view" in path:
                    self.video_info(data.get("View") or data)
                if (
                    path.endswith("/main")
                    and query.get("type") == ["1"]
                    and obj.get("code") == 0
                ):
                    self.batches.append(
                        (query.get("oid", [""])[0], data.get("replies") or [])
                    )

    def video_info(self, detail):
        if detail.get("bvid") == self.video:
            self.oid = str(detail.get("aid") or "")
            self.author = user("bili", detail.get("owner") or {})

    def profile(self, selector):
        ids = set()
        for href in self.page.locator(selector).evaluate_all(
            "els => els.map(el=>el.href || '')"
        ):
            url = urlsplit(href)
            if url.hostname in ("www." + HOSTS[self.key], "space." + HOSTS[self.key]):
                uid = url.path.rstrip("/").split("/")[-1]
                if re.fullmatch(r"[a-zA-Z0-9_-]+", uid) and uid not in (
                    "self",
                    "me",
                    "0",
                ):
                    ids.add(uid)
        return next(iter(ids)) if len(ids) == 1 else ""

    def guard(self):
        current = urlsplit(self.page.url)
        expected = urlsplit(self.url)
        if challenge(self.page) or "login" in current.path:
            raise LoginRequired("请在账号管理中重新登录或完成验证")
        if (
            current.scheme != "https"
            or current.netloc != expected.netloc
            or current.path.rstrip("/") != expected.path
        ):
            raise Problem("网页已跳转，无法确认指定视频")
        account = self.profile(SELF[self.key]) or self.account
        author = self.author or self.profile(AUTHOR[self.key])
        if (
            not account
            or not author
            or account != author
            or (self.account and self.account != account)
        ):
            raise Problem("无法确认该作品属于当前账号，请核对登录和视频链接")
        self.account = account

    def read(self, *, pages=1):
        page = self.page
        page.goto(self.url, wait_until="domcontentloaded", timeout=45000)
        page.set_default_timeout(5000)
        for n in range(20):
            page.wait_for_timeout(500)
            self.drain()
            if challenge(page):
                raise LoginRequired("请在账号管理中重新登录或完成验证")
            if self.key == "bili":
                if not self.oid:
                    self.video_info(
                        page.evaluate("() => window.__INITIAL_STATE__?.videoData || {}")
                    )
                section = visible(
                    page, "#commentapp, bili-comments, #comment, .comment-container"
                )
                if n in (0, 4, 10) and section.count():
                    section.scroll_into_view_if_needed()
            if (
                self.key == "dy"
                and n == 3
                and not self.batches
                and not visible(page, ROWS[self.key]).count()
            ):
                switch = visible(
                    page, '[data-e2e="video-comment"],[data-e2e="comment-icon"]'
                )
                if switch.count():
                    switch.click()
            if (
                self.batches
                and (self.key != "bili" or self.oid)
                and (self.account or self.profile(SELF[self.key]))
                and (self.author or self.profile(AUTHOR[self.key]))
            ):
                break
        self.guard()
        for _ in range(pages - 1):
            if not self.more:
                break
            rows = page.locator(ROWS[self.key]).filter(visible=True)
            if not rows.count():
                break
            previous = len(self.batches)
            rows.last.scroll_into_view_if_needed(timeout=3000)
            rows.last.hover(timeout=3000)
            page.mouse.wheel(0, 800)
            for _ in range(8):
                page.wait_for_timeout(300)
                self.drain()
                if len(self.batches) > previous:
                    break
            if len(self.batches) == previous:
                break
        if pages > 1:
            self.guard()
        if self.key == "bili":
            latest = words(
                page.locator(
                    "#commentapp, bili-comments, #comment, .comment-container"
                ),
                "最新|按时间排序",
            )
            if latest.count() and not latest.evaluate(
                "el=>!!el.closest('.active,.selected,[aria-selected=true]')"
            ):
                self.batches.clear()
                latest.click()
                for _ in range(12):
                    page.wait_for_timeout(400)
                    self.drain()
                    if any(oid == self.oid for oid, _ in self.batches):
                        break
        # 只在有明确作品标识的列表里处理新评论，避免把推荐视频的评论混进来。
        valid = False
        for oid, batch in self.batches:
            if self.key == "bili" and (not self.oid or self.oid != oid):
                continue
            valid = True
            for obj in batch:
                work = obj.get(
                    {"dy": "aweme_id", "xhs": "note_id", "bili": "oid"}[self.key]
                )
                if work and str(work) != (self.oid or self.video):
                    continue
                item = parse_comment(self.key, obj, self.account)
                self.comments[item.cid] = item
                if pages > 1 and self.key in ("xhs", "dy"):
                    for reply in (
                        obj.get(
                            "sub_comments" if self.key == "xhs" else "reply_comment"
                        )
                        or []
                    ):
                        try:
                            sub = parse_comment(self.key, reply, self.account)
                        except Problem:
                            continue
                        if sub.cid != item.cid:
                            self.threads.append(
                                Comment(
                                    sub.cid,
                                    sub.created,
                                    sub.text,
                                    sub.uid,
                                    sub.name,
                                    True,
                                    item.cid,
                                )
                            )
        if not valid:
            raise Problem("无法读取该视频的评论列表，请检查作品权限或网页变化")
        return list(self.comments.values())

    def locate(self, item):
        rows = self.page.locator(ROWS[self.key]).filter(visible=True)
        rows.first.wait_for()
        # 有平台编号时必须精确一致。无编号时同时校验唯一作者链接和正文。
        matches = []
        unique = (
            sum(
                c.uid == item.uid and clean(c.text) == clean(item.text)
                for c in self.comments.values()
            )
            == 1
        )
        for row in rows.all():
            ident = row.evaluate("""el=>el.dataset.commentId || el.dataset.cid || el.dataset.rpid ||
                el.getAttribute('rpid') || (el.id.startsWith('comment-') ? el.id.slice(8) : '')""")
            if ident and ident != item.cid:
                continue
            if not ident:
                if not unique or not re.fullmatch("[a-zA-Z0-9_-]+", item.uid):
                    continue
                scope = row
                if self.key == "bili" and row.locator("bili-comment-renderer").count():
                    scope = row.locator("bili-comment-renderer").first
                if self.key == "dy" and row.locator(".comment-item-info-wrap").count():
                    scope = row.locator(".comment-item-info-wrap").first
                anchor = scope.locator('a[href*="' + item.uid + '"]').first
                if (
                    not anchor.count()
                    or urlsplit(anchor.get_attribute("href"))
                    .path.rstrip("/")
                    .split("/")[-1]
                    != item.uid
                ):
                    continue
            body = visible(row, TEXT[self.key])
            if body.count() and clean(body.inner_text()) != clean(item.text):
                continue
            if not body.count() and (
                not clean(item.text)
                or not row.get_by_text(item.text, exact=True).count()
            ):
                continue
            matches.append(row)
        if len(matches) != 1:
            raise Problem("未唯一定位目标评论，已暂停以防误回")
        return matches[0]

    def prepare(self, item, reply, *, rehearsal=False):
        self.guard()
        row = self.locate(item)
        handle = row.element_handle()
        trigger = visible(
            row,
            {
                "xhs": ".right .interactions .reply, .interactions .reply",
                "dy": '[data-e2e="comment-reply"]',
                "bili": "bili-comment-renderer bili-comment-action-buttons-renderer #reply, .reply-btn",
            }[self.key],
        )
        if not trigger.count():
            trigger = words(row, "回复")
        if not trigger.count():
            raise Problem("未找到目标评论的回复入口")
        trigger.click()
        panel = row
        for _ in range(15):
            self.page.wait_for_timeout(160)
            if (
                self.key == "bili"
                and row.locator("#reply-container bili-comment-box").count()
            ):
                panel = row.locator("#reply-container bili-comment-box")
            edit = panel.locator(EDITOR).filter(visible=True)
            if (
                edit.count()
                or self.key == "xhs"
                and self.page.locator(".bottom [contenteditable=true]")
                .filter(visible=True)
                .count()
            ):
                break
        if edit.count() != 1:
            # 部分平台共用底部输入框，必须明确显示正在回复的对象。
            if (
                not item.name
                or sum(c.name == item.name for c in self.comments.values()) != 1
            ):
                raise Problem("无法确认共用回复框的目标用户")
            pattern = re.compile(
                r"^回复\s*[@：:]?\s*" + re.escape(item.name) + r"\s*[:：]?\s*$"
            )
            edit = self.page.get_by_placeholder(pattern).filter(visible=True)
            if not edit.count():
                for field in (
                    self.page.locator("[contenteditable=true][data-placeholder]")
                    .filter(visible=True)
                    .all()
                ):
                    if pattern.fullmatch(field.get_attribute("data-placeholder") or ""):
                        edit = field
                        break
            hosts = (
                self.page.locator(PANEL)
                .filter(visible=True)
                .filter(has=self.page.locator(BUTTON))
            )
            if edit.count() != 1:
                candidates = hosts.filter(has=self.page.get_by_text(pattern))
                if not candidates.count():
                    raise Problem("没有检测到明确的回复对象，已取消发送")
                panel = candidates.last
                edit = panel.locator(EDITOR).filter(visible=True)
            else:
                panel = hosts.filter(has=edit)
                if panel.count() > 1:
                    panel = panel.last
        if edit.count() != 1 or panel.count() != 1:
            raise Problem("未找到唯一的回复框")
        field_handle = edit.element_handle()
        value = "el => el.value ?? el.innerText"
        if edit.evaluate(value).strip():
            raise Problem("回复框已有内容，已保留原文并暂停")

        def fill_and_validate():
            edit.fill(reply)
            self.page.wait_for_timeout(300)
            if edit.evaluate(value).strip() != reply:
                raise Problem("编辑器回读内容不一致，已停止")
            buttons = (
                panel.locator(BUTTON)
                .filter(visible=True)
                .filter(has_text=re.compile(r"^\s*(发送|发布|发表|提交)\s*$"))
            )
            if self.key == "bili" and panel.locator("#pub button").count():
                buttons = (
                    panel.locator("#pub button")
                    .filter(visible=True)
                    .filter(has_text=re.compile(r"^\s*发布\s*$"))
                )
            if self.key == "dy" and not buttons.count():
                # 新版抖音行内回复只有图标，不可按顺序猜测按钮。
                buttons = panel.locator(
                    '.commentInput-right-ct span:has(> svg > path[d^="M17.5 30C23.851"])'
                ).filter(visible=True)
            if buttons.count() != 1:
                raise Problem("无法唯一核对发送控件，已停止")
            return buttons

        if rehearsal:
            # 实测富文本框 fill('') 可能短暂显示为空，随后旧文字会恢复。
            try:
                fill_and_validate()
            finally:
                field_handle.press("Control+a")
                field_handle.press("Backspace")
                self.page.wait_for_timeout(450)
                if field_handle.evaluate(value).strip():
                    raise Problem("未能确认试填内容已清空，请核实网页草稿")
            return None
        buttons = fill_and_validate()

        # 页面检查放在数据库占位前，暂停操作可以取消尚在核对的回复。
        self.guard()
        if not self.locate(item).evaluate("(el,original)=>el===original", handle):
            raise Problem("目标评论已变化")
        if (
            edit.count() != 1
            or not edit.evaluate("(el,original)=>el===original", field_handle)
            or edit.evaluate(value).strip() != reply
            or buttons.count() != 1
        ):
            raise Problem("回复框状态发生变化")
        button = buttons.element_handle()
        button.click(trial=True)

        def submit():
            self.pending.clear()
            button.click(timeout=1500)
            for _ in range(20):
                self.page.wait_for_timeout(350)
                while self.pending:
                    resp = self.pending.pop(0)
                    if resp.request.method == "POST" and urlsplit(resp.url).path.rstrip(
                        "/"
                    ).endswith(WRITE[self.key]):
                        return resp.ok and self.receipt(resp.json(), item, reply)
            return False

        return submit

    def receipt(self, obj, item, reply):
        if self.key == "dy":
            data = obj.get("comment") or {}
            parent = data.get("reply_id")
            text = data.get("text")
            ok = obj.get("status_code") == 0 and data.get("cid")
        elif self.key == "xhs":
            data = (obj.get("data") or {}).get("comment") or {}
            parent = (data.get("target_comment") or {}).get("id")
            text = data.get("content")
            ok = obj.get("code") == 0 and data.get("id")
        else:
            data = (obj.get("data") or {}).get("reply") or {}
            parent = data.get("parent_str") or data.get("parent")
            text = (data.get("content") or {}).get("message")
            ok = obj.get("code") == 0 and data.get("rpid")
        return bool(ok and str(parent) == item.cid and text == reply)
