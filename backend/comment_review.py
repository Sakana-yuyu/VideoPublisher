"""人工审核只生成本地草稿。只有用户明确确认的快照能进入发送队列。"""

import json
import threading
import time

import comment_pages
import platforms
from comment_ai import validate
from media import Problem


def mode(data):
    value = data.get("mode", "review")
    if value not in ("review", "auto"):
        raise Problem("请选择人工审核或自动发送")
    return value


class Review:
    def __init__(self, service):
        self.service = service
        self.app = service.app
        self.store = service.store
        self.rows = service.rows
        self.sql = service.sql
        self.generating = False
        if not any(
            c["name"] == "mode" for c in self.rows("PRAGMA table_info(monitors)")
        ):
            self.sql(
                "ALTER TABLE monitors ADD COLUMN mode TEXT NOT NULL DEFAULT 'review'"
            )
        # 重启和暂停均作废未执行的确认。已占位的发送由回执表处理，绝不重放。
        self.app.db.executescript("""
        CREATE INDEX IF NOT EXISTS review_status ON comment_inbox(kind,created);
        UPDATE comment_inbox SET kind='review' WHERE kind='queued';
        CREATE TRIGGER IF NOT EXISTS cancel_review AFTER UPDATE OF enabled ON monitors
        WHEN NEW.enabled=0 BEGIN
          UPDATE comment_inbox SET kind='review'
          WHERE platform=NEW.platform AND video=NEW.video AND kind='queued';
        END;
        """)

    def summary(self):
        return self.rows("""SELECT count(*) AS total FROM comment_inbox i
            WHERE kind IN ('review','manual','blocked') AND NOT EXISTS (
            SELECT 1 FROM comment_receipts r WHERE r.platform=i.platform
            AND r.video=i.video AND r.cid=i.cid)""")[0]["total"]

    def update(self, pk, kind):
        self.sql(
            "UPDATE comment_inbox SET kind=? WHERE platform=? AND video=? AND cid=?",
            (kind, *pk),
        )

    def action(self, data):
        op = data["op"]
        items = data.get("items", [])
        sending = op == "comment_review_send"
        restoring = op == "comment_review_restore"
        if sending and data.get("confirmed") is not True:
            raise Problem("请先确认所选回复和公开发送范围")
        if not 1 <= len(items) <= 30:
            raise Problem("每次请选择 1 至 30 条评论")
        with self.store.atomic():
            for item in items:
                pk = (item["platform"], item["video"], item["cid"])
                if restoring:
                    # 只有被跳过且没有发送回执的草稿可以恢复，已发送的绝不回到待审核。
                    rows = self.rows(
                        """SELECT i.reply FROM comment_inbox i
                        JOIN monitors m USING(platform,video)
                        LEFT JOIN comment_receipts r USING(platform,video,cid)
                        WHERE i.platform=? AND i.video=? AND i.cid=?
                        AND i.kind='dismissed' AND r.cid IS NULL""",
                        pk,
                    )
                    if not rows:
                        raise Problem("评论状态已变化，请刷新后重新选择")
                    self.update(pk, "review" if rows[0]["reply"] else "manual")
                    continue
                rows = self.rows(
                    """SELECT i.reply,m.enabled,m.mode,m.revision FROM comment_inbox i
                    LEFT JOIN monitors m USING(platform,video)
                    LEFT JOIN comment_receipts r USING(platform,video,cid)
                    WHERE i.platform=? AND i.video=? AND i.cid=?
                    AND i.kind IN ('review','manual','blocked') AND r.cid IS NULL""",
                    pk,
                )
                if not rows:
                    raise Problem("评论状态已变化，请刷新后重新选择")
                row = rows[0]
                old = self.store.protect(row["reply"], True).decode()
                if item.get("original") != old:
                    raise Problem("草稿已更新，请重新核对")
                if op == "comment_review_skip":
                    self.update(pk, "dismissed")
                    continue
                reply = item.get("reply", "").strip()
                if not 1 <= len(reply) <= 120 or any(ord(c) < 32 for c in reply):
                    raise Problem("回复须为 1 至 120 字的单行文本")
                if sending:
                    self.service.check_login(pk[0])
                    if (
                        not row["enabled"]
                        or row["mode"] != "review"
                        or row["revision"] != item.get("revision")
                    ):
                        raise Problem("请确认视频仍处于人工审核模式，刷新后重新勾选")
                self.sql(
                    """UPDATE comment_inbox SET kind=?,reply=?
                    WHERE platform=? AND video=? AND cid=?""",
                    (
                        "queued" if sending else "review",
                        self.store.protect(reply.encode()),
                        *pk,
                    ),
                )
        return len(items)

    def draft(self, row):
        pk = (row["platform"], row["video"], row["cid"])
        reply = None
        try:
            if self.service.live(row):
                body = self.store.protect(row["body"], True).decode()
                reply = self.store.generate(validate(json.loads(row["rules"])), body)
        except Exception:  # noqa: BLE001 保留人工填写入口，不记录模型响应或凭据
            reply = None
        finally:
            with self.app.lock:
                self.generating = False
                if self.service.live(row):
                    self.sql(
                        """UPDATE comment_inbox SET kind=?,reply=?
                       WHERE platform=? AND video=? AND cid=? AND kind='pending'""",
                        (
                            "review" if reply else "manual",
                            self.store.protect(reply.encode()) if reply else None,
                            *pk,
                        ),
                    )

    def tick(self):
        # 按归档顺序生成，翻页或一次同步多页都不会丢掉未处理的评论。
        if not self.generating:
            pending = self.rows(
                """SELECT m.*,i.cid,i.body FROM comment_inbox i
                JOIN monitors m USING(platform,video) LEFT JOIN comment_receipts r USING(platform,video,cid)
                WHERE m.enabled=1 AND m.mode='review' AND i.kind='pending' AND r.cid IS NULL
                AND i.created>m.since AND i.created<=? ORDER BY i.created LIMIT 1""",
                (time.time(),),
            )
            if pending:
                self.generating = True
                threading.Thread(
                    target=self.draft, args=(pending[0],), daemon=True
                ).start()
        for row in self.rows("""SELECT m.*,i.cid,i.body,i.reply FROM comment_inbox i
            JOIN monitors m USING(platform,video) LEFT JOIN comment_receipts r USING(platform,video,cid)
            WHERE m.enabled=1 AND m.mode='review' AND i.kind='queued' AND r.cid IS NULL
            ORDER BY i.created"""):
            if row["platform"] not in self.app.active:
                self.app.active.add(row["platform"])
                threading.Thread(target=self.send, args=(row,), daemon=True).start()
                return True
        return False

    def send(self, row):
        key = row["platform"]
        pk = (key, row["video"], row["cid"])
        try:
            if not self.service.live(row):
                return
            with platforms.browser(
                self.app.profiles, key, show=False, navigate=False
            ) as page:
                view = comment_pages.VideoPage(
                    page, key, self.service.url(row), row["video"]
                )
                items = view.read(pages=5)
                self.store.ingest(row, [*items, *view.threads], view.account)
                target = [i for i in items if i.cid == row["cid"]]
                if len(target) != 1 or not view.account:
                    return
                item = target[0]
                if (
                    item.has_reply
                    or item.parent
                    or not item.uid
                    or item.uid == view.account
                    or item.text != self.store.protect(row["body"], True).decode()
                ):
                    return
                reply = self.store.protect(row["reply"], True).decode()
                if not self.queued(row, pk):
                    return
                submit = view.prepare(item, reply)
                with self.app.lock:
                    if not self.queued(row, pk) or not self.store.reserve(pk, reply):
                        return
                self.service.submit(pk, submit)
        except platforms.LoginRequired:
            with self.app.lock:
                self.app.state(key, "请重新登录")
                self.service.pause_platform(key, "登录过期，请重新登录后再审核")
        except Exception:  # noqa: BLE001 失败仅返回可核对状态，避免泄露评论
            with self.app.lock:
                self.sql(
                    "UPDATE monitors SET note='审核发送未完成，请查看评论状态' WHERE id=? AND revision=?",
                    (row["id"], row["revision"]),
                )
        finally:
            with self.app.lock:
                receipts = self.rows(
                    "SELECT status FROM comment_receipts WHERE platform=? AND video=? AND cid=?",
                    pk,
                )
                if receipts and receipts[0]["status"] != "sent":
                    self.sql(
                        "UPDATE monitors SET enabled=0,revision=revision+1,note='发送结果待核实，已暂停且不会重发' WHERE id=? AND revision=?",
                        (row["id"], row["revision"]),
                    )
                # 只有未点击的失败才允许重新审核。已点击的永远以回执为准。
                if receipts:
                    self.sql(
                        "UPDATE comment_inbox SET kind='review' WHERE platform=? AND video=? AND cid=? AND kind='queued'",
                        pk,
                    )
                elif self.sql(
                    "UPDATE comment_inbox SET kind='blocked' WHERE platform=? AND video=? AND cid=? AND kind='queued'",
                    pk,
                ).rowcount:
                    self.sql(
                        "UPDATE monitors SET note='有回复未通过发送前核对，请查看评论状态' WHERE id=? AND revision=?",
                        (row["id"], row["revision"]),
                    )
                self.app.active.discard(key)

    def queued(self, row, pk):
        return self.service.live(row) and bool(
            self.rows(
                """SELECT 1 FROM comment_inbox
            WHERE platform=? AND video=? AND cid=? AND kind='queued' AND reply=?""",
                (*pk, row["reply"]),
            )
        )
