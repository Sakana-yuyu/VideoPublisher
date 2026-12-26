"""本机标准输入输出服务。发布和评论任务共用账号锁，不导出浏览器凭据。"""

import json
import os
import shutil
import sqlite3
import sys
import threading
import time
from pathlib import Path

import platforms
from comments import CommentService
from media import VIDEO, Problem, covers, fingerprint, frame, local, preview

KEYS = tuple(platforms.URL)
BLOCKING = ("waiting", "running", "sending", "submitted", "unknown")
BUSY = ("waiting", "running", "sending")
LABEL = {
    "waiting": "等待执行",
    "running": "处理中",
    "sending": "提交中",
    "submitted": "已提交",
    "checked": "已检查，未提交",
    "failed": "失败",
    "unknown": "待核实",
    "cancelled": "已取消",
}


def validate(form):
    selected = form["platforms"]
    if (
        not selected
        or len(set(selected)) != len(selected)
        or not set(selected) <= set(KEYS)
    ):
        raise Problem("请选择有效的发布平台")
    for field in ("title", "desc"):
        form[field] = form[field].strip()
        if not form[field]:
            raise Problem("请填写视频标题和简介")
    if "xhs" in selected and len(form["title"]) > 20:
        raise Problem("小红书标题请精简到 20 字以内")
    if "dy" in selected and len(form["title"]) > 30:
        raise Problem("抖音标题请精简到 30 字以内")
    if "bjh" in selected and len(form["title"]) > 30:
        raise Problem("百家号标题请精简到 30 字以内")
    short = form.get("wxShort", "").strip()
    if "wx" in selected and short and not 6 <= len(short) <= 16:
        raise Problem("视频号短标题请填写 6 至 16 字，或留空自动适配")
    if "yt" in selected:
        if form.get("audience") not in ("kids", "general"):
            raise Problem("请选择 YouTube 受众")
        if form.get("visibility") not in ("PUBLIC", "UNLISTED", "PRIVATE"):
            raise Problem("请选择 YouTube 可见性")
    if len(form["title"]) > 80:
        raise Problem("标题请精简到 80 字以内")
    tags = form["tags"]
    if len(tags) > 10 or any(not t or len(t) > 20 or "#" in t for t in tags):
        raise Problem("最多 10 个话题，每个 1 至 20 字")
    if "bili" in selected:
        if not tags:
            raise Problem("B 站投稿需要至少一个标签")
        if form["copyright"] not in ("自制", "转载"):
            raise Problem("请确认 B 站稿件类型")
        if form["copyright"] == "转载" and not form["origin"].strip():
            raise Problem("请填写转载来源")
    if not form.get("cover") and form.get("second") is None:
        raise Problem("请选择一张封面或使用截帧")
    return local(form["video"], VIDEO)


class Service:
    def __init__(self, root):
        self.root = root
        self.profiles = root / "profiles"
        self.images = root / "covers"
        for d in (self.profiles, self.images):
            d.mkdir(exist_ok=True, parents=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(
            root / "publisher.db", check_same_thread=False, isolation_level=None
        )
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=FULL;
            CREATE TABLE IF NOT EXISTS tasks(
              id INTEGER PRIMARY KEY, platform TEXT, digest TEXT, form TEXT, cover TEXT,
              due REAL, rehearsal INTEGER, status TEXT, note TEXT, created REAL);
            CREATE INDEX IF NOT EXISTS dedup ON tasks(platform,digest);
            CREATE TABLE IF NOT EXISTS accounts(platform TEXT PRIMARY KEY, state TEXT);
            UPDATE tasks SET status='unknown',note='提交时意外退出，请核对创作者后台' WHERE status='sending';
            UPDATE tasks SET status='failed',note='提交前中断，可以重试' WHERE status='running';
            UPDATE tasks SET status='failed',note='退出时尚未执行，请手动重试' WHERE status='waiting' AND due<=created;
            UPDATE accounts SET state='待检测' WHERE state IN ('登录中','检测中');
        """)
        self.active = set()
        self.shutdown = threading.Event()
        self.comments = CommentService(self)

    def rows(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    def state(self, key, status):
        with self.lock:
            self.db.execute(
                "INSERT OR REPLACE INTO accounts VALUES (?,?)", (key, status)
            )

    def account(self, key, op):
        try:
            platforms.check(self.profiles, key, op == "login")
            self.state(key, "已连接")
        except Problem as exc:
            self.state(key, str(exc))
        except Exception:
            self.state(key, "登录窗口关闭或访问失败，请重试")
        finally:
            with self.lock:
                self.active.discard(key)

    def duplicate(self, key, digest, exclude=0):
        rows = self.rows(
            "SELECT status FROM tasks WHERE platform=? AND digest=? AND rehearsal=0 AND id!=?",
            (key, digest, exclude),
        )
        if any(r["status"] in BLOCKING for r in rows):
            raise Problem(
                platforms.NAMES[key]
                + "已有相同视频的任务、提交记录或待核实项，已阻止重复发布"
            )

    def enqueue(self, data):
        form = data["form"]
        video = validate(form)
        due = float(data.get("due", 0))
        if due and not time.time() < due < time.time() + 366 * 86400:
            raise Problem("请选择未来一年内的时间")
        check = data["rehearsal"] is True
        if not check and data["rehearsal"] is not False:
            raise Problem("未指定投稿方式")
        digest = fingerprint(video)
        if digest != data["digest"]:
            raise Problem("视频内容有变化，请重新导入")
        paths = covers(form, self.images)
        if any(Path(p).stem != data["covers"].get(k) for k, p in paths.items()):
            raise Problem("封面与预览不符，请刷新预览")
        form = form.copy()
        form.pop("ratioSnapshot", None)
        if "ratio" in paths:
            form["ratioSnapshot"] = paths.pop("ratio")
        created = time.time()
        with self.lock:
            accounts = {
                r["platform"]: r["state"] for r in self.rows("SELECT * FROM accounts")
            }
            for k in paths:
                if accounts.get(k) not in ("已连接", "待检测"):
                    raise Problem("请先登录或检测" + platforms.NAMES[k] + "账号")
                if not check:
                    self.duplicate(k, digest)
            self.db.execute("BEGIN IMMEDIATE")
            try:
                for k, path in paths.items():
                    self.db.execute(
                        "INSERT INTO tasks VALUES(NULL,?,?,?,?,?,?,?,?,?)",
                        (
                            k,
                            digest,
                            json.dumps(form, ensure_ascii=False),
                            path,
                            due or created,
                            int(check),
                            "waiting",
                            "等待本机定时" if due else "排队中",
                            created,
                        ),
                    )
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise

    def change(self, ident, status, note):
        with self.lock:
            self.db.execute(
                "UPDATE tasks SET status=?,note=? WHERE id=?", (status, note, ident)
            )
            if status=="submitted":
                self.comments.watch(ident)

    def execute(self, row):
        key, ident = row["platform"], row["id"]
        committed = False
        step = "校验本地素材"

        def stage(msg):
            nonlocal step
            step = msg
            self.change(ident, "running", msg)

        def commit():
            nonlocal committed
            if row["rehearsal"] or committed or self.shutdown.is_set():
                raise Problem("已禁止提交")
            self.change(ident, "sending", "已进入提交阶段，等待平台回执")
            committed = True

        try:
            form = json.loads(row["form"])
            stage(step)
            if (
                fingerprint(validate(form)) != row["digest"]
                or fingerprint(row["cover"]) != Path(row["cover"]).stem
            ):
                raise Problem("任务文件已发生变化，请重新建立任务")
            extra = form.get("ratioSnapshot")
            if (
                extra
                and key in ("dy", "bili")
                and fingerprint(extra) != Path(extra).stem
            ):
                raise Problem("横版封面已发生变化，请重新建立任务")
            stage("检查账号与投稿入口")
            tag_note = platforms.run(
                self.profiles,
                key,
                form,
                row["cover"],
                stage,
                commit,
                bool(row["rehearsal"]),
            )
            self.state(key, "已连接")
            detail = f"。{tag_note}" if tag_note else ""
            if row["rehearsal"]:
                self.change(ident, "checked", "表单和封面检查完成，未点击发布" + detail)
            elif committed:
                self.change(ident, "submitted", "收到投稿回执，审核结果以平台为准" + detail)
            else:
                raise Problem("未进入提交阶段")
        except Exception as exc:
            if isinstance(exc, platforms.LoginRequired):
                self.state(key, "请重新登录")
            msg = (
                str(exc)
                if isinstance(exc, Problem)
                else f"{step}未完成，请检查网络、登录及页面变化（{type(exc).__name__}）"
            )
            if committed:
                self.change(
                    ident, "unknown", "已尝试提交，禁止自动重试。请核实平台记录"
                )
            else:
                self.change(ident, "failed", msg)
        finally:
            with self.lock:
                self.active.discard(key)

    def tick(self):
        with self.lock:
            for row in self.rows(
                "SELECT * FROM tasks WHERE status='waiting' AND due<=? ORDER BY due,id",
                (time.time(),),
            ):
                key = row["platform"]
                # 限制浏览器并发，避免八个平台同时占满内存和上行带宽。
                if len(self.active) >= 3:
                    break
                if key in self.active:
                    continue
                if row["due"] > row["created"] and time.time() - row["due"] > 600:
                    self.change(
                        row["id"], "failed", "已错过本机定时 10 分钟以上，请手动重试"
                    )
                    continue
                self.active.add(key)
                self.change(row["id"], "running", "启动中")
                threading.Thread(target=self.execute, args=(row,), daemon=True).start()
            self.comments.tick()

    def schedule(self):
        while not self.shutdown.wait(0.6):
            self.tick()

    def action(self, data):
        op = data["op"]
        if op=="comment_local_models":
            return self.comments.action(data)
        if op == "video":
            path = local(data["video"], VIDEO)
            im, info = frame(path, 0)
            return dict(**info, url=preview(im), digest=fingerprint(path))
        if op == "preview":
            return covers(data["form"])
        if op == "enqueue":
            return self.enqueue(data)
        with self.lock:
            if op.startswith("comment_"):
                return self.comments.action(data)
            if op == "status":
                acc = {
                    r["platform"]: r["state"]
                    for r in self.rows("SELECT * FROM accounts")
                }
                tasks = self.rows("""SELECT id,platform,created,due,status,note,rehearsal,
                                    json_extract(form,'$.title') AS title FROM tasks ORDER BY id DESC""")
                for t in tasks:
                    t["label"] = LABEL[t["status"]]
                return dict(accounts=acc, tasks=tasks, active=list(self.active))
            if op in ("login", "check", "remove"):
                key = data["key"]
                if key not in KEYS or key in self.active:
                    raise Problem("平台正忙，请稍后再试")
                if op != "check" and self.rows(
                    "SELECT id FROM tasks WHERE platform=? AND status='waiting'", (key,)
                ):
                    raise Problem("请先取消该平台排队中的任务，再切换账号")
                if op != "check":
                    self.comments.pause_platform(key, "账号变更，请重新确认后开启")
                if op == "remove":
                    path = self.profiles / key
                    if path.exists():
                        if (
                            path.resolve().parent != self.profiles.resolve()
                            or path.is_junction()
                            or path.is_symlink()
                        ):
                            raise Problem("浏览器目录异常")
                        shutil.rmtree(path)
                    self.state(key, "未登录")
                    return
                self.active.add(key)
                self.state(key, "登录中" if op == "login" else "检测中")
                threading.Thread(
                    target=self.account, args=(key, op), daemon=True
                ).start()
                return
            rows = self.rows("SELECT * FROM tasks WHERE id=?", (data.get("id"),))
            if not rows:
                raise Problem("任务不存在")
            r = rows[0]
            if op == "cancel" and r["status"] == "waiting":
                self.change(r["id"], "cancelled", "已取消排队")
            elif (
                op == "resolve"
                and r["status"] == "unknown"
                and isinstance(data["sent"], bool)
            ):
                self.change(
                    r["id"],
                    "submitted" if data["sent"] else "failed",
                    "人工核实已提交" if data["sent"] else "人工核实未提交，可以重试",
                )
            elif op == "retry" and r["status"] == "failed":
                if not r["rehearsal"]:
                    self.duplicate(r["platform"], r["digest"], r["id"])
                self.db.execute(
                    "UPDATE tasks SET status='waiting',due=:now,created=:now,note='等待重试' WHERE id=:id",
                    {"now": time.time(), "id": r["id"]},
                )
            else:
                raise Problem("任务状态已变化，请刷新")


if __name__ == "__main__":
    if sys.argv[1:]==["--mcp"]:
        from publisher_mcp import serve
        serve()
        sys.exit(0)
    service = Service(Path(sys.argv[1]))
    threading.Thread(target=service.schedule, daemon=True).start()
    for line in sys.stdin.buffer:
        try:
            result = {"data": service.action(json.loads(line))}
        except Problem as exc:
            result = {"error": str(exc)}
        except Exception as exc:
            result = {
                "error": "操作失败，请检查文件、配置和磁盘权限（"
                + type(exc).__name__
                + "）"
            }
        print(json.dumps(result, ensure_ascii=True), flush=True)
    service.shutdown.set()
    os._exit(0)
