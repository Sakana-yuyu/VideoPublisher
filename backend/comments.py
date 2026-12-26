"""每条视频独立调度。点击前持久化占位，绝不自动重放结果未知的回复。"""

import ctypes
import json
import re
import threading
import time
import uuid
from urllib.parse import parse_qs, urlencode, urlsplit

import comment_ai
import comment_catalog
import comment_center
import comment_feed
import comment_pages
import comment_review
import platforms
from comment_ai import validate
from comment_store import Store
from media import Problem

TARGETS = {
    "dy": ("www.douyin.com", "video", r"[0-9]{15,22}"),
    "xhs": ("www.xiaohongshu.com", "explore", r"[0-9a-f]{24}"),
    "bili": ("www.bilibili.com", "video", r"BV[0-9A-Za-z]{10}"),
}


def protect(data, decrypt=False):
    """分享参数、云端密钥与评论仅允许当前 Windows 用户解密。"""
    if not data:
        return b""

    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]

    buf = ctypes.create_string_buffer(data)
    src, dest = Blob(len(data), ctypes.addressof(buf)), Blob()
    lib = ctypes.windll.crypt32
    fn = lib.CryptUnprotectData if decrypt else lib.CryptProtectData
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dest)):
        raise Problem("本机无法处理加密数据，请检查 Windows 用户")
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


class CommentService:
    def __init__(self, service):
        self.app = service
        self.testing = set()
        self.preview = None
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
        UPDATE monitors SET enabled=0, revision=revision+1,
          note='旧版任务已暂停，请编辑 AI 回复设置'
          WHERE enabled=1 AND json_type(rules)='array';
        """)

        self.store = Store(service, protect, target)
        self.review = comment_review.Review(self)
        self.sync = {}
        self.last_scan = {}
        self.backfill = None
        self.model_job = None
        self.model_result = None
        self.next_poll = time.time() + 15
        self.sql("""CREATE TABLE IF NOT EXISTS comment_preferences(
            id INTEGER PRIMARY KEY CHECK(id=1), minutes INTEGER NOT NULL)""")
        self.sql("INSERT OR IGNORE INTO comment_preferences VALUES(1,10)")
        self.minutes = self.rows("SELECT minutes FROM comment_preferences")[0][
            "minutes"
        ]
        self.sql(
            "CREATE TABLE IF NOT EXISTS publish_watch(task INTEGER PRIMARY KEY,due REAL,tries INTEGER DEFAULT 0)"
        )
        with self.store.atomic():
            for key in TARGETS:
                self.store.bind(key)
                self.sql(
                    "INSERT OR IGNORE INTO sync_state VALUES(?,0,'尚未同步',0,0)",
                    (key,),
                )

    def watch(self, ident):
        self.sql(
            """INSERT OR IGNORE INTO publish_watch(task,due)
            SELECT id,? FROM tasks WHERE id=? AND platform IN ('dy','xhs','bili') AND rehearsal=0 AND status='submitted'""",
            (time.time() + 30, ident),
        )

    def progress(self, key, note):
        with self.app.lock:
            self.sql("UPDATE sync_state SET note=? WHERE platform=?", (note, key))

    def inbox_job(self, key, show, group=None, stop=None):
        try:
            note = comment_center.sync(
                self,
                key,
                show,
                lambda message: self.progress(key, message),
                only=group,
                stop=stop,
            )
            self.app.state(key, "已连接")
            if group:
                # 有待回复评论的作品仍由详情页核对账号和目标，未变化的作品延后检查。
                with self.app.lock:
                    for row in group.values():
                        if "未能核对" in note or "上限" in note:
                            continue
                        self.sql(
                            """UPDATE monitors SET checked=?,due=?,note='统一检查完成，暂无新评论'
                            WHERE id=? AND revision=? AND enabled=1 AND NOT EXISTS (
                            SELECT 1 FROM comment_inbox i LEFT JOIN comment_receipts r USING(platform,video,cid)
                            WHERE i.platform=? AND i.video=? AND i.kind='pending' AND i.created>? AND r.cid IS NULL)""",
                            (
                                time.time(),
                                time.time() + 90,
                                row["id"],
                                row["revision"],
                                key,
                                row["video"],
                                row["since"],
                            ),
                        )
        except Problem as exc:
            note = str(exc)
            if isinstance(exc, platforms.LoginRequired):
                self.app.state(key, "请重新登录")
                with self.app.lock:
                    self.pause_platform(key, note)
        except Exception as exc:  # noqa: BLE001 不输出浏览器请求数据
            note = f"同步中断（{type(exc).__name__}），请核对登录状态和作品权限"
        with self.app.lock:
            if stop is not None:
                self.backfill = None
            if group:
                self.last_scan[key] = time.time()
            self.sql(
                "UPDATE sync_state SET checked=?,note=?,running=0 WHERE platform=?",
                (time.time(), note, key),
            )
            self.app.active.discard(key)

    def start_inbox(self, key, show, group=None, history=False):
        self.check_login(key)
        if key in self.app.active or len(self.app.active) >= 3:
            raise Problem("浏览器正忙，请稍后重试")
        self.sql(
            "UPDATE sync_state SET running=1,requested=0,note='正在同步账号作品与评论…' WHERE platform=?",
            (key,),
        )
        self.app.active.add(key)
        if history:
            self.backfill = threading.Event()
        threading.Thread(
            target=self.inbox_job,
            args=(key, show, group, self.backfill if history else None),
            daemon=True,
        ).start()

    def background_jobs(self):
        now = time.time()
        for job in self.rows(
            "SELECT platform FROM sync_state WHERE requested>? AND running=0",
            (now - 120,),
        ):
            key = job["platform"]
            if key in self.app.active:
                continue
            try:
                self.start_inbox(key, False)
            except Problem as exc:
                self.sql(
                    "UPDATE sync_state SET requested=0,note=? WHERE platform=?",
                    (str(exc), key),
                )
            return True
        for job in self.rows(
            """SELECT w.task,w.tries,t.platform FROM publish_watch w JOIN tasks t ON t.id=w.task
                LEFT JOIN published_links l ON l.task=t.id WHERE w.due<=? AND w.tries<3 AND l.task IS NULL
                AND t.status='submitted' AND t.rehearsal=0""",
            (now,),
        ):
            key = job["platform"]
            if key in self.app.active:
                continue
            self.sql(
                "UPDATE publish_watch SET tries=tries+1,due=? WHERE task=?",
                (now + [150, 720, 1800][job["tries"]], job["task"]),
            )
            try:
                self.action({"op": "comment_sync", "platform": key, "show": False})
            except Problem:
                continue
            return True
        # 只读轮询不依赖回复开关。一次只启动一个平台，已在运行的手动同步也算一次。
        if self.minutes and now >= self.next_poll:
            self.next_poll = now + 10
            if self.rows("SELECT 1 FROM sync_state WHERE running=1"):
                return False
            for job in self.rows(
                """SELECT s.platform FROM sync_state s JOIN accounts a USING(platform)
                   WHERE a.state IN ('已连接','待检测') AND s.checked<=?
                   ORDER BY s.checked,s.platform""",
                (now - self.minutes * 60,),
            ):
                key = job["platform"]
                if key not in self.app.active:
                    self.start_inbox(key, False)
                    return True
        return False

    def url(self, row):
        host, prefix, _ = TARGETS[row["platform"]]
        url = f"https://{host}/{prefix}/{row['video']}"
        if row["extra"]:
            url += "?" + protect(row["extra"], True).decode()
        return url

    def pause_platform(self, key, note):
        self.sql(
            "UPDATE monitors SET enabled=0,note=?,revision=revision+1 WHERE platform=? AND enabled=1",
            (note, key),
        )

    def sync_job(self, key, show):
        try:
            entries = comment_catalog.read(self.app.profiles, key, show)
            result = self.store.add(key, entries)
            self.app.state(key, "已连接")
            note = f"读取 {result['total']} 条，新增 {result['added']} 条"
        except Problem as exc:
            note = str(exc)
            if isinstance(exc, platforms.LoginRequired):
                self.app.state(key, "请重新登录")
                with self.app.lock:
                    self.pause_platform(key, note)
        except Exception:  # noqa: BLE001 页面数据可能含有分享凭据
            note = "同步失败，请检查登录状态或批量导入链接"
        with self.app.lock:
            self.sync[key] = {"running": False, "note": note}
            self.app.active.discard(key)

    def batch(self, data):
        key = data["platform"]
        selected = data.get("selected", [])
        enable = data["op"] == "comment_batch_enable"
        if not selected or len({s["id"] for s in selected}) != len(selected):
            raise Problem("请勾选视频，不能重复选择")
        if enable:
            if data.get("confirmed") is not True or not data.get("version"):
                raise Problem("请确认模型服务和自动回复范围")
            self.store.server(data["provider"], data["version"])
            self.check_login(key)
        with self.store.atomic():
            now = time.time()
            for s in selected:
                rows = self.rows(
                    "SELECT * FROM monitors WHERE platform=? AND video=? AND id=? AND revision=?",
                    (key, s["video"], s["id"], s["revision"]),
                )
                if (
                    not rows
                    or bool(rows[0]["enabled"]) == enable
                    or s["id"] in self.testing
                ):
                    raise Problem("视频状态已变化，请刷新后重新选择")
                if enable:
                    config = json.loads(rows[0]["rules"])
                    if (
                        not isinstance(config, dict)
                        or not config.get("context", "").strip()
                    ):
                        raise Problem("请先补充视频背景 " + s["video"])
                    config = validate({**config, "provider": data["provider"]})
                    self.sql(
                        "UPDATE monitors SET rules=?,mode=?,enabled=1,since=?,due=0,checked=0,revision=revision+1,note='等待首次检查' WHERE id=?",
                        (
                            json.dumps(config, ensure_ascii=False),
                            comment_review.mode(data),
                            now,
                            s["id"],
                        ),
                    )
                else:
                    self.sql(
                        "UPDATE monitors SET enabled=0,revision=revision+1,note='已暂停' WHERE id=?",
                        (s["id"],),
                    )
        return len(selected)

    def check_login(self, key):
        if key not in TARGETS or not self.rows(
            "SELECT 1 FROM accounts WHERE platform=? AND state IN ('已连接','待检测')",
            (key,),
        ):
            raise Problem("请先在账号管理中登录对应平台")

    def preview_job(self, job, config, text, version, analysis=False):
        try:
            if analysis:
                local = self.store.server(config["provider"], version)
                if local["protocol"] != "ollama":
                    raise Problem("评论分析只支持本机模型")
                result = {"reply": comment_ai.analyze(local["model"], text)}
            else:
                result = {"reply": self.store.generate(config, text, version)}
        except Problem as exc:
            result = {"error": str(exc)}
        except Exception:  # noqa: BLE001 不返回模型原文或评论内容
            result = {"error": "模型服务异常，请检查配置后重试"}
        with self.app.lock:
            self.preview = (job, result)

    def fetch_models(self, job, config):
        try:
            result = {"models": comment_ai.discover(*config)}
        except Problem as exc:
            result = {"error": str(exc)}
        except Exception:  # noqa: BLE001 不暴露密钥和服务响应
            result = {"error": "读取模型列表失败，请检查模型服务"}
        with self.app.lock:
            if job == self.model_job:
                self.model_result = result

    def action(self, data):
        op = data["op"]
        if op == "comment_models":
            config = self.store.discovery_config(data)
            self.model_result = None
            self.model_job = uuid.uuid4().hex
            threading.Thread(
                target=self.fetch_models, args=(self.model_job, config), daemon=True
            ).start()
            return self.model_job
        if op == "comment_models_result":
            if data.get("job") != self.model_job:
                raise Problem("模型服务已切换，请刷新")
            return self.model_result
        if op == "comment_local_models":
            return comment_ai.local_models()
        if op == "comment_feed":
            return comment_feed.feed(
                self.rows,
                protect,
                **{
                    k: data[k]
                    for k in ("platform", "video", "status", "query", "page")
                    if k in data
                },
            )
        if op == "comment_interval":
            minutes = data.get("minutes")
            if type(minutes) is not int or minutes not in (0, 5, 10, 15, 30, 60):
                raise Problem("请选择有效的同步间隔")
            self.sql("UPDATE comment_preferences SET minutes=? WHERE id=1", (minutes,))
            self.minutes = minutes
            self.next_poll = time.time()
            return
        if op == "comment_sync_inbox":
            return self.start_inbox(data["platform"], False)
        if op == "comment_backfill":
            return self.start_inbox("bili", False, history=True)
        if op == "comment_stop_backfill":
            if self.backfill:
                self.backfill.set()
            return
        if op == "comment_providers":
            import sys

            return {
                "providers": self.store.servers(),
                "reviews": self.review.summary(),
                "changes": self.app.db.total_changes,
                "minutes": self.minutes,
                "backfill": self.backfill is not None,
                "sync": self.sync.copy(),
                "inbox": {
                    r["platform"]: r for r in self.rows("SELECT * FROM sync_state")
                },
                "mcp": sys.executable if getattr(sys, "frozen", False) else "",
            }
        if op in ("comment_provider_save", "comment_provider_delete"):
            if self.testing:
                raise Problem("请在试填结束后再调整模型服务")
            return self.store.provider(data)
        if op == "comment_video_page":
            return comment_feed.feed(
                self.rows,
                protect,
                platform=data["platform"],
                video=data["video"],
                page=data.get("page", 0),
                page_size=3,
            )
        if op == "comment_history":
            return self.store.history(data)
        if op == "comment_import":
            return self.store.add(
                data["platform"],
                [
                    (line.strip(), "", "")
                    for line in data["links"].splitlines()
                    if line.strip()
                ],
            )
        if op == "comment_sync":
            key = data["platform"]
            self.check_login(key)
            if key in self.app.active or len(self.app.active) >= 3:
                raise Problem("浏览器正忙，请稍后重试")
            self.app.active.add(key)
            self.sync[key] = {"running": True, "note": "正在读取创作者中心的视频…"}
            threading.Thread(
                target=self.sync_job, args=(key, False), daemon=True
            ).start()
            return
        if op in (
            "comment_review_send",
            "comment_review_skip",
            "comment_review_save",
            "comment_review_restore",
        ):
            return self.review.action(data)
        if op in ("comment_batch_enable", "comment_batch_pause"):
            return self.batch(data)
        if op in ("comment_preview", "comment_analyze"):
            if self.preview and self.preview[1] is None:
                raise Problem("正在调用模型，请稍后再试")
            config = (
                {"provider": data.get("provider")}
                if op == "comment_analyze"
                else validate(data.get("rules"))
            )
            job = uuid.uuid4().hex
            self.preview = (job, None)
            threading.Thread(
                target=self.preview_job,
                args=(
                    job,
                    config,
                    data.get("text"),
                    data.get("version"),
                    op == "comment_analyze",
                ),
                daemon=True,
            ).start()
            return job
        if op == "comment_result":
            if not self.preview or data.get("job") != self.preview[0]:
                raise Problem("本次预览已过期")
            result = self.preview[1]
            if result is not None:
                self.preview = None
            return result
        if op == "comment_status":
            items = self.rows("""SELECT id,platform,video,rules,enabled,mode,checked,since,note,revision,
            (SELECT published_at FROM video_times d WHERE d.platform=m.platform AND d.video=m.video) AS published_at,
            (SELECT task FROM published_links l WHERE l.platform=m.platform AND l.video=m.video) AS published,
            (SELECT title FROM video_titles t WHERE t.platform=m.platform AND t.video=m.video) AS title,
            (SELECT count(*) FROM comment_inbox i WHERE i.platform=m.platform AND i.video=m.video) AS total,
            (SELECT count(*) FROM comment_receipts r WHERE r.platform=m.platform AND r.video=m.video AND status='sent') AS sent,
            (SELECT count(*) FROM comment_receipts r WHERE r.platform=m.platform AND r.video=m.video AND status='unknown') AS uncertain
            FROM monitors m ORDER BY published_at DESC,id DESC""")
            for item in items:
                item["testing"] = item["id"] in self.testing
                item["rules"] = json.loads(item["rules"])
                if isinstance(item["rules"], list):
                    item["legacy"] = item["rules"]
                    item["rules"] = None
                item["receipts"] = self.rows(
                    "SELECT cid,stamp,status FROM comment_receipts WHERE platform=? AND video=? ORDER BY stamp DESC LIMIT 10",
                    (item["platform"], item["video"]),
                )
            return items
        ident = data.get("id")
        if op == "comment_save" and not ident:
            key = data["platform"]
            video, extra = target(key, data["url"])
            rules = json.dumps(validate(data["rules"], draft=True), ensure_ascii=False)
            with self.store.atomic():
                result = self.sql(
                    "INSERT OR IGNORE INTO monitors(platform,video,extra,rules) VALUES(?,?,?,?)",
                    (key, video, extra, rules),
                )
                if not result.rowcount:
                    raise Problem("该视频已有规则，请编辑已有任务")
                self.store.title(key, video, data.get("title", ""))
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
            rules = json.dumps(validate(data["rules"], draft=True), ensure_ascii=False)
            video, extra = target(row["platform"], data["url"])
            if data["platform"] != row["platform"] or row["video"] != video:
                raise Problem("编辑时不能更换作品，请新建任务")
            self.store.title(row["platform"], video, data.get("title", ""))
            self.sql(
                "UPDATE monitors SET rules=?,extra=?,revision=revision+1,note='规则已更新，请重新开启' WHERE id=?",
                (rules, extra or row["extra"], ident),
            )
        elif op in ("comment_enable", "comment_test", "comment_collect"):
            if op != "comment_collect":
                config = validate(json.loads(row["rules"]))
                self.store.server(config["provider"], data.get("version"))
            if (
                (op == "comment_enable" and data.get("confirmed") is not True)
                or data.get("video") != row["video"]
                or (
                    op != "comment_collect"
                    and data.get("rules") != json.loads(row["rules"])
                )
            ):
                raise Problem("请确认视频与 AI 回复设置")
            self.check_login(row["platform"])
            if op != "comment_enable":
                key = row["platform"]
                if key in self.app.active or len(self.app.active) >= 3:
                    raise Problem("浏览器正忙，请稍后再试")
                self.testing.add(ident)
                self.app.active.add(key)
                self.sql(
                    "UPDATE monitors SET note='正在读取评论，不发送回复' WHERE id=?",
                    (ident,),
                )
                threading.Thread(
                    target=self.run,
                    args=(row,),
                    kwargs={"rehearsal": True}
                    if op == "comment_test"
                    else {"collect": True},
                    daemon=True,
                ).start()
                return
            self.sql(
                "UPDATE monitors SET mode=?,enabled=1,since=?,due=0,checked=0,revision=revision+1,note='等待首次检查' WHERE id=?",
                (comment_review.mode(data), time.time(), ident),
            )
        else:
            raise Problem("未知评论操作")

    def tick(self):
        if len(self.app.active) >= 3 or self.app.shutdown.is_set():
            return
        if self.review.tick() or self.background_jobs():
            return
        due = self.rows(
            "SELECT * FROM monitors WHERE enabled=1 AND due<=? ORDER BY due,id",
            (time.time(),),
        )
        for row in due:
            key = row["platform"]
            if key in self.app.active:
                continue
            group = {r["video"]: r for r in due if r["platform"] == key}
            if len(group) > 1 and time.time() - self.last_scan.get(key, 0) > 80:
                self.last_scan[key] = time.time()
                try:
                    self.start_inbox(key, False, group)
                except Problem as exc:
                    self.pause_platform(key, str(exc))
                break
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
        rules = validate(json.loads(row["rules"]))
        sent = 0
        generated = 0
        items = view.read()
        self.store.ingest(row, items, getattr(view, "account", None))
        if row.get("mode") != "auto":
            return "人工审核中，新增评论将生成草稿，等待确认"
        for item in items:
            if not self.live(row) or sent >= 3 or generated >= 8:
                break
            if (
                not row["since"] < item.created <= time.time()
                or item.has_reply
                or item.uid == getattr(view, "account", None)
                or not item.cid
            ):
                continue
            pk = (row["platform"], row["video"], item.cid)
            if not self.rows(
                "SELECT 1 FROM comment_inbox WHERE platform=? AND video=? AND cid=? AND kind='pending'",
                pk,
            ):
                continue
            if self.rows(
                "SELECT 1 FROM comment_receipts WHERE platform=? AND video=? AND cid=?",
                pk,
            ):
                continue
            generated += 1
            reply = self.store.generate(rules, item.text)
            if not self.live(row):
                break
            if not reply:
                with self.app.lock:
                    self.sql(
                        "INSERT OR IGNORE INTO comment_receipts VALUES(?,?,?,?,'skipped')",
                        (*pk, time.time()),
                    )
                continue
            submit = view.prepare(item, reply)
            with self.app.lock:
                if not self.live(row):
                    break
                if not self.store.reserve(pk, reply):
                    continue
            self.submit(pk, submit)
            sent += 1
        return f"本轮已回复 {sent} 条" if sent else "检查完成，暂无需要回复的新评论"

    def submit(self, pk, submit):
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

    def test_form(self, row, view):
        rules = validate(json.loads(row["rules"]))
        items = view.read()
        candidates = [c for c in items if c.uid != view.account]
        summary = f"读取 {len(items)} 条一级评论"
        for item in candidates[:3]:
            reply = self.store.generate(rules, item.text)
            if reply:
                break
        else:
            return summary + "，AI 未生成可用回复，未试填"
        # 试填只用已有评论验证控件，不调用生产处理流程，不写发送占位。
        context = view.page.context
        context.route("**/*", lambda route: route.abort())
        context.set_offline(True)
        view.prepare(item, reply, rehearsal=True)
        return summary + "，已断网试填并清空 1 条，未发送"

    def run(self, row, *, rehearsal=False, collect=False):
        key = row["platform"]
        ok = False
        note = "网页访问异常，已暂停，请检查网络或页面"
        try:
            url = self.url(row)
            with platforms.browser(
                self.app.profiles, key, show=False, navigate=False
            ) as page:
                view = comment_pages.VideoPage(page, key, url, row["video"])
                if collect:
                    items = view.read()
                    self.store.ingest(dict(row, since=time.time()), items, view.account)
                    note = f"读取 {len(items)} 条一级评论，已去重入库，未调用模型"
                elif rehearsal:
                    page.context.route_web_socket("**/*", lambda ws: ws.close())
                    note = self.test_form(row, view)
                else:
                    note = self.process(row, view)
            ok = not (rehearsal or collect)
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
