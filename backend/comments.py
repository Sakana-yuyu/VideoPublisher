"""每条视频独立调度。点击前持久化占位，绝不自动重放结果未知的回复。"""

import ctypes
import json
import re
import threading
import time
import unicodedata
from urllib.parse import parse_qs, urlencode, urlsplit

import comment_pages
import platforms
from media import Problem

TARGETS = {
    "dy": ("www.douyin.com", "video", r"[0-9]{15,22}"),
    "xhs": ("www.xiaohongshu.com", "explore", r"[0-9a-f]{24}"),
    "bili": ("www.bilibili.com", "video", r"BV[0-9A-Za-z]{10}"),
}


def protect(data, decrypt=False):
    """小红书分享参数仅允许当前 Windows 用户解密。"""
    if not data:
        return b""

    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]

    buf = ctypes.create_string_buffer(data)
    src, dest = Blob(len(data), ctypes.addressof(buf)), Blob()
    lib = ctypes.windll.crypt32
    fn = lib.CryptUnprotectData if decrypt else lib.CryptProtectData
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dest)):
        raise Problem("本机无法处理分享参数，请重新粘贴链接")
    try:
        return ctypes.string_at(dest.data, dest.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dest.data))


def target(key, raw):
    if key not in TARGETS or not isinstance(raw, str) or len(raw) > 4096:
        raise Problem("请选择平台并填写完整视频链接或作品 ID")
    host, prefix, pattern = TARGETS[key]
    raw = raw.strip()
    if re.fullmatch(pattern, raw):
        return raw, b""
    try:
        link = urlsplit(raw)
    except ValueError:
        raise Problem("链接格式错误") from None
    path = link.path
    if key == "dy" and (path == "/" or path.startswith("/user/")):
        modal = parse_qs(link.query).get("modal_id", [])
        if len(modal) == 1:
            path = "/video/" + modal[0]
    if key == "xhs":
        path = path.replace("/discovery/item/", "/explore/", 1)
        path = re.sub(r"^/user/profile/[0-9a-f]{24}/", "/explore/", path)
    hit = re.fullmatch(f"/{prefix}/({pattern})/?", path)
    if link.scheme != "https" or link.netloc not in (host, host[4:]) or not hit:
        raise Problem("请粘贴对应平台浏览器地址栏的完整 HTTPS 视频链接，短链请先展开")
    extra = {}
    if key == "xhs":
        query = parse_qs(link.query)
        extra = {k: query[k][0] for k in ("xsec_token", "xsec_source") if k in query}
    return hit[1], protect(urlencode(extra).encode())


def normalized(s):
    return unicodedata.normalize("NFKC", s).lower().strip()


def validate(groups):
    if not isinstance(groups, list) or not 1 <= len(groups) <= 12:
        raise Problem("每个视频可设置 1 至 12 组回复")
    result = []
    used = set()
    for pair in groups:
        keys = [v.strip() for v in re.split("[,，、\n]", pair["keywords"]) if v.strip()]
        reply = pair["reply"].strip()
        if not 1 <= len(keys) <= 20 or any(
            not normalized(k) or len(k) > 40 for k in keys
        ):
            raise Problem("每组请填写 1 至 20 个关键词，每个最多 40 字")
        if not 1 <= len(reply) <= 200 or any(ord(c) < 32 for c in reply):
            raise Problem("请填写 1 至 200 字的单行回复")
        for k in keys:
            if normalized(k) in used:
                raise Problem("同一视频内关键词不能重复")
            used.add(normalized(k))
        result.append({"keywords": "，".join(keys), "reply": reply})
    return result


def match(groups, text):
    text = normalized(text)
    return next(
        (
            p["reply"]
            for p in groups
            if any(normalized(k) in text for k in p["keywords"].split("，"))
        ),
        None,
    )


class CommentService:
    def __init__(self, service):
        self.app = service
        self.testing = set()
        self.rows = service.rows
        self.sql = service.db.execute
        service.db.executescript("""
        CREATE TABLE IF NOT EXISTS monitors(
            id INTEGER PRIMARY KEY AUTOINCREMENT,platform TEXT NOT NULL,video TEXT NOT NULL,
            extra BLOB, rules TEXT NOT NULL,enabled INTEGER DEFAULT 0, since REAL DEFAULT 0,
            due REAL DEFAULT 0,checked REAL DEFAULT 0, revision INTEGER DEFAULT 0,
            note TEXT DEFAULT '已保存，尚未开启', UNIQUE(platform,video));
        CREATE TABLE IF NOT EXISTS comment_receipts(
            platform TEXT, video TEXT, cid TEXT, stamp REAL, status TEXT,
            PRIMARY KEY(platform,video,cid));
        UPDATE monitors SET enabled=0, note='发送中断，请核实后开启'
          WHERE EXISTS(SELECT 1 FROM comment_receipts r WHERE r.platform=monitors.platform
            AND r.video=monitors.video AND r.status='sending');
        UPDATE comment_receipts SET status='unknown' WHERE status='sending';
        """)

    def pause_platform(self, key, note):
        self.sql(
            "UPDATE monitors SET enabled=0,note=?,revision=revision+1 WHERE platform=? AND enabled=1",
            (note, key),
        )

    def action(self, data):
        op = data["op"]
        if op == "comment_status":
            items = self.rows("""SELECT id,platform,video,rules,enabled,checked,since,note,
            (SELECT count(*) FROM comment_receipts r WHERE r.platform=m.platform AND r.video=m.video AND status='sent') AS sent,
            (SELECT count(*) FROM comment_receipts r WHERE r.platform=m.platform AND r.video=m.video AND status='unknown') AS uncertain
            FROM monitors m ORDER BY id DESC""")
            for item in items:
                item["testing"] = item["id"] in self.testing
                item["rules"] = json.loads(item["rules"])
                item["receipts"] = self.rows(
                    "SELECT cid,stamp,status FROM comment_receipts WHERE platform=? AND video=? ORDER BY stamp DESC LIMIT 10",
                    (item["platform"], item["video"]),
                )
            return items
        ident = data.get("id")
        if op == "comment_save" and not ident:
            key = data["platform"]
            video, extra = target(key, data["url"])
            rules = json.dumps(validate(data["rules"]), ensure_ascii=False)
            result = self.sql(
                "INSERT OR IGNORE INTO monitors(platform,video,extra,rules) VALUES(?,?,?,?)",
                (key, video, extra, rules),
            )
            if not result.rowcount:
                raise Problem("该视频已有规则，请编辑已有任务")
            return result.lastrowid
        rows = self.rows("SELECT * FROM monitors WHERE id=?", (ident,))
        if not rows:
            raise Problem("监控任务不存在")
        row = rows[0]
        if ident in self.testing:
            raise Problem("正在断网试填，请等待检查结束")
        if op == "comment_pause":
            self.sql(
                "UPDATE monitors SET enabled=0,revision=revision+1,note='已暂停' WHERE id=?",
                (ident,),
            )
            return
        if row["enabled"]:
            raise Problem("请先暂停此视频")
        if op == "comment_delete":
            self.sql("DELETE FROM monitors WHERE id=?", (ident,))
        elif op == "comment_save":
            rules = json.dumps(validate(data["rules"]), ensure_ascii=False)
            video, extra = target(row["platform"], data["url"])
            if data["platform"] != row["platform"] or row["video"] != video:
                raise Problem("编辑时不能更换作品，请新建任务")
            self.sql(
                "UPDATE monitors SET rules=?,extra=?,revision=revision+1,note='规则已更新，请重新开启' WHERE id=?",
                (rules, extra or row["extra"], ident),
            )
        elif op in ("comment_enable", "comment_test"):
            if (
                (op == "comment_enable" and data.get("confirmed") is not True)
                or data.get("video") != row["video"]
                or data.get("rules") != json.loads(row["rules"])
            ):
                raise Problem("请确认视频与自动回复内容")
            if not self.rows(
                "SELECT 1 FROM accounts WHERE platform=? AND state IN ('已连接','待检测')",
                (row["platform"],),
            ):
                raise Problem("请先在账号管理中登录对应平台")
            if op == "comment_test":
                key = row["platform"]
                if key in self.app.active or len(self.app.active) >= 3:
                    raise Problem("浏览器正忙，请稍后再试")
                self.testing.add(ident)
                self.app.active.add(key)
                self.sql(
                    "UPDATE monitors SET note='正在读取评论，试填不会发送' WHERE id=?",
                    (ident,),
                )
                threading.Thread(
                    target=self.run,
                    args=(row,),
                    kwargs={"rehearsal": True},
                    daemon=True,
                ).start()
                return
            self.sql(
                "UPDATE monitors SET enabled=1,since=?,due=0,checked=0,revision=revision+1,note='等待首次检查' WHERE id=?",
                (time.time(), ident),
            )
        else:
            raise Problem("未知评论操作")

    def tick(self):
        if len(self.app.active) >= 3 or self.app.shutdown.is_set():
            return
        for row in self.rows(
            "SELECT * FROM monitors WHERE enabled=1 AND due<=? ORDER BY due,id",
            (time.time(),),
        ):
            key = row["platform"]
            if key in self.app.active:
                continue
            self.app.active.add(key)
            self.sql("UPDATE monitors SET note='正在后台检查' WHERE id=?", (row["id"],))
            threading.Thread(target=self.run, args=(row,), daemon=True).start()
            break

    def live(self, row):
        return not self.app.shutdown.is_set() and bool(
            self.rows(
                "SELECT 1 FROM monitors WHERE id=? AND revision=? AND enabled=1",
                (row["id"], row["revision"]),
            )
        )

    def process(self, row, view):
        rules = json.loads(row["rules"])
        sent = 0
        for item in view.read():
            if not self.live(row) or sent >= 3:
                break
            if (
                not row["since"] < item.created <= time.time()
                or item.has_reply
                or not item.cid
            ):
                continue
            reply = match(rules, item.text)
            pk = (row["platform"], row["video"], item.cid)
            if not reply or self.rows(
                "SELECT 1 FROM comment_receipts WHERE platform=? AND video=? AND cid=?",
                pk,
            ):
                continue
            submit = view.prepare(item, reply)
            with self.app.lock:
                if not self.live(row):
                    break
                if not self.sql(
                    "INSERT OR IGNORE INTO comment_receipts VALUES(?,?,?,?,'sending')",
                    (*pk, time.time()),
                ).rowcount:
                    continue
            status = "unknown"
            try:
                if submit():
                    status = "sent"
            finally:
                with self.app.lock:
                    self.sql(
                        "UPDATE comment_receipts SET status=? WHERE platform=? AND video=? AND cid=?",
                        (status, *pk),
                    )
                    if status != "sent":
                        raise Problem("发送结果待核实，已暂停且不会重发")
            sent += 1
        return f"本轮已回复 {sent} 条" if sent else "检查完成，暂无需要回复的新评论"

    def test_form(self, row, view):
        rules = json.loads(row["rules"])
        items = view.read()
        candidates = [(c, match(rules, c.text)) for c in items if c.uid != view.account]
        hits = [(c, text) for c, text in candidates if text]
        summary = f"读取 {len(items)} 条一级评论，命中 {len(hits)} 条"
        if not hits:
            return summary + "，未试填"
        # 试填只用已有评论验证控件，不调用生产处理流程，不写发送占位。
        context = view.page.context
        context.route("**/*", lambda route: route.abort())
        context.set_offline(True)
        item, reply = hits[0]
        view.prepare(item, reply, rehearsal=True)
        return summary + "，已断网试填并清空 1 条，未发送"

    def run(self, row, *, rehearsal=False):
        key = row["platform"]
        ok = False
        note = "网页访问异常，已暂停，请检查网络或页面"
        try:
            host, prefix, _ = TARGETS[key]
            url = f"https://{host}/{prefix}/{row['video']}"
            if row["extra"]:
                url += "?" + protect(row["extra"], True).decode()
            with platforms.browser(self.app.profiles, key, navigate=False) as page:
                view = comment_pages.VideoPage(page, key, url, row["video"])
                if rehearsal:
                    page.context.route_web_socket("**/*", lambda ws: ws.close())
                    note = self.test_form(row, view)
                else:
                    note = self.process(row, view)
            ok = not rehearsal
        except Problem as exc:
            note = str(exc)
            if isinstance(exc, platforms.LoginRequired):
                self.app.state(key, "请重新登录")
                with self.app.lock:
                    self.pause_platform(key, note)
        except Exception as exc:  # noqa: BLE001 线程边界统一停用异常任务
            # 原始异常可能带有作品分享参数或评论正文，仅显示类型。
            note = f"网页检查中断（{type(exc).__name__}），请核对网络和页面后开启"
        finally:
            with self.app.lock:
                self.app.active.discard(key)
                self.testing.discard(row["id"])
                self.sql(
                    "UPDATE monitors SET enabled=?,note=?,checked=?,due=? WHERE id=? AND revision=?",
                    (
                        int(ok),
                        note,
                        time.time(),
                        time.time() + 90,
                        row["id"],
                        row["revision"],
                    ),
                )
