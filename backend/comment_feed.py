"""桌面和 MCP 共用同一份查询逻辑，解密仅在读取指定内容时发生。"""

import json
from collections import Counter

import comment_ai
from media import Problem

KEYS = ("dy", "xhs", "bili")
SOURCE = """ FROM comment_inbox i
 LEFT JOIN comment_receipts r USING(platform,video,cid)
 LEFT JOIN comment_people p USING(platform,video,cid)
 LEFT JOIN video_titles t USING(platform,video) """
STATE = "COALESCE(r.status,i.kind)"


def feed(
    rows,
    protect,
    platform="",
    video="",
    status="",
    query="",
    page=0,
    cid="",
    parent="",
    page_size=30,
):
    page = max(0, int(page))
    filters = []
    args = []
    for field, v in [
        ("i.platform", platform),
        ("i.video", video),
        ("i.cid", cid),
        ("p.parent", parent),
        (STATE, status),
    ]:
        if v:
            if v == "unreplied" and field == STATE:
                filters.append(
                    STATE + " IN ('pending','history','review','manual','blocked')"
                )
            elif v == "waiting_review" and field == STATE:
                filters.append(STATE + " IN ('review','manual','blocked')")
            else:
                filters.append(field + "=?")
                args.append(v)
    where = " WHERE " + " AND ".join(filters) if filters else ""
    totals = rows(
        "SELECT "
        + STATE
        + " AS status,count(*) AS n"
        + SOURCE
        + where
        + " GROUP BY "
        + STATE,
        args,
    )
    result = []
    query = query.strip().casefold()
    offset = 0 if query else page * page_size
    skipped = page * page_size if query else 0
    while len(result) <= page_size:
        batch = rows(
            "SELECT i.platform,i.video,i.cid,i.body,i.reply,i.created,t.title,p.author,p.parent,"
            + STATE
            + " AS status"
            + SOURCE
            + where
            + " ORDER BY i.created DESC,i.platform,i.video,i.cid DESC LIMIT ? OFFSET ?",
            (*args, 100 if query else page_size + 1, offset),
        )
        if not batch:
            break
        offset += len(batch)
        for item in batch:
            for key in ("author", "body", "reply"):
                item[key] = protect(item[key], True).decode() if item[key] else ""
            if query and not any(
                query in (item[k] or "").casefold()
                for k in ("title", "body", "author", "reply")
            ):
                continue
            if skipped:
                skipped -= 1
                continue
            result.append(item)
            if len(result) > page_size:
                break
        if not query:
            break
    return {
        "rows": result[:page_size],
        "more": len(result) > page_size,
        "counts": {t["status"]: t["n"] for t in totals},
    }


def local_reply(rows, protect, platform, video, cid, model):
    data = rows(
        """SELECT i.body,m.rules FROM comment_inbox i JOIN monitors m USING(platform,video)
      WHERE i.platform=? AND i.video=? AND i.cid=?""",
        (platform, video, cid),
    )
    if not data:
        raise Problem("没有找到对应评论和视频背景")
    rules = json.loads(data[0]["rules"])
    if not isinstance(rules, dict) or not rules.get("context", "").strip():
        raise Problem("请先编辑并保存此视频背景")
    return comment_ai.generate(
        rules,
        protect(data[0]["body"], True).decode(),
        {"protocol": "ollama", "model": model},
        "",
    )


def statistics(rows, platform=""):
    grouped = rows(
        "SELECT i.platform,i.video,t.title,"
        + STATE
        + " AS status,count(*) AS n"
        + SOURCE
        + " WHERE (?='' OR i.platform=?) GROUP BY i.platform,i.video,"
        + STATE,
        (platform, platform),
    )
    summary = Counter()
    videos = {}
    for g in grouped:
        summary[g["status"]] += g["n"]
        v = videos.setdefault(
            (g["platform"], g["video"]),
            {
                "platform": g["platform"],
                "video": g["video"],
                "title": g["title"],
                "counts": {},
            },
        )
        v["counts"][g["status"]] = g["n"]
    return {
        "total": sum(summary.values()),
        "counts": dict(summary),
        "videos": list(videos.values()),
    }
