"""离线模拟各站不同的控件和回执。任何外部请求均被拦截。"""

from pathlib import Path
import time
import pytest
from test_publisher import (
    chrome,
    clip,
    data,
    service,
    tasks,
    main,
    platforms as p,
    Problem,
)


def fixture_page(chrome, key, html):
    page = chrome.new_page(service_workers="block")
    page.set_default_timeout(3200)
    page.route(
        "**/*",
        lambda route: route.fulfill(
            content_type="text/html; charset=utf-8",
            body='<!DOCTYPE html><meta charset="utf-8">' + html,
        ),
    )
    page.goto(p.URL[key])
    page.on("pageerror", lambda err: pytest.fail(str(err)))
    return page


def create_upload(chrome, key):
    editors = {
        "wx": '<input placeholder="短标题"><div contenteditable="true" class="input-editor"></div>',
        "ks": '<textarea placeholder="添加描述"></textarea>',
        "bjh": '<input placeholder="添加标题获得更多推荐"><textarea placeholder="添加视频简介"></textarea>',
        "tk": '<div contenteditable="true" class="public-DraftEditor-content"></div>',
    }
    # 快手与 TikTok 用动态创建的文件选择器，页面中没有常驻的文件控件。
    if key in ("ks", "tk"):
        button = "Select video" if key == "tk" else "上传视频"
        upload = f"""<button class="_upload-btn" onclick="let i=document.createElement('input');i.type='file';i.onchange=()=>document.querySelector('section').hidden=false;i.click()">{button}</button>"""
    else:
        upload = """<input type="file" accept="video/*" onchange="document.querySelector('section').hidden=false">"""
    holder = {
        "wx": "cover-set-inner",
        "ks": "cover-wrap",
        "bjh": "video-cover",
        "tk": "cover-card",
    }[key]
    dialog = {
        "wx": "weui-desktop-dialog",
        "ks": "ant-modal-content",
        "bjh": "cheetah-modal-content",
        "tk": "cover-modal",
    }[key]
    edit = {"wx": "更换封面", "ks": "封面编辑", "bjh": "设置封面", "tk": "Edit cover"}[
        key
    ]
    submit = {"wx": "发表", "ks": "发布", "bjh": "发布", "tk": "Post"}[key]
    tip = {"wx": "", "ks": "重新上传", "bjh": "上传成功", "tk": "Uploaded"}[key]
    page = fixture_page(
        chrome,
        key,
        upload
        + f"""
    <section hidden><b>{tip}</b>{editors[key]}
    <div class="{holder}"><img width="70" id="preview"><button onclick="document.querySelector('dialog').showModal()">{edit}</button></div>
    <dialog class="{dialog}"><input type="file" accept="image/*" onchange="this.nextElementSibling.src=window.URL.createObjectURL(this.files[0])">
    <img width="60"><button onclick="document.getElementById('preview').src=this.previousElementSibling.src;this.parentElement.close()">{"Save" if key == "tk" else "确定"}</button></dialog>
    <div class="form-btns"><button onclick="send()">{submit}</button></div>
    <div role="dialog" hidden id="extra"><button onclick="finish()">确认发布</button></div>
    </section>
    <script>
    window.clicks=0;window.acks=0;
    function send(){{window.clicks++; if('{key}'==='ks')document.getElementById('extra').hidden=false; else finish()}}
    function finish(){{window.acks++;history.pushState(null,'','{p.SUCCESS_PATHS[key]}')}}
    </script>""",
    )
    return page


@pytest.mark.parametrize("key", ["wx", "ks", "bjh", "tk"])
def test_other_publish(chrome, key, data):
    page = create_upload(chrome, key)
    calls = []
    f = dict(data["form"], wxShort="短标题测试文章", platforms=[key])
    p.publish_page(
        page,
        key,
        f,
        f["cover"],
        lambda m: None,
        lambda: calls.append("commit"),
        limit=5,
    )
    assert calls == ["commit"]
    assert page.evaluate("[window.clicks,window.acks]") == [1, 1]
    assert page.locator("#preview").get_attribute("src").startswith("blob:")
    if key == "wx":
        assert page.locator("input[placeholder=短标题]").input_value() == f["wxShort"]
    if key == "bjh":
        assert page.locator("input[placeholder*=标题]").input_value() == f["title"]
    text = page.locator("textarea,[contenteditable]").evaluate(
        "e=>e.value??e.innerText"
    )
    assert "统一简介" in text and "#测试" in text
    if key != "bjh":
        assert text.startswith("统一标题")
    page.close()


YT = """
<button id="upload-icon" onclick="document.querySelector('main').hidden=false">上传视频</button>
<main hidden><button id="select-files-button" onclick="let i=document.createElement('input');i.type='file';i.onchange=()=>document.querySelector('section').hidden=false;i.click()">选择文件</button>
<section hidden><div id="title-textarea"><div contenteditable="true" id="textbox"></div></div>
<div id="description-textarea"><div contenteditable="true" id="textbox"></div></div>
<div id="thumbnail-container"><input type="file" accept="image/*" onchange="this.nextElementSibling.src=window.URL.createObjectURL(this.files[0])"><img width=50></div>
<input name="kids" type=radio value="VIDEO_MADE_FOR_KIDS_MFK"><input name="kids" type=radio value="VIDEO_MADE_FOR_KIDS_NOT_MFK">
<span>Upload complete</span><button id="next-button" onclick="if(++window.steps===3){document.querySelector('aside').hidden=false;this.hidden=true}">Next</button>
<aside hidden><input name="visibility" type=radio value="PUBLIC"><input name="visibility" type=radio value="PRIVATE"><input name="visibility" type=radio value="UNLISTED">
<button id="done-button" onclick="window.clicks++;document.querySelector('ytcp-video-share-dialog').hidden=false">Publish</button></aside>
<ytcp-video-share-dialog hidden>已发布</ytcp-video-share-dialog></section></main>
<script>window.steps=0;window.clicks=0</script>"""


@pytest.mark.parametrize(
    "audience,visibility,rehearsal",
    [
        ("general", "PUBLIC", False),
        ("kids", "PRIVATE", True),
        ("general", "UNLISTED", False),
    ],
)
def test_yt(chrome, data, audience, visibility, rehearsal):
    page = fixture_page(
        chrome,
        "yt",
        YT if visibility == "PUBLIC" else YT.replace(">Publish<", ">Save<"),
    )
    form = dict(
        data["form"], platforms=["yt"], audience=audience, visibility=visibility
    )
    calls = []
    p.publish_page(
        page,
        "yt",
        form,
        form["cover"],
        lambda _: None,
        lambda: calls.append("commit"),
        rehearsal,
        limit=12,
    )
    assert page.evaluate("window.steps") == 3
    assert len(calls) == page.evaluate("window.clicks") == int(not rehearsal)
    assert page.locator("[name=visibility]:checked").input_value() == visibility
    assert (
        page.locator("[name=kids]:checked")
        .input_value()
        .endswith("NOT_MFK" if audience == "general" else "KIDS_MFK")
    )
    assert "统一简介" in page.locator("#description-textarea").inner_text()
    page.close()


def test_all_eight(service, data, monkeypatch):
    f = data["form"]
    f.update(platforms=list(main.KEYS), visibility="PRIVATE", audience="general")
    data["covers"] = {k: v["hash"] for k, v in main.covers(f).items()}
    calls = []

    def publish(folder, key, form, cover, stage, commit, check):
        assert form == f and Path(cover).stem == data["covers"][key]
        calls.append(key)
        time.sleep(0.1)
        commit()

    monkeypatch.setattr(p, "run", publish)
    service.action(data)
    for _ in range(200):
        service.tick()
        assert len(service.active) <= 3
        if all(r["status"] == "submitted" for r in tasks(service)):
            break
        time.sleep(0.05)
    assert sorted(calls) == sorted(p.URL) and len(calls) == 8
    assert len([r for r in tasks(service) if r["status"] == "submitted"]) == 8


def test_require_options(data):
    f = data["form"]
    with pytest.raises(Problem, match="受众"):
        main.validate(dict(f, platforms=["yt"]))
    with pytest.raises(Problem, match="可见性"):
        main.validate(dict(f, platforms=["yt"], audience="general"))
    with pytest.raises(Problem, match="短标题"):
        main.validate(dict(f, platforms=["wx"], wxShort="短"))
    with pytest.raises(Problem, match="百家号"):
        main.validate(dict(f, platforms=["bjh"], title="长" * 31))


def test_youtube_visibility_mismatch(chrome, data):
    page = fixture_page(chrome, "yt", YT)
    f = dict(data["form"], platforms=["yt"], visibility="PRIVATE", audience="general")
    # 模拟选择私享后网页仍显示公开发布按钮。
    with pytest.raises(Problem, match="可见性不一致"):
        p.publish_page(
            page,
            "yt",
            f,
            f["cover"],
            lambda _: None,
            lambda: pytest.fail("禁止提交"),
            limit=12,
        )
    assert page.evaluate("window.clicks") == 0
    page.close()


@pytest.mark.parametrize("key", ["wx", "ks", "tk", "bjh"])
def test_others_check_only(chrome, key, data):
    page = create_upload(chrome, key)
    f = dict(data["form"], platforms=[key])
    p.publish_page(
        page,
        key,
        f,
        f["cover"],
        lambda _: None,
        lambda: pytest.fail("禁止提交"),
        True,
        limit=8,
    )
    assert page.evaluate("[window.clicks,window.acks]") == [0, 0]
    page.close()
