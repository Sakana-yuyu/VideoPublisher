"""所有网络请求均被拦截，仅用合成视频和本机页面测试。"""

from pathlib import Path
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import imageio_ffmpeg
import pytest
from PIL import Image
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import main
import platforms
from media import Problem, fingerprint


@pytest.fixture(scope="session")
def clip(tmp_path_factory):
    p = tmp_path_factory.mktemp("素材") / "演示.mp4"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:duration=2",
            "-pix_fmt",
            "yuv420p",
            str(p),
        ],
        check=True,
    )
    return str(p)


@pytest.fixture()
def data(clip, tmp_path):
    cover = tmp_path / "图.png"
    Image.new("RGB", (400, 200), "#41abb9").save(cover)
    f = dict(
        video=clip,
        cover=str(cover),
        title="统一标题",
        desc="统一简介\n第二行",
        tags=["测试"],
        platforms=["dy", "xhs", "bili"],
        mode="blur",
        copyright="自制",
        category="",
    )
    return dict(
        op="enqueue",
        form=f,
        digest=fingerprint(clip),
        covers={k: v["hash"] for k, v in main.covers(f).items()},
        rehearsal=False,
    )


@pytest.fixture
def service(tmp_path):
    s = main.Service(tmp_path)
    for k in main.KEYS:
        s.state(k, "已连接")
    yield s
    s.db.close()


def tasks(s):
    return s.action({"op": "status"})["tasks"]


def wait(s):
    end = time.monotonic() + 10
    while s.active and time.monotonic() < end:
        time.sleep(0.05)
    assert not s.active


def test_media(service, data):
    f = data["form"]
    info = service.action(dict(op="video", video=f["video"]))
    assert info["seconds"] == 2 and info["dimensions"] == "640 × 360"
    f.update(cover="", second=1.1)
    for mode in ("crop", "blur", "original"):
        f["mode"] = mode
        out = main.covers(f, service.images)
        with Image.open(out["bili"]) as im:
            assert im.size == ((640, 360) if mode == "original" else (1600, 1000))


def test_invalid(service, data):
    with pytest.raises(Problem):
        service.action(dict(data, digest="changed"))
    with pytest.raises(Problem):
        service.action(dict(data, covers={}))
    with pytest.raises(Problem):
        service.action(dict(data, form=dict(data["form"], title="字" * 21)))
    assert not tasks(service)


def test_duplicate_and_recovery(service, data):
    def enqueue(i):
        try:
            service.action(data)
            return 1
        except Problem:
            return 0

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(enqueue, range(2))) == 1
    assert len(tasks(service)) == 3
    service.change(1, "sending", "")
    service.change(2, "running", "")
    s = main.Service(service.root)
    assert [r["status"] for r in tasks(s)] == ["failed", "failed", "unknown"]
    with pytest.raises(Problem):
        s.action(dict(op="retry", id=1))
    s.action(dict(op="resolve", id=1, sent=False))
    s.action(dict(op="retry", id=1))
    s.db.close()


def test_per_site(service, data, monkeypatch):
    calls = []

    def fake(folder, key, form, cover, stage, commit, check):
        calls.append(key)
        if key == "xhs" and calls.count(key) == 1:
            raise platforms.LoginRequired("验证")
        commit()
        if key == "dy":
            raise TimeoutError()

    monkeypatch.setattr(platforms, "run", fake)
    service.action(data)
    service.tick()
    wait(service)
    assert [t["status"] for t in tasks(service)] == ["submitted", "failed", "unknown"]
    service.action(dict(op="retry", id=2))
    service.tick()
    wait(service)
    assert sorted(calls) == ["bili", "dy", "xhs", "xhs"]
    assert tasks(service)[1]["status"] == "submitted"


def test_multiple_ratios(service, data, tmp_path):
    ratio = tmp_path / "横图.jpg"
    wide = tmp_path / "宽屏.jpg"
    Image.new("RGB", (400, 300), "green").save(ratio)
    Image.new("RGB", (480, 270), "purple").save(wide)
    f = data["form"]
    f.update(ratioCover=str(ratio), wideCover=str(wide), showBrowser=True)
    with pytest.raises(Problem, match="封面与预览不符"):
        service.action(data)
    hashes = {k: v["hash"] for k, v in main.covers(f).items()}
    assert hashes["xhs"] == hashes["ratio"] != hashes["dy"]
    assert hashes["bili"] != hashes["ratio"]
    service.action(dict(data, covers=hashes))
    assert len(tasks(service)) == 3
    snapshot = service.db.execute(
        "SELECT json_extract(form,'$.ratioSnapshot') FROM tasks WHERE platform='dy'"
    ).fetchone()[0]
    assert fingerprint(snapshot) == hashes["ratio"]
    Path(snapshot).write_bytes(b"wrong")
    service.execute(service.rows("SELECT * FROM tasks WHERE platform='dy'")[0])
    assert "横版封面" in tasks(service)[-1]["note"]


def test_creator_fields(chrome):
    page = chrome.new_page()
    page.set_content(
        '<input placeholder="填写标题"><span class="video-plugin-title-action"> 重新上传 </span><input placeholder="创作声明">'
    )
    assert platforms.upload_finished(page.main_frame, "xhs")
    with pytest.raises(Problem, match="创作声明"):
        platforms.bilibili_options(page.main_frame, {"copyright": "自制"})
    page.close()


def test_timing(service, data):
    service.action(dict(data, due=time.time() + 3600))
    service.tick()
    assert not service.active
    service.action(dict(op="cancel", id=1))
    assert tasks(service)[2]["status"] == "cancelled"


@pytest.fixture(scope="module")
def chrome():
    with sync_playwright() as pw:
        b = pw.chromium.launch(channel="chrome", headless=True)
        yield b
        b.close()


def offline(chrome, key):
    page = chrome.new_page(service_workers="block")
    html = """<!doctype html><meta charset="utf-8">
    <input type=file accept="video/mp4" onchange="document.querySelector('section').hidden=false">
    <section hidden>
    <b>上传成功</b><input placeholder="填写标题"><div class="ql-editor" contenteditable="true"></div>
    <button>自制</button>
    <input placeholder="标签" onkeydown="if(event.key==='Enter'){this.nextElementSibling.textContent=this.value;this.value=''}"><span class="tag-item"></span>
    <div class="cover-plugin-preview"><img width=64><button class="operator" onclick="document.querySelector('dialog').showModal()">选择封面</button></div>
    <dialog role="dialog"><input type=file accept="image/*" onchange="this.nextElementSibling.src=window.URL.createObjectURL(this.files[0])">
    <img width=60><button onclick="document.querySelector('.cover-plugin-preview img').src=this.previousElementSibling.src;this.parentElement.close()">完成</button></dialog>
    <button id="go" onclick="window.submits=(window.submits||0)+1;document.querySelector('p').textContent='投稿成功'">PUBLISH</button><p></p></section>""".replace(
        "PUBLISH", "立即投稿" if key == "bili" else "发布"
    )
    page.route(
        "**/*",
        lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=html),
    )
    page.goto(platforms.URL[key])
    return page


@pytest.mark.parametrize("key", ("dy", "xhs", "bili"))
def test_flow(chrome, key, data):
    page = offline(chrome, key)
    commits = []
    f = data["form"]
    platforms.publish_page(
        page, key, f, f["cover"], lambda _: None, lambda: commits.append(True), limit=5
    )
    assert commits == [True] and page.evaluate("window.submits") == 1
    assert page.locator(".ql-editor").inner_text().startswith(f["desc"])
    assert page.locator("input[placeholder=填写标题]").input_value() == f["title"]
    assert (
        page.locator(".cover-plugin-preview img")
        .get_attribute("src")
        .startswith("blob:")
    )
    page.close()


def bili_editor(chrome):
    page = offline(chrome, "bili")
    page.locator("input[placeholder=标签]").evaluate(
        """e => {
          e.outerHTML = '<input placeholder="创作声明" value="内容含营销信息">' +
            '<div class="tag-input-wrp"><div class="tag-pre-wrp"></div>' +
            '<input placeholder="回车添加标签"></div><div>音乐制作</div>';
          const selected = document.querySelector('.tag-pre-wrp');
          window.addTag = name => {
            const row = document.createElement('div');
            row.className = 'label-item-v2-container';
            row.innerHTML = '<span></span><button class="close"></button>';
            row.firstChild.textContent = name;
            row.lastChild.onclick = () => row.remove();
            selected.append(row);
          };
          ['坂井泉水', '#AI翻唱', '纯人声', '阿卡贝拉'].forEach(addTag);
          window.attempts = {};
          document.querySelector('.tag-input-wrp input').onkeydown = event => {
            if (event.key !== 'Enter') return;
            const tag = event.target.value;
            attempts[tag] = (attempts[tag] || 0) + 1;
            if (tag === '残留') return;
            event.target.value = '';
            if (tag === '音乐制作' || (tag === 'RVC' && attempts[tag] === 1)) return;
            setTimeout(() => addTag(tag), tag === 'SakanaVC' ? 650 : 20);
          };
        }"""
    )
    return page


@pytest.mark.parametrize("strict", [False, True])
def test_bili_tag_submission(chrome, data, strict):
    page = bili_editor(chrome)
    f = dict(
        data["form"],
        declaration="内容含营销信息",
        tags=["AI翻唱", "SakanaVC", "RVC", "人声分离", "音乐制作"],
        biliStrictTags=strict,
    )
    commits = []

    def publish():
        return platforms.publish_page(
            page,
            "bili",
            f,
            f["cover"],
            lambda _: None,
            lambda: commits.append(1),
            limit=5,
        )

    if strict:
        with pytest.raises(Problem, match="音乐制作"):
            publish()
        assert not commits and not page.evaluate("window.submits")
    else:
        assert (
            publish() == "B 站已接受 AI翻唱、SakanaVC、RVC、人声分离，已跳过 音乐制作"
        )
        assert commits == [1] and page.evaluate("window.submits") == 1
    assert page.evaluate("attempts") == {
        "SakanaVC": 1,
        "RVC": 2,
        "人声分离": 1,
        "音乐制作": 2,
    }
    assert f["tags"][-1] == "音乐制作"
    page.close()


@pytest.mark.parametrize(
    "tags, change, message",
    [
        (["音乐制作"], "", "未接受任何标签"),
        (["AI翻唱", "残留"], "", "仍在输入框"),
        (["AI翻唱"], "addTag('无关')", "多余"),
        (["AI翻唱"], "addTag('AI翻唱')", "重复"),
        (["AI翻唱", "人声分离"], "document.querySelector('.close').click()", "丢失"),
        (["AI翻唱"], "document.querySelector('.tag-input-wrp').remove()", "区域已变化"),
    ],
)
def test_bili_tag_guard(chrome, tags, change, message):
    page = bili_editor(chrome)
    page.locator("section").evaluate("e => e.hidden=false")
    with pytest.raises(Problem, match=message):
        check = platforms.bili_set_tags(page.main_frame, tags)
        if change:
            page.evaluate(change)
        check(False)
    assert not page.evaluate("window.submits")
    page.close()


def test_bili_partial_history_and_dedup(service, data, monkeypatch):
    def fake(folder, key, form, cover, stage, commit, rehearsal):
        if not rehearsal:
            commit()
        return "B 站已接受 测试，已跳过 音乐制作"

    monkeypatch.setattr(platforms, "run", fake)
    data["form"].update(
        platforms=["bili"], tags=["测试", "音乐制作"], biliStrictTags=False
    )
    for dry in (True, False):
        service.action(dict(data, rehearsal=dry))
        service.tick()
        wait(service)
        row = tasks(service)[0]
        assert row["status"] == ("checked" if dry else "submitted")
        assert "已跳过 音乐制作" in row["note"]
    with pytest.raises(Problem, match="重复发布"):
        service.action(data)
    assert len(tasks(service)) == 2


def test_douyin_single_editor(chrome, data):
    page = offline(chrome, "dy")
    page.locator("input[placeholder=填写标题]").evaluate("e => e.remove()")
    page.locator(".ql-editor").evaluate("e => e.className='notranslate'")
    f = data["form"]
    platforms.publish_page(
        page, "dy", f, f["cover"], lambda _: None, lambda: None, True, limit=5
    )
    assert (
        page.locator(".notranslate").inner_text()
        == f["title"] + "\n" + f["desc"] + "\n#测试"
    )
    page.close()


def test_truncated_title_stops_upload(chrome, data):
    page = offline(chrome, "xhs")
    page.locator("input[placeholder=填写标题]").evaluate("e => e.maxLength=2")
    f = data["form"]
    with pytest.raises(Problem, match="截断"):
        platforms.publish_page(
            page,
            "xhs",
            f,
            f["cover"],
            lambda _: None,
            lambda: pytest.fail("禁止提交"),
            limit=5,
        )
    assert not page.evaluate("window.submits")
    page.close()


def test_bili_new_receipt(chrome):
    page = offline(chrome, "bili")
    assert not platforms.receipt(page, "bili")
    page.set_content("<h2>稿件投递成功</h2>")
    assert platforms.receipt(page, "bili")
    page.close()


def test_bili_dismiss_local_drafts(chrome):
    page = chrome.new_page()
    page.set_content(
        """
        <div id="notice">
          本地浏览器存在 3 个未提交的视频
          <button>继续编辑</button>
          <button onclick="window.skipped=true;document.querySelector('#notice').remove()">不用了</button>
        </div>
        <input type="file" accept=".mp4">
        """
    )
    assert platforms.dismiss_bili_local_drafts(page) is True
    assert page.evaluate("window.skipped") is True
    assert platforms.dismiss_bili_local_drafts(page) is False
    page.close()


def test_xhs_closed_buttons(chrome):
    page = chrome.new_page()
    page.set_content("""<xhs-publish-btn style="display:block;height:90px;width:680px"
    is-publish="true" is-save-draft="true" submit-text="发布" submit-disabled="false"
    submit-loading="false"></xhs-publish-btn>
    <script>
    const root = document.querySelector("xhs-publish-btn").attachShadow({mode:"closed"});
    root.innerHTML = '<div style="display:flex;justify-content:center;gap:24px;padding:25px"><button style="width:120px" onclick="window.save=true">暂存离开</button><button style="width:120px;height:40px;background:#ff2542;color:white;border:0;border-radius:20px" onclick="window.sent=true">发布</button></div>'
    </script>""")
    btn = platforms.submit_button(page.main_frame, "xhs")
    initial = platforms.xhs_position(btn)
    btn.click(trial=True, **initial)
    btn.click(**platforms.xhs_position(btn))
    assert page.evaluate("window.sent && !window.save")
    btn.evaluate('el=>el.setAttribute("submit-disabled","true")')
    with pytest.raises(Problem, match="暂时无法发布"):
        platforms.xhs_position(btn)
    page.close()


def test_xhs_custom_button_no_receipt(chrome, data):
    page = offline(chrome, "xhs")
    page.locator(
        "#go"
    ).evaluate("""el=>{const btn=document.createElement("xhs-publish-btn")
    btn.style.display="block"
    btn.textContent="发布"
    btn.onclick=()=>window.submits=(window.submits||0)+1
    el.replaceWith(btn)}""")
    f = data["form"]
    calls = []
    with pytest.raises(Problem, match="回执"):
        platforms.publish_page(
            page, "xhs", f, f["cover"], lambda _: None, lambda: calls.append(1), limit=2
        )
    assert calls == [1] and page.evaluate("window.submits") == 1
    page.close()


def test_bili_nested_upload(chrome, data):
    page = offline(chrome, "bili")
    page.evaluate(
        """url=>{let f=document.createElement("iframe")
    f.width=900
    f.height=600
    f.src=url+"?child=1"
    document.body.replaceChildren(f)}""",
        platforms.URL["bili"],
    )
    f = data["form"]
    platforms.publish_page(
        page, "bili", f, f["cover"], lambda _: None, lambda: None, limit=5
    )
    assert page.frames[1].evaluate("window.submits") == 1
    assert page.frames[1].locator(".tag-item").inner_text() == "测试"
    page.close()


def test_rehearsal(chrome, data):
    page = offline(chrome, "dy")
    f = data["form"]
    platforms.publish_page(
        page,
        "dy",
        f,
        f["cover"],
        lambda _: None,
        lambda: pytest.fail("禁止提交"),
        True,
        limit=5,
    )
    assert not page.evaluate("window.submits")
    page.close()


def test_missing_cover(chrome, data):
    page = offline(chrome, "xhs")
    page.locator("input[accept='video/mp4']").set_input_files(data["form"]["video"])
    page.locator("dialog button").evaluate(
        "el=>el.onclick=()=>el.parentElement.close()"
    )
    with pytest.raises(Problem, match="回显"):
        platforms.set_cover(page.main_frame, "xhs", data["form"]["cover"], seconds=2)
    assert not page.evaluate("window.submits")
    page.close()
