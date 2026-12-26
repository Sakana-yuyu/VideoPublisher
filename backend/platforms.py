"""仅操作创作者网页。校验失败时不猜测、不重复点击发布。"""

import io
import re
import time
from contextlib import contextmanager
from urllib.parse import urlsplit

from PIL import Image
from playwright.sync_api import sync_playwright, Error, TimeoutError
from media import Problem

URL = {
    "dy": "https://creator.douyin.com/creator-micro/content/upload",
    "xhs": "https://creator.xiaohongshu.com/publish/publish?from=homepage&target=video",
    "bili": "https://member.bilibili.com/platform/upload/video/frame",
    "wx": "https://channels.weixin.qq.com/platform/post/create",
    "ks": "https://cp.kuaishou.com/article/publish/video",
    "bjh": "https://baijiahao.baidu.com/builder/rc/edit?type=videoV2",
    "tk": "https://www.tiktok.com/tiktokstudio/upload?lang=en",
    "yt": "https://studio.youtube.com/",
}
NAMES = {
    "dy": "抖音",
    "xhs": "小红书",
    "bili": "哔哩哔哩",
    "wx": "微信视频号",
    "ks": "快手",
    "bjh": "百家号",
    "tk": "TikTok",
    "yt": "YouTube",
}
CHOOSER = {
    "ks": 'button[class*="upload-btn"],button:has-text("上传视频")',
    "tk": 'button:has-text("Select video"),button[aria-label="Select file"],button:has-text("选择视频")',
    "yt": "ytcp-button#select-files-button, #select-files-button",
}
SUCCESS_PATHS = {
    "dy": "/creator-micro/content/manage",
    "xhs": "/publish/success",
    "bili": "/platform/upload/video/success",
    "wx": "/platform/post/list",
    "ks": "/article/manage/video",
    "bjh": "/builder/rc/clue",
    "tk": "/tiktokstudio/content",
}
VIDEO_INPUT = 'input[type=file]:is([accept*="video"],[accept*="mp4"],[accept*="mov"],.upload-input), .upload-wrp input[type=file], .bcc-upload input[type=file]:not([accept*="image"])'
TITLE = 'input[placeholder*="标题"], textarea[placeholder*="标题"], .title-container input, .video-title input, .title-input input, input.title-input'
EDITOR = '.ql-editor, .notranslate[contenteditable=true], .tiptap, .ProseMirror, textarea[placeholder*="正文"], textarea[placeholder*="描述"], textarea[placeholder*="简介"], .desc-container [contenteditable=true], [contenteditable=true][data-placeholder*="介绍"]'
MODAL = ":is([role=dialog],.d-modal,.semi-modal-content,.dy-creator-content-modal,.cover-modal,.bcc-dialog,.cover-editor,.cover-cropper,.cover-v2-editor,#tooltip-container)"
PREVIEW = ':is(.cover-plugin-preview,.cover-v2-container,.cover-preview,.cover-box,[class*="cover-container"],[class*="coverContainer"],[class*="coverWrapper"],[class*="cover-wrapper"],[class*="coverImage"],[class*="cover-image"],[class*="coverPreview"])'
CHALLENGE = re.compile(
    "^(?:安全验证|请完成验证|拖动滑块|请依次点击|请完成拼图|请先登录|扫码登录|手机号登录|密码登录|短信登录|微信扫码登录|百度安全验证|Log in to TikTok|Sign in to continue|Security verification)"
)
BILI_LOCAL_DRAFTS = re.compile(r"本地浏览器存在\s*\d+\s*个未提交的视频")
SITE_EDITORS = {
    "wx": ".input-editor[contenteditable=true],.input-editor [contenteditable=true]",
    "ks": 'textarea[placeholder*="描述"],[class*="description"] [contenteditable=true],[class*="editor"] [contenteditable=true]',
    "bjh": 'textarea[placeholder*="简介"],textarea[placeholder*="描述"],[class*="abstract"] [contenteditable=true]',
    "tk": '.public-DraftEditor-content, [data-e2e="caption-editor"] [contenteditable=true], [data-e2e="caption"] textarea',
}
EXTRA_PREVIEW = {
    "wx": '.cover-set-inner,[class*="cover-set"]',
    "ks": '[class*="cover-wrap"],[class*="cover-item"],[class*="cover-box"]',
    "bjh": '.cheetah-spin-container,[class*="video-cover"]',
    "tk": '[data-e2e="cover"],[class*="cover-preview"],[class*="cover-card"],[class*="cover-container"]',
}
YT_TITLE = "#title-textarea #textbox,ytcp-social-suggestions-textbox#title-textarea [contenteditable=true]"
YT_DESC = "#description-textarea #textbox,ytcp-social-suggestions-textbox#description-textarea [contenteditable=true]"


class LoginRequired(Problem):
    pass


def trusted(scope, key):
    link = urlsplit(scope.url)
    return link.scheme == "https" and link.netloc == urlsplit(URL[key]).netloc


def visible(scope, css):
    return scope.locator(css).filter(visible=True).first


def words(scope, pattern):
    return (
        scope.get_by_text(re.compile(r"^\s*(?:" + pattern + r")\s*$"))
        .filter(visible=True)
        .first
    )


def ready(scope, css, message, timeout=12000):
    item = visible(scope, css)
    try:
        item.wait_for(timeout=timeout)
    except TimeoutError:
        raise Problem(message) from None
    return item


def find_upload(page, key):
    for area in page.frames:
        if not trusted(area, key):
            continue
        selector = VIDEO_INPUT
        if key == "bjh":
            selector += ',[class*="video-main-container"] input[type=file]:not([accept*="image"])'
        if key == "yt":
            selector = 'ytcp-uploads-file-picker input[type=file],input[type=file][accept*="video"]'
        element = area.locator(selector).first
        if not element.count() and key in CHOOSER:
            control = visible(area, CHOOSER[key])
            if control.count():
                return area, control
        if not element.count():
            if key == "yt":
                continue
            element = area.locator("input[type=file]:not([accept])")
            if element.count() != 1:
                continue
        return area, element
    return None


def challenge(page):
    return (
        page.get_by_text(CHALLENGE).filter(visible=True).first.is_visible()
        or visible(
            page, 'iframe[src*="captcha"], .geetest_panel, #captcha_container'
        ).is_visible()
    )


def dismiss_bili_local_drafts(page):
    """关闭 B 站旧本地编辑恢复提示，避免新选择的文件停在投稿入口。"""
    notice = page.get_by_text(BILI_LOCAL_DRAFTS).filter(visible=True)
    if not notice.count():
        return False
    if notice.count() != 1:
        raise Problem("哔哩哔哩未提交视频提示不唯一，已停止上传")
    skip = page.get_by_text("不用了", exact=True).filter(visible=True)
    if skip.count() != 1:
        raise Problem("无法关闭哔哩哔哩旧本地编辑提示，已停止上传")
    skip.click(timeout=5000)
    notice.wait_for(state="hidden", timeout=8000)
    return True


def upload_area(page, key, login=False):
    end = time.monotonic() + (240 if login else 35)
    refresh = time.monotonic() + 12
    opened = False
    while time.monotonic() < end:
        if page.is_closed():
            break
        if not challenge(page) and trusted(page, key) and "/login" not in page.url:
            if key == "bili":
                dismiss_bili_local_drafts(page)
            found = find_upload(page, key)
            if found:
                return found
            if key == "yt" and not opened:
                # Studio 仪表盘的上传按钮，或“创建”菜单内的上传项。
                upload = visible(
                    page,
                    '#upload-icon, #text-item-0[role=menuitem] [id="upload-icon"], #upload-button',
                )
                menu = visible(page, "#create-icon,ytcp-button#create-icon")
                if upload.count():
                    upload.click()
                    opened = True
                elif menu.count():
                    menu.click()
                    words(page, "上传视频|Upload videos|上傳影片").click()
                    opened = True
            if login and time.monotonic() >= refresh and "/login" not in page.url:
                page.goto(URL[key], wait_until="domcontentloaded", timeout=45000)
                refresh = time.monotonic() + 30
                opened = False
        elif not login and (
            challenge(page)
            or "/login" in page.url
            or urlsplit(page.url).hostname
            in {"accounts.google.com", "passport.baidu.com"}
        ):
            raise LoginRequired("请到账号管理重新登录并完成验证")
        page.wait_for_timeout(650)
    raise LoginRequired("未检测到投稿入口，请核对登录状态和创作权限")


@contextmanager
def browser(folder, key, show=False, *, navigate=True):
    with sync_playwright() as api:
        for channel in ("chrome", "msedge"):
            try:
                ctx = api.chromium.launch_persistent_context(
                    str(folder / key),
                    channel=channel,
                    headless=not show,
                    locale="zh-CN",
                    viewport={"width": 1440, "height": 940},
                    accept_downloads=False,
                    args=[
                        "--disable-notifications",
                        "--mute-audio",
                        "--disable-background-mode",
                    ],
                )
                break
            except Error:
                if channel == "msedge":
                    raise Problem(
                        "无法启动独立浏览器，请确认已安装 Chrome 或 Edge 且配置目录未占用"
                    ) from None
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.set_default_timeout(12000)
            if navigate:
                page.goto(URL[key], wait_until="domcontentloaded", timeout=60000)
            yield page
        finally:
            try:
                ctx.close()
            except Error:
                pass


def check(folder, key, show):
    with browser(folder, key, show) as page:
        upload_area(page, key, show)


def normalized(s):
    return re.sub(r"\s+", " ", s.replace("\u200b", "")).strip()


def verify_text(item, value):
    current = item.evaluate("el => el.value ?? el.innerText")
    if normalized(current) != normalized(value):
        raise Problem("平台改写或截断了文案，请缩短内容并重新检查")


def fill_text(area, key, form):
    title = visible(area, TITLE)
    editor = visible(area, SITE_EDITORS.get(key, EDITOR))
    if key == "wx":
        title = visible(
            area,
            'input[placeholder*="短标题"],.short-title input,[class*="short-title"] input',
        )
        if not title.count():
            title = (
                words(area, "短标题")
                .locator("xpath=../following-sibling::div[1]//input")
                .first
            )
    if not editor.count():
        editor = visible(area, EDITOR)
    if not editor.count():
        editor = ready(
            area,
            '[contenteditable=true]:not([data-placeholder*="标题"])',
            "未找到作品简介编辑器，已停止，避免丢失简介",
        )
    # 视频号短标题是独立检索字段，完整标题始终保留在正文。
    value = form["title"]
    if key == "wx":
        value = form.get("wxShort", "").strip() or value
        if not 6 <= len(value) <= 16:
            if title.count() and title.evaluate(
                "e=>e.required || e.getAttribute('aria-required')==='true'"
            ):
                raise Problem("请在投稿设置中填写 6 至 16 字的视频号短标题")
            title = None
    has_title = title is not None and title.count() > 0
    if has_title:
        title.fill(value)
        title.blur()
    elif key not in ("dy", "wx", "ks", "tk"):
        raise Problem("没有识别到标题框")
    content = form["desc"]
    if key == "wx" or not has_title:
        content = form["title"] + "\n" + content
    if key != "bili" and form["tags"]:
        content += "\n" + " ".join("#" + t for t in form["tags"])
    if key == "tk" and editor.evaluate("el=>el.isContentEditable"):
        editor.click()
        editor.press("Control+a")
        editor.press("Backspace")
        editor.press_sequentially(content.split("\n")[0], delay=5)
        for line in content.split("\n")[1:]:
            editor.press("Shift+Enter")
            if line:
                editor.press_sequentially(line, delay=5)
        editor.press("Escape")
    else:
        editor.fill(content)
    editor.blur()
    return [(editor, content)] + ([(title, value)] if has_title else [])


BILI_DECLARATIONS = (
    "内容无需标注",
    "含AI生成内容",
    "含虚构演绎内容",
    "内容含营销信息",
    "个人观点，仅供参考",
)


def bili_selected(items):
    return [text.strip().lstrip("#").strip() for text in items.all_inner_texts()]


def bili_set_tags(area, tags):
    """只操作已选标签区。推荐词和输入框里的候选项均不算成功。"""
    group = area.locator(".tag-input-wrp").filter(visible=True)
    if group.count() != 1:
        raise Problem("无法唯一确认 B 站标签区域，未投稿")
    items = group.locator(".tag-pre-wrp .label-item-v2-container")
    editor = ready(group, "input", "找不到 B 站标签输入框")
    # 每次重新读取，避免异步重排后按旧下标误删用户指定的标签。
    for _ in range(10):
        current = bili_selected(items)
        extra = next((name for name in current if name not in tags), None)
        if extra is None:
            break
        if not extra:
            raise Problem("B 站标签尚未加载完整，未投稿")
        target = items.filter(
            has_text=re.compile(r"^\s*#?\s*" + re.escape(extra) + r"\s*$")
        )
        if target.count() != 1 or target.locator(".close").count() != 1:
            raise Problem("无法确认 B 站自动标签的移除按钮，未投稿")
        target.locator(".close").click()
        try:
            target.wait_for(state="detached", timeout=2500)
        except TimeoutError:
            raise Problem("B 站自动标签未移除，未投稿") from None

    accepted = set(bili_selected(items))
    for tag in tags:
        for attempt in range(2):
            if tag in bili_selected(items):
                break
            editor.fill(tag)
            editor.press("Enter")
            # 慢回显先等待，未生效时仅补填该标签一次，不重传视频。
            end = time.monotonic() + (1.5 if not attempt else 2.5)
            while time.monotonic() < end:
                area.wait_for_timeout(120)
                if tag in bili_selected(items) and not editor.input_value().strip():
                    break
        if editor.input_value().strip():
            raise Problem(f"B 站标签「{tag}」仍在输入框内，未投稿")
        accepted.update(bili_selected(items))

    area.wait_for_timeout(450)
    accepted.update(bili_selected(items))

    def verify(strict):
        if group.count() != 1 or group.locator(".tag-pre-wrp").count() != 1:
            raise Problem("B 站标签区域已变化，未投稿")
        actual = bili_selected(items)
        if not actual:
            raise Problem("B 站未接受任何标签，请更换标签后重试")
        if (
            not group.locator(".tag-pre-wrp").is_visible()
            or editor.input_value().strip()
            or len(set(actual)) != len(actual)
            or set(actual) - set(tags)
            or accepted - set(actual)
        ):
            raise Problem("B 站存在多余、重复或丢失的标签，未投稿")
        missing = [name for name in tags if name not in actual]
        if strict and missing:
            raise Problem(
                "B 站未接受以下标签，严格模式已停止投稿：" + "、".join(missing)
            )
        note = "B 站已接受 " + "、".join(actual)
        if missing:
            note += "，已跳过 " + "、".join(missing)
        return note

    return verify


def bilibili_options(area, form):
    # 只有在用户明确选择后才操作版权字段。
    kind = form["copyright"]
    declaration = visible(area, 'input[placeholder*="创作声明"]')
    if declaration.count():
        value = "内容为转载" if kind == "转载" else form.get("declaration")
        if kind == "自制" and value not in BILI_DECLARATIONS:
            raise Problem("请在投稿设置中选择 B 站创作声明")
        if declaration.input_value() != value:
            declaration.click()
            words(area, re.escape(value)).click()
            area.wait_for_timeout(450)
        verify_text(declaration, value)
    else:
        words(area, re.escape(kind)).click()
    if kind == "转载":
        box = ready(
            area,
            'input[placeholder*="出处"], input[placeholder*="来源"], input[placeholder*="转载"]',
            "找不到转载来源输入框",
        )
        box.fill(form["origin"])
        verify_text(box, form["origin"])
    if form["category"]:
        select = ready(
            area,
            ".type-selector, .select-container .select-controller, .partition-selector, .type-container .bcc-select, .video-type .bcc-select, .type-container .select-controller",
            "未识别分区控件，可清空分区使用平台推荐",
        )
        select.click()
        for section in form["category"].split("/"):
            words(area, re.escape(section.strip())).click()
    if area.locator(".tag-input-wrp .tag-pre-wrp").count():
        return bili_set_tags(area, form["tags"])
    tag_input = ready(
        area,
        'input[placeholder*="标签"],input[placeholder*="回车"],.tag-input input,.tag-input-wrp input',
        "找不到标签输入框",
    )
    for tag in form["tags"]:
        if (
            not words(area, re.escape(tag)).is_visible()
            or not area.locator(
                ".tag-pre-wrp, .tag-item, .video-tag, .bcc-tag, .tag-pre"
            )
            .filter(has_text=tag)
            .count()
        ):
            tag_input.fill(tag)
            tag_input.press("Enter")
            area.wait_for_timeout(250)
        if tag_input.input_value() or not words(area, re.escape(tag)).is_visible():
            raise Problem("标签未被接受，请检查 B 站标签长度和数量")


def visual(scope, css=None):
    targets = scope.locator(css) if css else scope
    return targets.evaluate_all("""els => els.flatMap(el =>
        [el, ...el.querySelectorAll('img,canvas,[style*="background"]')].map(i => {
            if (!i.getClientRects().length) return '';
            if (i.tagName === 'IMG') return i.complete && i.naturalWidth ? i.currentSrc : '';
            if (i.tagName === 'CANVAS') {
                try {return i.toDataURL().slice(-256)} catch {return ''}
            }
            const bg = getComputedStyle(i).backgroundImage;
            return bg.startsWith('url(') ? bg : ''
        })).filter(Boolean)""")


def wait_cover(area, preview, old, seconds):
    stop = time.monotonic() + seconds
    while time.monotonic() < stop:
        area.wait_for_timeout(450)
        if set(visual(area, preview)) - old:
            return
    raise Problem("未确认自定义封面回显，已阻止提交")


def upload_canvas(area, selector, file_input, path):
    # 等编辑器完成初始化，并验证新图片已画入当前比例的画布。
    canvas = ready(area, selector, "未找到封面画布")
    area.wait_for_timeout(1200)
    before = canvas.screenshot()
    file_input.set_input_files(path)
    area.wait_for_timeout(2000)
    for _ in range(16):
        if canvas.screenshot() != before:
            return
        area.wait_for_timeout(400)
    raise Problem("图片未载入封面画布，已停止")


def modern_cover(area, key, path, ratio, seconds):
    if key == "dy" and visible(area, '[class*="coverControl-"]').count():
        controls = area.locator('[class*="coverControl-"]')
        portrait = controls.filter(has_text="竖封面")
        horizontal = controls.filter(has_text="横封面")
        old = set(visual(portrait))
        old_horizontal = set(visual(horizontal))
        portrait.locator('[class^="cover-"]').first.click()
        file_input = area.locator(
            '[class*="selectArea-"]:visible input.semi-upload-hidden-input'
        )
        upload_canvas(area, "canvas.lower-canvas", file_input, path)
        if ratio:
            area.get_by_role("button", name="设置横封面", exact=True).click()
            area.wait_for_timeout(700)
            upload_canvas(area, "canvas.lower-canvas", file_input, ratio)
        done = area.get_by_role("button", name="完成", exact=True)
        done.click()
        done.wait_for(state="hidden")
        stop = time.monotonic() + seconds
        while time.monotonic() < stop:
            area.wait_for_timeout(450)
            if set(visual(portrait)) - old and (
                not ratio or set(visual(horizontal)) - old_horizontal
            ):
                return True
        raise Problem("未确认抖音封面回显")
    if key == "bili" and visible(area, ".cover-main .cover-slot").count():
        preview = ".cover-main"
        old = set(visual(area, preview))
        visible(area, ".cover-main .cover-slot").click()
        modal = ready(area, ".cover-editor", "未找到 B 站封面制作窗口")
        file_input = modal.locator('.cover-upload input[accept*="image"]')
        if modal.locator("input[type=checkbox]:checked").count() and ratio:
            raise Problem("双比例同步改动已启用，请关闭后再使用独立封面")
        upload_canvas(area, ".editor_4_3", file_input, ratio or path)
        if not modal.locator("input[type=checkbox]:checked").count():
            modal.locator(".editor_16_9").click()
            area.wait_for_timeout(700)
            upload_canvas(area, ".editor_16_9", file_input, path)
    elif key == "xhs" and visible(area, ".cover-plugin-preview .default").count():
        preview = ".cover-plugin-preview .default"
        old = set(visual(area, preview))
        visible(area, preview).hover()
        ready(area, ".cover-edit-entry", "找不到小红书编辑封面入口").click()
        modal = ready(area, ".cover-modal", "未找到小红书封面编辑器")
        modal.locator('input.upload-input[accept*="image"]').set_input_files(path)
        modal.locator(".uploaded-thumbnail").wait_for()
        area.wait_for_timeout(1600)
    else:
        return False
    words(modal, "完成").click()
    modal.wait_for(state="hidden")
    wait_cover(area, preview, old, seconds)
    return True


def set_cover(area, key, path, seconds=35, ratio=None):
    if modern_cover(area, key, path, ratio, seconds):
        return
    entry = {
        "dy": 'div:has-text("选择封面"):not(:has(div,span)), [class*="cover"] button:has-text("封面")',
        "xhs": ".cover-plugin-preview .operator, .cover-plugin-preview .cover",
        "bili": ".cover-v2-container .cover-hover, .cover-v2-container .cover-btn, .cover-upload, .cover-box .edit, .cover-v2-container",
        "wx": '.cover-set-inner, [class*="cover-set"]',
        "ks": '[class*="cover-edit"], [class*="cover-upload"], [class*="cover-wrap"]',
        "bjh": '.cover-overlay, [class*="video-cover"] [class*="edit"], [class*="cover-upload"]',
        "tk": '[data-e2e="edit-cover"],button[aria-label="Edit cover"],[class*="cover-edit"]',
    }[key]
    preview = PREVIEW + ("," + EXTRA_PREVIEW[key] if key in EXTRA_PREVIEW else "")
    holder = visible(area, preview)
    if holder.count():
        holder.hover()
    old = set(visual(area, preview))
    button = words(
        area,
        "选择封面|设置封面|修改封面|更换封面|上传封面|编辑封面|封面编辑|Edit cover|Edit Cover|Select cover",
    )
    if not button.count():
        button = ready(area, entry, "找不到自定义封面入口")
    button.click()
    dialogs = (
        ":is("
        + MODAL
        + ', .weui-desktop-dialog, .ant-modal-content, .cheetah-modal-content, .cheetah-dialog, [class*="cover-modal"],[class*="CoverModal"],[class*="cover-dialog"])'
    )
    modal = ready(
        area,
        dialogs
        + ':has(input[type=file],canvas,[class*="cover"],[class*="upload"],[role=tab])',
        "未找到封面编辑器，当前账号可能不支持自定义封面",
    )
    for tab in (
        "设置竖封面|竖封面",
        "本地上传|上传图片|上传封面|本地封面|自定义封面|上传本地图片|Upload cover|Upload Cover|Upload image|Upload",
    ):
        option = words(modal, tab)
        if option.count():
            option.click()
            area.wait_for_timeout(300)
    inp = modal.locator('input[type=file]:not([accept*="video"]):not([accept*="mp4"])')
    if not inp.count():
        inp = area.locator(
            'input[type=file][accept*="image"],.semi-upload input[type=file]'
        )
    if inp.count() != 1:
        raise Problem("未能唯一识别封面文件框")
    before = set(visual(modal))
    inp.set_input_files(path)
    stop = time.monotonic() + seconds
    clicked = 0
    while time.monotonic() < stop:
        area.wait_for_timeout(450)
        if words(area, "封面上传失败|上传失败|图片格式不支持").is_visible():
            raise Problem("平台拒绝了封面图片")
        if not modal.is_visible():
            if set(visual(area, preview)) - old:
                return
            continue
        if not set(visual(modal)) - before:
            continue
        done = words(
            modal,
            "完成|确定|确认|保存|下一步|确认裁剪|应用|使用|Save|Confirm|Done|Apply",
        )
        if key == "wx" and not done.count():
            done = visible(modal, ".weui-desktop-dialog__ft .weui-desktop-btn_primary")
        if done.is_visible() and done.is_enabled() and clicked < 3:
            text = done.inner_text().strip()
            done.click()
            clicked = clicked + 1 if text in ("下一步", "确认裁剪") else 3
            area.wait_for_timeout(600)
    raise Problem("未确认自定义封面回显，已阻止提交")


def submit_button(area, key):
    if key == "bili":
        return words(area, "立即投稿|提交稿件|立即提交")
    if key == "xhs" and visible(area, "xhs-publish-btn").count():
        real = area.get_by_role("button", name="发布", exact=True)
        if real.count() == 1 and real.is_visible():
            return real
        return visible(area, "xhs-publish-btn")
    if key == "wx":
        return (
            area.locator("button")
            .filter(has_text=re.compile(r"^\s*发表\s*$"), visible=True)
            .first
        )
    if key == "tk":
        return (
            area.locator("button,[role=button],div.btn-post")
            .filter(has_text=re.compile(r"^\s*(Post|发布)\s*$"), visible=True)
            .first
        )
    return (
        area.locator("button, [role=button], .publishBtn, .publish-btn, .submit-btn")
        .filter(has_text=re.compile(r"^\s*(立即)?发布\s*$"), visible=True)
        .first
    )


def receipt(page, key):
    return any(
        trusted(f, key)
        and words(
            f,
            "投稿成功[！!]?|发布成功[！!]?|笔记发布成功[！!]?|稿件(?:提交|投递)成功[！!]?|作品发布成功|发表成功|视频发布成功|Your video has been posted[.!]?|Video posted[.!]?",
        ).is_visible()
        for f in page.frames
    )


def send_video(page, area, control, key, video):
    if not trusted(page, key) or not trusted(area, key):
        raise Problem("投稿入口已改变，未上传视频")
    if control.evaluate("e=>e.matches('input[type=file]')"):
        control.set_input_files(video, timeout=120000)
    else:
        with page.expect_file_chooser(timeout=10000) as event:
            control.click()
        chooser = event.value
        if not trusted(chooser.element.owner_frame(), key) or not trusted(page, key):
            raise Problem("文件选择器来源不符")
        chooser.set_files(video, timeout=120000)


def upload_finished(area, key):
    editor = TITLE + "," + EDITOR
    if key in SITE_EDITORS:
        editor += "," + SITE_EDITORS[key] + ",[contenteditable=true]"
    if not visible(area, editor).count():
        return False
    if (
        area.get_by_text(re.compile(r"^正在上传|^上传中|^Uploading\b"))
        .filter(visible=True)
        .count()
    ):
        return False
    if words(
        area,
        "重新上传|上传成功|上传完成|视频上传成功|更换视频|重新选择|上传完成！|上传完成 100%|100%|Uploaded|Upload complete|Replace video|Replace",
    ).is_visible():
        return True
    if key == "xhs":
        return (
            area.locator(".video-plugin-title-action")
            .filter(has_text=re.compile(r"^\s*重新上传\s*$"), visible=True)
            .count()
            == 1
        )
    if key == "wx":
        btn = submit_button(area, key)
        return (
            btn.is_visible()
            and btn.is_enabled()
            and "disabled" not in (btn.get_attribute("class") or "")
        )
    if key in ("ks", "tk", "bjh"):
        btn = submit_button(area, key)
        return (
            btn.is_visible()
            and btn.is_enabled()
            and bool(visual(area, EXTRA_PREVIEW[key]))
        )
    return False


def select_youtube_option(area, name):
    option = ready(
        area,
        f'tp-yt-paper-radio-button[name="{name}"], [role=radio][name="{name}"],input[type=radio][value="{name}"]',
        "YouTube 未找到指定的受众或可见性",
    )
    option.click()
    for _ in range(12):
        if option.evaluate(
            "el=>el.checked===true || el.getAttribute('aria-checked')==='true' || el.hasAttribute('checked') && el.tagName!=='INPUT'"
        ):
            return
        area.wait_for_timeout(150)
    raise Problem("YouTube 选项未生效，已停止提交")


def youtube_steps(page, area, form, cover, stage, deadline):
    stage("填写 YouTube Studio 详情")
    title = ready(area, YT_TITLE, "未找到 YouTube 标题框", 60000)
    desc = ready(area, YT_DESC, "未找到 YouTube 简介框")
    text = form["desc"] + (
        "\n" + " ".join("#" + tag for tag in form["tags"]) if form["tags"] else ""
    )
    title.fill(form["title"])
    desc.fill(text)
    desc.blur()
    stage("上传并核对 YouTube 缩略图")
    scope = "ytcp-video-thumbnail-editor,ytcp-thumbnail-uploader,ytcp-thumbnails-compact-editor,#thumbnail-container"
    image = area.locator(":is(" + scope + ') input[type=file]:not([accept*="video"])')
    if not image.count():
        image = area.locator('input[type=file][accept*="image"]')
    if image.count() != 1:
        raise Problem("未找到唯一的自定义缩略图入口，请检查频道权限和视频类型")
    # 排除自动推荐帧，避免自动生成的预览替代了自定义图片。
    custom = 'ytcp-thumbnail-uploader,ytcp-video-thumbnail-editor [id*="custom"],#thumbnail-container:has(input[type=file]),ytcp-thumbnails-compact-editor [class*="custom"]'
    before = set(visual(area, custom))
    image.set_input_files(cover)
    for _ in range(60):
        page.wait_for_timeout(500)
        if words(area, "无法上传缩略图|Thumbnail upload failed").is_visible():
            raise Problem("YouTube 拒绝了缩略图")
        if set(visual(area, custom)) - before:
            break
    else:
        raise Problem("YouTube 未显示新缩略图，已停止提交")
    stage("设置 YouTube 受众")
    select_youtube_option(
        area,
        "VIDEO_MADE_FOR_KIDS_MFK"
        if form["audience"] == "kids"
        else "VIDEO_MADE_FOR_KIDS_NOT_MFK",
    )
    verify_text(title, form["title"])
    verify_text(desc, text)
    stage("等待视频上传完成")
    while time.monotonic() < deadline:
        if not trusted(page, "yt") or challenge(page):
            raise LoginRequired("请检查 YouTube 频道登录状态")
        if (
            area.get_by_text(
                re.compile(
                    r"^(上传完毕|上传完成|已完成上传|检查完毕|检查完成|Upload complete|Checks complete|已完成处理|100% uploaded)",
                    re.I,
                )
            )
            .filter(visible=True)
            .count()
        ):
            break
        if words(area, "上传失败|Upload failed|Processing abandoned").is_visible():
            raise Problem("YouTube 上传或处理失败")
        page.wait_for_timeout(700)
    else:
        raise Problem("YouTube 上传未完成，已停止")
    stage("核对 YouTube 可见性")
    for _ in range(5):
        if visible(area, "[name=PUBLIC],input[type=radio][value=PUBLIC]").count():
            break
        step = ready(area, "#next-button", "未识别 YouTube 下一步，请检查频道要求")
        if not re.fullmatch("下一步|Next|繼續", step.inner_text().strip(), re.I):
            raise Problem("YouTube 步骤变更，已停止")
        step.click()
        page.wait_for_timeout(700)
    select_youtube_option(area, form["visibility"])
    final = ready(area, "#done-button", "未找到 YouTube 提交按钮")
    expected = (
        "发布|發佈|Publish" if form["visibility"] == "PUBLIC" else "保存|儲存|Save"
    )
    if not re.fullmatch(expected, final.inner_text().strip(), re.I):
        raise Problem("YouTube 提交动作与所选可见性不一致")
    return final


def publish_page(page, key, form, cover, stage, commit, rehearsal=False, limit=3600):
    area, inp = upload_area(page, key)
    stage("上传视频")
    send_video(page, area, inp, key, form["video"])
    deadline = time.monotonic() + limit
    if key == "yt":
        button = youtube_steps(page, area, form, cover, stage, deadline)
        return finish(page, area, key, button, commit, rehearsal, limit)
    while time.monotonic() < deadline:
        page.wait_for_timeout(800)
        if challenge(page):
            raise LoginRequired("需要在账号管理完成平台安全验证")
        if area.is_detached():
            area = page.main_frame
        if not trusted(area, key) or not trusted(page, key):
            raise LoginRequired("投稿入口已离开创作者中心，请重新登录")
        if words(
            area,
            "上传失败|视频上传失败|转码失败|上传出错|格式不支持|Upload failed|Video upload failed|Unsupported file format",
        ).is_visible():
            raise Problem("视频上传失败，请检查网络和编码")
        if upload_finished(area, key):
            break
    else:
        raise Problem("未确认视频上传完成，已停止")
    if not trusted(area, key) or not trusted(page, key):
        raise Problem("投稿页地址发生变化")
    stage("填写标题和简介")
    fields = fill_text(area, key, form)
    check_tags = None
    if key == "bili" and not visible(area, 'input[placeholder*="创作声明"]').count():
        stage("设置版权、分区和标签")
        check_tags = bilibili_options(area, form)
    stage("上传并核对封面")
    set_cover(area, key, cover, ratio=form.get("ratioSnapshot"))
    if key == "bili" and visible(area, 'input[placeholder*="创作声明"]').count():
        stage("设置创作声明、分区并核对标签")
        check_tags = bilibili_options(area, form)
    stage("核对发布信息")
    button = submit_button(area, key)
    button.wait_for(timeout=15000)
    if form.get("showBrowser") is True:
        area.wait_for_timeout(3500)
    for field, value in fields:
        verify_text(field, value)
    if key == "bili" and visible(area, 'input[placeholder*="创作声明"]').count():
        verify_text(
            visible(area, 'input[placeholder*="创作声明"]'),
            "内容为转载" if form["copyright"] == "转载" else form["declaration"],
        )
    tag_note = ""

    def confirm():
        nonlocal tag_note
        if check_tags:
            tag_note = check_tags(form.get("biliStrictTags") is not False)

    finish(page, area, key, button, commit, rehearsal, limit, confirm)
    return tag_note


def xhs_position(button):
    # 封闭组件同时包含暂存和发布，默认居中点击会落在两个按钮之间。
    if not button.evaluate("e=>e.matches('xhs-publish-btn')"):
        return {}
    if not button.get_attribute("submit-text"):
        if button.inner_text().strip() == "发布":
            return {}
        raise Problem("无法识别小红书发布组件")
    if any(
        button.get_attribute(k) != v
        for k, v in {
            "submit-text": "发布",
            "is-publish": "true",
            "submit-disabled": "false",
            "submit-loading": "false",
        }.items()
    ):
        raise Problem("小红书暂时无法发布，请核实表单")
    image = Image.open(io.BytesIO(button.screenshot(scale="css"))).convert("RGB")
    w, h = image.size
    if not (180 <= w <= 1600 and 40 <= h <= 160):
        raise Problem("小红书按钮区域大小异常")
    # 只接受一个尺寸、位置与红色主按钮相符的区域，页面变化时停止。
    mask = Image.new("1", image.size)
    mask.putdata(
        [r > 215 and g < 80 and b < 130 for r, g, b in image.get_flattened_data()]
    )
    box = mask.getbbox()
    if box:
        left, top, right, bottom = box
        width, height = right - left, bottom - top
        center = (left + right) // 2
        if (
            84 <= width <= 180
            and 30 <= height <= 60
            and abs((top + bottom) / 2 - h / 2) <= 8
            and mask.histogram()[1] > width * height * 0.7
            and (button.get_attribute("is-save-draft") != "true" or left > w / 2)
        ):
            return {"position": {"x": center, "y": (top + bottom) // 2}}
    raise Problem("无法唯一定位小红书红色发布按钮，已停止")


def finish(page, area, key, button, commit, rehearsal, limit, confirm=None):
    if challenge(page) or not trusted(area, key) or not trusted(page, key):
        raise LoginRequired("平台要求重新验证，请在账号管理处理")
    if not button.is_enabled() or button.get_attribute("aria-disabled") == "true":
        raise Problem("平台禁止提交，请检查必填项和内容声明")
    options = xhs_position(button) if key == "xhs" else {}
    button.click(trial=True, timeout=8000, **options)
    if confirm:
        confirm()
    if rehearsal:
        return
    # 必须先持久化提交边界，掉电或回执丢失不会导致自动重投。
    prior_receipt = receipt(page, key)
    if options:
        # 悬停动画和非整数缩放会让红色边缘偏移几个像素。再次定位并使用最新中心。
        current = xhs_position(button)
        if not current or any(
            abs(current["position"][axis] - options["position"][axis]) > 5
            for axis in ("x", "y")
        ):
            raise Problem("发布按钮位置发生变化，已停止")
        options = current
    commit()
    button.click(timeout=10000, **options)
    confirmed = False
    end = time.monotonic() + min(65, limit)
    while time.monotonic() < end:
        page.wait_for_timeout(500)
        if not trusted(page, key):
            break
        path = urlsplit(page.url).path
        if key in SUCCESS_PATHS and path.rstrip("/") == SUCCESS_PATHS[key]:
            return
        if (
            key == "yt"
            and visible(
                area, "ytcp-video-share-dialog, ytcp-video-published-dialog"
            ).count()
        ):
            return
        if not prior_receipt and receipt(page, key):
            return
        if key == "ks" and not confirmed and trusted(area, key) and not challenge(page):
            confirm = visible(
                area, ".ant-modal-content, [role=dialog], .ant-popover"
            ).get_by_role("button", name="确认发布", exact=True)
            if confirm.count() == 1 and confirm.is_visible():
                confirmed = True
                confirm.click()
    raise Problem("未收到明确回执，请到创作者中心核实")


def run(folder, key, form, cover, stage, commit, rehearsal):
    with browser(folder, key, show=form.get("showBrowser") is True) as page:
        return publish_page(page, key, form, cover, stage, commit, rehearsal)
