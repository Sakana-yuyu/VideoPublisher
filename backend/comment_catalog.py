"""从创作者中心正常加载的作品管理列表提取视频，不调用发布接口。"""

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

import platforms
from media import Problem

PAGES = {
    "dy": (
        "https://creator.douyin.com/creator-micro/content/manage",
        "/janus/douyin/creator/pc/work_list",
    ),
    "xhs": (
        "https://creator.xiaohongshu.com/new/note-manager",
        "/api/galaxy/v2/creator/note/user/posted",
    ),
    "bili": (
        "https://member.bilibili.com/platform/upload-manager/article",
        "/x/web/archives",
    ),
}


def publication_time(*values):
    """归一化平台秒、毫秒和北京时间，未知时间留空。"""
    for raw in values:
        if not raw:
            continue
        try:
            if isinstance(raw, str) and not raw.isdigit():
                date = datetime.fromisoformat(raw)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone(timedelta(hours=8)))
                stamp = int(date.timestamp())
            else:
                stamp = int(raw)
                if stamp >= 10**12:
                    stamp //= 1000
            if 946684800 <= stamp < 4102444800:
                return stamp
        except (ValueError, TypeError, OverflowError, OSError):
            continue
    return None


def extract(key, body):
    data = body.get("data") or {}
    if key == "dy":
        for entry in body["items"]:
            if not (entry.get("video_info") or {}).get("duration"):
                continue
            desc = entry.get("description") or ""
            yield (
                str(entry["id"]),
                desc[:80],
                desc,
                publication_time(entry.get("create_time")),
            )
    elif key == "xhs":
        for entry in data["notes"]:
            if not (entry.get("video_info") or {}).get("duration"):
                continue
            params = urlencode(
                {k: entry[k] for k in ("xsec_token", "xsec_source") if entry.get(k)}
            )
            title = entry.get("display_title") or ""
            yield (
                "https://www.xiaohongshu.com/explore/" + entry["id"] + "?" + params,
                title,
                title,
                publication_time(entry.get("visible_time"), entry.get("time")),
            )
    else:
        for entry in data["arc_audits"]:
            video = entry["Archive"]
            if not video.get("bvid"):
                continue
            title = video.get("title") or ""
            yield (
                video["bvid"],
                title,
                title + "\n" + (video.get("desc") or ""),
                publication_time(video.get("ptime"), video.get("online_time")),
            )


def read(folder, key, show, *, counts=None):
    url, path = PAGES[key]
    pending = []
    videos = {}

    def receive(response):
        link = urlsplit(response.url)
        if (
            link.scheme == "https"
            and link.path == path
            and link.hostname
            and (
                link.hostname.endswith(
                    "."
                    + {
                        "dy": "douyin.com",
                        "xhs": "xiaohongshu.com",
                        "bili": "bilibili.com",
                    }[key]
                )
            )
        ):
            pending.append(response)

    with platforms.browser(folder, key, navigate=False, show=show) as page:
        page.on("response", receive)
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        for turn in range(15):
            for _ in range(36 if not turn else 12):
                if pending:
                    break
                page.wait_for_timeout(300)
            if not pending:
                break
            count = len(videos)
            while pending:
                body = pending.pop(0).json()
                if counts is not None and key == "xhs":
                    for entry in body["data"]["notes"]:
                        counts[entry["id"]] = entry.get("comments_count")
                for link, title, context, stamp in extract(key, body):
                    videos[link] = (
                        link,
                        title.strip()[:160],
                        context.strip()[:3000],
                        stamp,
                    )
            if len(videos) == count or len(videos) >= 300 or turn == 14:
                break
            page.wait_for_timeout(450)
            next_page = (
                page.locator(
                    'button[title="下一页"],[aria-label="下一页"],.be-pager-next,.pagination-next,.ant-pagination-next button'
                )
                .or_(page.get_by_text(re.compile(r"^\s*下一页\s*$")))
                .filter(visible=True)
                .first
            )
            if next_page.count():
                if not next_page.is_enabled() or "disabled" in (
                    next_page.get_attribute("class") or ""
                ):
                    break
                next_page.click(timeout=4000)
            else:
                page.mouse.move(800, 560)
                page.mouse.wheel(0, 10000)
        if not videos:
            if "/login" in urlsplit(page.url).path or platforms.challenge(page):
                raise platforms.LoginRequired(
                    "登录已过期或需要验证，请在账号管理重新登录"
                )
            raise Problem("未读到可用视频，请检查账号和作品管理页，或手动导入链接")
    return list(videos.values())[:300]
