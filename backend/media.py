import base64
import hashlib
import io
import re
import subprocess
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageFilter, ImageOps

VIDEO = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
IMAGE = {".jpg", ".jpeg", ".png", ".webp"}
SIZES = {
    "dy": (1080, 1440),
    "xhs": (1080, 1440),
    "bili": (1600, 1000),
    "wx": (1080, 1440),
    "ks": (1080, 1440),
    "bjh": (1280, 720),
    "tk": (1080, 1920),
    "yt": (1280, 720),
}


class Problem(Exception):
    """可安全显示给用户的操作提示。"""


def local(name, extensions):
    p = Path(name)
    if (
        not p.is_absolute()
        or str(p).startswith("\\\\")
        or p.suffix.lower() not in extensions
    ):
        raise Problem("请使用本机支持的文件格式")
    if not p.is_file() or p.stat().st_size == 0:
        raise Problem("文件不存在或为空，请重新选择")
    return p


def fingerprint(path):
    with open(path, "rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def preview(im):
    thumb = im.copy()
    thumb.thumbnail((520, 340))
    buf = io.BytesIO()
    thumb.save(buf, "JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def frame(video, sec):
    if not 0 <= sec <= 86400:
        raise Problem("截帧时间无效")
    proc = subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-nostdin",
            "-hide_banner",
            "-protocol_whitelist",
            "file,pipe",
            "-ss",
            str(sec),
            "-i",
            str(video),
            "-frames:v",
            "1",
            "-an",
            "-vf",
            "scale=min(1920\\,iw):-2",
            "-c:v",
            "mjpeg",
            "-q:v",
            "2",
            "-f",
            "image2pipe",
            "-",
        ],
        capture_output=True,
        timeout=35,
        creationflags=0x08000000,
    )
    if proc.returncode or not proc.stdout:
        raise Problem("视频无法解码或该时间点没有画面，请更换文件或截帧时间")
    im = Image.open(io.BytesIO(proc.stdout)).convert("RGB")
    info = proc.stderr.decode(errors="replace")
    duration = re.search(r"Duration: (\d+):(\d+):([\d.]+)", info)
    seconds = 0
    if duration:
        h, m, s = map(float, duration.groups())
        seconds = h * 3600 + m * 60 + s
    dims = re.search(r"Video: .*? (\d{2,5})x(\d{2,5})\b", info)
    return im, dict(
        seconds=seconds,
        size=video.stat().st_size,
        dimensions=" × ".join(dims.groups()) if dims else "",
    )


def source(form):
    if form.get("cover"):
        with Image.open(local(form["cover"], IMAGE)) as img:
            if img.width * img.height > 48000000:
                raise Problem("封面过大，请缩小至 4800 万像素以内")
            image = ImageOps.exif_transpose(img).convert("RGBA")
            base = Image.new("RGB", image.size, "white")
            base.paste(image, mask=image.getchannel("A"))
            return base
    return frame(local(form["video"], VIDEO), float(form["second"]))[0]


def render(image, key, mode):
    if mode == "original":
        out = image.copy()
        out.thumbnail((2400, 2400))
        return out
    size = SIZES[key]
    if mode == "crop":
        return ImageOps.fit(image, size, method=Image.Resampling.LANCZOS)
    if mode != "blur":
        raise Problem("未知封面模式")
    bg = ImageOps.fit(image, size).filter(ImageFilter.GaussianBlur(36))
    fg = ImageOps.contain(image, size, method=Image.Resampling.LANCZOS)
    bg.paste(fg, ((size[0] - fg.width) // 2, (size[1] - fg.height) // 2))
    return bg


def covers(form, folder=None):
    image = source(form)
    wide = ratio = None
    results = {}
    rendered = {}
    keys = list(form["platforms"])
    if form.get("ratioCover") and {"dy", "bili"}.intersection(keys):
        keys.append("ratio")
    for key in keys:
        current = image
        if key == "ratio" or (key == "xhs" and form.get("ratioCover")):
            if ratio is None:
                ratio = source({"cover": form["ratioCover"]})
            current = ratio
        elif form.get("wideCover") and SIZES[key][0] > SIZES[key][1]:
            if wide is None:
                wide = source({"cover": form["wideCover"]})
            current = wide
        size = (id(current), SIZES[key] if current is image else current.size)
        if size in rendered:
            results[key] = rendered[size]
            continue
        # 单独选择的横图按原图交给平台，避免重复裁剪。
        out = render(current, key, form["mode"] if current is image else "original")
        buf = io.BytesIO()
        for quality in (92, 84, 72, 60):
            buf.seek(0)
            buf.truncate()
            out.save(buf, "JPEG", quality=quality, optimize=True)
            if buf.tell() < 1900000:
                break
        digest = hashlib.sha256(buf.getvalue()).hexdigest()
        if folder:
            dest = folder / (digest + ".jpg")
            if not dest.exists() or fingerprint(dest) != digest:
                dest.write_bytes(buf.getvalue())
            results[key] = str(dest)
        else:
            results[key] = dict(url=preview(out), hash=digest)
        rendered[size] = results[key]
    return results
