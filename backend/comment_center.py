"""按账号读取网页实际加载的数据。此模块没有点击回复或提交的路径。"""

import time
from collections import defaultdict
from urllib.parse import urlsplit

import comment_catalog
import comment_pages
import platforms
from media import Problem
from playwright.sync_api import Error

CREATOR = {
    "dy": "https://creator.douyin.com/creator-micro/interactive/comment",
    "bili": "https://member.bilibili.com/platform/comment/article",
}


def listen(page, key, path):
    pending = []

    def capture(response):
        link = urlsplit(response.url)
        if (
            link.scheme == "https"
            and link.hostname
            and link.hostname.endswith("." + comment_pages.HOSTS[key])
            and link.path.rstrip("/") == path
            and response.status == 200
        ):
            pending.append(response)

    page.on("response", capture)
    return pending


def receive(page, pending, tries=32):
    for _ in range(tries):
        if pending:
            try:
                return pending.pop(0).json()
            except (Error, ValueError):
                continue
        page.wait_for_timeout(350)
    if platforms.challenge(page) or "login" in page.url:
        raise platforms.LoginRequired("请在账号管理重新登录并完成验证")
    raise Problem("未收到完整的创作者页面数据，请稍后重试")


def bili_rows(data, owner):
    result = defaultdict(list)
    for entry in data:
        video = entry.get("bvid")
        if not video or str(entry.get("type")) != "1":
            continue
        item = comment_pages.parse_comment("bili", entry, owner)
        parent = str(entry.get("root") or entry.get("parent") or "")
        if parent and parent != "0":
            item = comment_pages.Comment(
                item.cid, item.created, item.text, item.uid, item.name, True, parent
            )
        result[video].append(item)
    return result


def bilibili(page, store, rows, progress, stop=None):
    pending = listen(page, "bili", "/x/v2/reply/up/fulllist")
    nav = listen(page, "bili", "/x/web-interface/nav")
    page.goto(CREATOR["bili"], wait_until="domcontentloaded", timeout=45000)
    me = receive(page, nav).get("data") or {}
    if not me.get("isLogin") or not me.get("mid"):
        raise platforms.LoginRequired("请重新登录哔哩哔哩")
    owner = str(me["mid"])
    total = 0
    pages = 0
    note = ""
    while True:
        index = pages + 1
        if store.app.shutdown.is_set() or (stop and stop.is_set()):
            note = "，已停止，已读记录保留"
            break
        body = receive(page, pending)
        data = body.get("data") or {}
        info = data.get("page", {})
        if body.get("code") != 0 or info.get("num") != index or "list" not in data:
            raise Problem("B 站评论页返回异常，已保留此前记录")
        pages = index
        groups = bili_rows(data["list"] or [], owner)
        count = known = 0
        for video, items in groups.items():
            if video not in rows:
                continue
            count += len(items)
            known += sum(
                bool(
                    store.rows(
                        "SELECT 1 FROM comment_inbox WHERE platform='bili' AND video=? AND cid=?",
                        (video, i.cid),
                    )
                )
                for i in items
            )
            store.ingest(rows[video], items, owner)
        total += count
        progress(f"已读取第 {index} 页，匹配 {total} 条，平台列表共 {info['total']} 条")
        if index * info["size"] >= info["total"]:
            break
        if not stop and count and count == known:
            note = "，已读到上次记录"
            break
        if not stop and index == 5:
            note = "，本轮已达 5 页上限"
            break
        if stop and stop.wait(1.5):
            note = "，已停止，已读记录保留"
            break
        page.locator(".bcc-pagination-next").filter(visible=True).first.click(
            timeout=5000
        )
    return f"视频评论 {pages} 页，匹配 {total} 条{note}"


def douyin_counts(page):
    # 创作者中心的评论 ID 与作品页不同，只用作品的明文 ID 和计数筛选，统一用作品页原始评论 ID 去重。
    pending = listen(page, "dy", "/aweme/v1/creator/item/list")
    page.goto(CREATOR["dy"], wait_until="domcontentloaded", timeout=45000)
    body = receive(page, pending)
    if body.get("status_code") != 0:
        raise Problem("抖音作品统计暂不可用")
    return {
        str(i["item_id_plain"]): i.get("comment_count")
        for i in body.get("item_info_list", [])
        if i.get("item_id_plain")
    }


def details(page, service, key, rows, counts, progress):
    store = service.store
    now = time.time()
    loaded = skipped = failed = total = 0
    previous = {
        i["video"]: i
        for i in store.rows("SELECT * FROM sync_counts WHERE platform=?", (key,))
    }
    for n, (video, row) in enumerate(rows.items(), 1):
        if service.app.shutdown.is_set():
            raise Problem("同步中断")
        old = previous.get(video)
        value = counts.get(video)
        count = int(value) if str(value).isdigit() else None
        # 数量不变也定时复核，防止删评和新评相互抵消。
        if (
            count is not None
            and old
            and old["total"] == count
            and now - old["checked"] < 600
        ):
            skipped += 1
            continue
        if count == 0 and key == "dy":
            skipped += 1
            with service.app.lock:
                store.sql(
                    "INSERT OR REPLACE INTO sync_counts VALUES(?,?,?,?)",
                    (key, video, 0, now),
                )
            continue
        progress(f"正在核对作品 {n} / {len(rows)}，已读取 {total} 条")
        tab = page.context.new_page()
        try:
            view = comment_pages.VideoPage(tab, key, service.url(row), video)
            items = view.read(pages=5)
            items.extend(view.threads)
            store.ingest(row, items, view.account)
            with service.app.lock:
                store.sql(
                    "INSERT OR REPLACE INTO sync_counts VALUES(?,?,?,?)",
                    (key, video, count, now),
                )
            loaded += 1
            total += len(items)
        except platforms.LoginRequired:
            raise
        except (Problem, Error):
            failed += 1
        finally:
            tab.close()
    return f"核对 {loaded} 个作品，跳过 {skipped} 个，读取 {total} 条" + (
        f"，{failed} 个未能核对" if failed else ""
    )


def sync(service, key, show, progress, *, only=None, stop=None):
    store = service.store
    counts = {}
    # 每次从本人作品库补入新作品，已有背景和勾选状态保持不变。
    entries = comment_catalog.read(service.app.profiles, key, show, counts=counts)
    store.add(key, entries)
    owned = {store.target(key, entry[0])[0] for entry in entries}
    rows = {
        r["video"]: dict(r, since=r["since"] if r["enabled"] else time.time())
        for r in store.rows("SELECT * FROM monitors WHERE platform=?", (key,))
        if r["video"] in owned and (only is None or r["video"] in only)
    }
    if not rows:
        raise Problem("未匹配到自己的作品，请先同步作品")
    if only is not None and set(only) - set(rows):
        raise Problem("部分作品未在账号作品库中找到，将按作品页核对")
    with platforms.browser(
        service.app.profiles, key, show=show, navigate=False
    ) as page:
        if key == "bili":
            return bilibili(page, store, rows, progress, stop)
        if key == "dy":
            try:
                counts = douyin_counts(page)
            except platforms.LoginRequired:
                raise
            except (Problem, Error):
                counts = {}
        return details(page, service, key, rows, counts, progress)
