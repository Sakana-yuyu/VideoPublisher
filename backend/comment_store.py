"""视频库、云端服务和评论记录。复用任务数据库及发送占位。"""

import json
import re
import time
from contextlib import contextmanager

import comment_ai
from media import Problem


class Store:
    def __init__(self, app, protect, target):
        self.app = app
        self.protect = protect
        self.target = target
        self.sql = app.db.execute
        self.rows = app.rows
        app.db.executescript("""
        CREATE TABLE IF NOT EXISTS cloud_models(
          id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,protocol TEXT NOT NULL,
          base TEXT NOT NULL,model TEXT NOT NULL,secret BLOB NOT NULL,version INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS video_titles(
          platform TEXT,video TEXT,title TEXT,PRIMARY KEY(platform,video));
        CREATE TABLE IF NOT EXISTS video_times(
          platform TEXT,video TEXT,published_at INTEGER NOT NULL,PRIMARY KEY(platform,video));
        CREATE TABLE IF NOT EXISTS comment_inbox(
          platform TEXT,video TEXT,cid TEXT,created REAL,observed REAL,body BLOB NOT NULL,
          reply BLOB,kind TEXT NOT NULL,PRIMARY KEY(platform,video,cid));
        CREATE INDEX IF NOT EXISTS comment_feed ON comment_inbox(platform,video,created DESC);
        CREATE TABLE IF NOT EXISTS comment_people(
          platform TEXT,video TEXT,cid TEXT,author BLOB,parent TEXT,PRIMARY KEY(platform,video,cid));
        CREATE TABLE IF NOT EXISTS published_links(
          task INTEGER PRIMARY KEY,platform TEXT,video TEXT,UNIQUE(platform,video));
        CREATE TABLE IF NOT EXISTS sync_state(
          platform TEXT PRIMARY KEY,checked REAL,note TEXT,running INTEGER,requested REAL DEFAULT 0);
        UPDATE sync_state SET running=0,note='同步中断，请重新同步' WHERE running=1;
        CREATE TABLE IF NOT EXISTS sync_counts(
          platform TEXT,video TEXT,total INTEGER,checked REAL,PRIMARY KEY(platform,video));
        UPDATE monitors SET enabled=0,revision=revision+1,note='请选择云端服务后重新开启'
        WHERE enabled=1 AND coalesce(json_extract(rules,'$.provider'),0)=0;
        """)

    @contextmanager
    def atomic(self):
        with self.app.lock:
            self.sql("BEGIN IMMEDIATE")
            try:
                yield
                self.sql("COMMIT")
            except Exception:
                self.sql("ROLLBACK")
                raise

    def servers(self):
        return self.rows(
            "SELECT id,name,protocol,base,model,version FROM cloud_models ORDER BY id"
        )

    def server(self, ident, version=None):
        rows = self.rows("SELECT * FROM cloud_models WHERE id=?", (ident,))
        if not rows or (version is not None and version != rows[0]["version"]):
            raise Problem("请选择已保存的回复模型，服务变更后请刷新")
        return rows[0]

    def credentials(self, data, protocol, base, old):
        key = data.get("secret", "").strip()
        if protocol == "ollama":
            return b""
        if key:
            if not re.fullmatch(r"[!-~]{1,4096}", key):
                raise Problem("请检查 API 密钥格式")
            return self.protect(key.encode())
        if old and old["base"] == base and old["protocol"] == protocol:
            return old["secret"]
        raise Problem("新增服务或更换地址、协议时必须填写密钥")

    def discovery_config(self, data):
        _, protocol, base, _ = comment_ai.settings(
            {**data, "name": "查询模型", "model": "list"}
        )
        old = self.server(data["id"], data.get("version")) if data.get("id") else None
        secret = self.credentials(data, protocol, base, old)
        return protocol, base, self.protect(secret, True).decode() if secret else ""

    def provider(self, data):
        ident = data.get("id")
        old = self.server(ident, data.get("version")) if ident else None
        if ident and self.rows(
            "SELECT 1 FROM monitors WHERE enabled=1 AND json_extract(rules,'$.provider')=?",
            (ident,),
        ):
            raise Problem("请先暂停正在使用该服务的视频")
        if data["op"] == "comment_provider_delete":
            if not old:
                raise Problem("请选择回复模型")
            self.sql("DELETE FROM cloud_models WHERE id=?", (ident,))
            return
        name, protocol, base, model = comment_ai.settings(data)
        if self.rows(
            "SELECT 1 FROM cloud_models WHERE name=? AND id!=?", (name, ident or 0)
        ):
            raise Problem("服务名称已存在，请更换名称")
        secret = self.credentials(data, protocol, base, old)
        fields = (name, protocol, base, model, secret)
        if old:
            self.sql(
                "UPDATE cloud_models SET name=?,protocol=?,base=?,model=?,secret=?,version=version+1 WHERE id=?",
                (*fields, ident),
            )
            return ident
        return self.sql(
            "INSERT INTO cloud_models(name,protocol,base,model,secret) VALUES(?,?,?,?,?)",
            fields,
        ).lastrowid

    def generate(self, config, text, version=None):
        server = self.server(config["provider"], version)
        return comment_ai.generate(
            config, text, server, self.protect(server["secret"], True).decode()
        )

    def title(self, key, video, title, replace=True):
        if not isinstance(title, str) or len(title) > 160:
            raise Problem("视频名称最多 160 字")
        if title.strip():
            self.sql(
                "INSERT INTO video_titles VALUES(?,?,?) ON CONFLICT(platform,video) DO "
                + ("UPDATE SET title=excluded.title" if replace else "NOTHING"),
                (key, video, title.strip()),
            )

    def add(self, key, entries):
        if not 1 <= len(entries) <= 300:
            raise Problem("请一次导入 1 至 300 个视频")
        added = 0
        with self.atomic():
            for entry in entries:
                url, title, description = entry[:3]
                video, extra = self.target(key, url)
                if len(entry) == 4 and entry[3]:
                    self.sql(
                        "INSERT OR REPLACE INTO video_times VALUES(?,?,?)",
                        (key, video, entry[3]),
                    )
                config = {
                    "provider": 0,
                    "context": description[:3000],
                    "instruction": "语气友好，简短直接。",
                }
                created = self.sql(
                    "INSERT OR IGNORE INTO monitors(platform,video,extra,rules) VALUES(?,?,?,?)",
                    (key, video, extra, json.dumps(config, ensure_ascii=False)),
                ).rowcount
                if not created and extra:
                    self.sql(
                        "UPDATE monitors SET extra=? WHERE platform=? AND video=?",
                        (extra, key, video),
                    )
                self.title(key, video, title, False)
                added += created
            self.bind(key)
        return {"total": len(entries), "added": added}

    def bind(self, key):
        """只有平台和作品唯一对应时才填充投稿背景，已编辑的设置保持不变。"""
        from platforms import normalized

        videos = self.rows(
            """SELECT m.*,t.title FROM monitors m JOIN video_titles t USING(platform,video)
            WHERE platform=?""",
            (key,),
        )
        candidates = {}
        for task in self.rows(
            """SELECT id,form FROM tasks WHERE platform=? AND rehearsal=0 AND status='submitted'""",
            (key,),
        ):
            form = json.loads(task["form"])
            title = normalized(form.get("title", ""))
            if not title:
                continue
            matched = []
            for row in videos:
                name = normalized(row["title"])
                if name == title or (
                    key == "dy"
                    and name.startswith(title)
                    and normalized(form.get("desc", ""))[:16]
                    and name[len(title) :]
                    .lstrip()
                    .startswith(normalized(form["desc"])[:16])
                ):
                    matched.append(row)
            if len(matched) == 1:
                candidates.setdefault(matched[0]["video"], []).append(
                    (task["id"], matched[0], form)
                )
        for video, matches in candidates.items():
            if len(matches) != 1:
                continue
            task, row, form = matches[0]
            if not self.sql(
                "INSERT OR IGNORE INTO published_links VALUES(?,?,?)",
                (task, key, video),
            ).rowcount:
                continue
            rules = json.loads(row["rules"])
            if row["revision"] or row["enabled"] or not isinstance(rules, dict):
                continue
            rules["context"] = "\n".join(
                filter(
                    None,
                    [
                        form["title"],
                        form.get("desc", ""),
                        " ".join("#" + t for t in form.get("tags", [])),
                    ],
                )
            ).strip()[:3000]
            self.sql(
                "UPDATE monitors SET rules=?,revision=revision+1 WHERE id=?",
                (json.dumps(rules, ensure_ascii=False), row["id"]),
            )

    def ingest(self, row, items, account):
        # 先完整归档本轮读取的列表，再应用生成与发送上限。已入库的内容不会被重复写入。
        observed = time.time()
        key = (row["platform"], row["video"])
        records = []
        people = []
        for item in items:
            if not item.cid:
                continue
            pk = (*key, item.cid)
            if not self.rows(
                "SELECT 1 FROM comment_people WHERE platform=? AND video=? AND cid=?",
                pk,
            ):
                people.append((*pk, self.protect(item.name.encode()), item.parent))
            if self.rows(
                "SELECT 1 FROM comment_inbox WHERE platform=? AND video=? AND cid=?", pk
            ):
                continue
            kind = "pending"
            if item.parent:
                kind = "thread"
            elif item.uid == account:
                kind = "self"
            elif item.has_reply:
                kind = "handled"
            elif not row["since"] < item.created <= observed:
                kind = "history"
            records.append(
                (*pk, item.created, observed, self.protect(item.text.encode()), kind)
            )
        with self.atomic():
            self.app.db.executemany(
                "INSERT OR IGNORE INTO comment_people VALUES(?,?,?,?,?)", people
            )
            self.app.db.executemany(
                "INSERT OR IGNORE INTO comment_inbox(platform,video,cid,created,observed,body,kind) VALUES(?,?,?,?,?,?,?)",
                records,
            )
            self.sql(
                "UPDATE comment_inbox SET kind='history' WHERE platform=? AND video=? AND kind='pending' AND created<=?",
                (*key, row["since"]),
            )
            self.app.db.executemany(
                "UPDATE comment_inbox SET kind='handled' WHERE platform=? AND video=? AND cid=? AND kind IN ('pending','history','review','manual','queued','blocked')",
                [(*key, i.cid) for i in items if i.has_reply and i.uid != account],
            )
            self.app.db.executemany(
                "UPDATE comment_inbox SET kind='handled' WHERE platform=? AND video=? AND cid=? AND kind IN ('pending','history','review','manual','queued','blocked')",
                [(*key, i.parent) for i in items if i.parent and i.uid == account],
            )

    def reserve(self, pk, reply):
        with self.atomic():
            if not self.sql(
                "INSERT OR IGNORE INTO comment_receipts VALUES(?,?,?,?,'sending')",
                (*pk, time.time()),
            ).rowcount:
                return False
            self.sql(
                "UPDATE comment_inbox SET reply=? WHERE platform=? AND video=? AND cid=?",
                (self.protect(reply.encode()), *pk),
            )
            return True

    def history(self, data):
        page = max(0, int(data.get("page", 0)))
        key = (data["platform"], data["video"])
        rows = self.rows(
            """SELECT i.cid,i.created,i.body,i.reply,COALESCE(r.status,i.kind) AS status
          FROM comment_inbox i LEFT JOIN comment_receipts r USING(platform,video,cid)
          WHERE i.platform=? AND i.video=? ORDER BY i.created DESC,i.cid DESC LIMIT 31 OFFSET ?""",
            (*key, page * 30),
        )
        for row in rows:
            for k in ("body", "reply"):
                row[k] = self.protect(row[k], True).decode() if row[k] else ""
        return {"rows": rows[:30], "more": len(rows) > 30}
