"""Local image artifact generation for social draft tasks.

This is a deterministic fallback renderer, not a diffusion/image-model backend.
It exists so Xiaoyan can produce a real previewable/downloadable image artifact
and carry that artifact through the publish pipeline. A future provider can
replace this module without changing the artifact contract.
"""

from __future__ import annotations

import io
import os
import textwrap
import re
from pathlib import Path
from typing import Any

from app.artifacts import model
from app.artifacts import service as artifact_service

_STICKER_DIR = Path(__file__).resolve().parents[1] / "assets" / "stickers"


_IMAGE_WORDS = (
    "\u5716", "\u5716\u7247", "\u914d\u5716", "\u756b\u5716", "\u5e6b\u6211\u756b",
    "\u751f\u6210\u5716", "\u793e\u7fa4\u5716", "\u5c01\u9762", "\u6d77\u5831",
    "image", "picture", "visual",
)

# One definition of 「this is a screenshot request」, shared with task_complexity.
# It was a word list that had 截圖 and 截張圖 but not 截個圖, so 「幫我截個圖」 was read
# as a request to GENERATE a picture and answered 「你想做什麼樣的圖？一隻在海邊的貓，
# 插畫風」 — while desktop_screenshot sat there unused.
# 「幫我截一張螢幕圖」 has 螢幕 between the count and 圖, so it was drawn instead; the
# screen word is allowed there, and 截 alone still needs 圖 or 畫面 (not 截止).
_SCREENSHOT_RE = re.compile(
    r"[截擷]\s*(?:一)?\s*[個張]?\s*(?:螢幕|畫面|桌面)?\s*(?:圖|畫面)"
    r"|螢幕(?:截|擷)圖|擷取(?:畫面|螢幕)"
    r"|拍\s*[個張]?\s*(?:畫面|螢幕)|screen\s*shot|screenshot",
    re.I)

# Editing a picture that already exists is not asking for one to be drawn.
# 「幫我把這張圖去背」 matched the bare word 圖 and got the same 「what shall I draw?」
# reply, with remove_background available the whole time.
_IMAGE_EDIT_RE = re.compile(
    r"去背|去背景|退底|裁切|裁剪|剪裁|壓縮|轉檔|縮圖|改(?:大小|尺寸)|調整(?:大小|尺寸)"
    # 「把圖片資料夾裡最新的一張照片變成黑白」 was asked what it wanted drawn.
    r"|黑白|灰階|旋轉|翻轉|轉正|縮小|放大|變亮|變暗|調亮|調暗")


def is_screenshot_request(text: str) -> bool:
    """Capture the screen, as opposed to drawing something."""
    return bool(_SCREENSHOT_RE.search(text or ""))


# Making an existing picture clear or print-ready (image_enhance and friends).
# 「那張歲末特賣海報好糊，幫我變清楚」 and 「店家插畫幫我轉成向量圖」 matched 海報 / 圖
# and were asked what to draw. Only when nothing asks for a NEW picture: 「設計一張可以
# 印刷的海報」 is still a drawing request.
_CLARITY_RE = re.compile(
    r"變清楚|變清晰|清晰化|好糊|很糊|太糊|糊掉|模糊|解析度|dpi|向量|svg|去雜訊|雜點|修復|"
    r"夠不夠印|大圖輸出", re.I)


# Edits that only a picture has. The others (壓縮 / 轉檔 / 旋轉 / 放大 / 縮小…) are said of
# files, folders, PDFs and words too: 「我想用 7-Zip 解壓縮檔案」 read as a picture edit
# through the 壓縮 inside 解壓縮 (the owner's own request, replayed 2026-10-21), and so
# would 「把資料夾壓縮成 zip」 and 「字放大一點」. They count only beside a picture word.
_PICTURE_ONLY_EDIT_RE = re.compile(r"去背|去背景|退底|黑白|灰階")
_PICTURE_WORD_RE = re.compile(r"圖|照片|相片|海報|插畫|頭像|logo|封面|png|jpe?g|heic|webp|gif", re.I)


def wants_image_edit(text: str) -> bool:
    """Change a picture that already exists (never a video: 「這支影片變清楚」)."""
    from app.agent import media_intent

    t = text or ""
    if media_intent.is_video_request(t):
        return False
    if _PICTURE_ONLY_EDIT_RE.search(t):
        return True
    if _IMAGE_EDIT_RE.search(t.replace("解壓縮", "")) and _PICTURE_WORD_RE.search(t):
        return True
    return bool(_CLARITY_RE.search(t)) and not _CREATION_CUE_RE.search(t)


# Asking WHERE the picture is, is not asking for one. 「有動作嗎? 圖片呢?」 was read as a
# fresh request whose subject was the two characters after 「圖片」, so it produced
# 呢.png. A creation cue still wins - 「可以幫我做一張圖嗎？」 is a request that
# happens to be phrased as a question.
_IMAGE_STATUS_RE = re.compile(
    r"(圖片?呢|圖片?在哪|圖片?好了(嗎|沒)|圖片?完成了嗎|圖片?出來了嗎|"
    r"有圖片?嗎|圖片?呾)")
# 畫 as a verb, not inside a noun: 「店家插畫轉成向量圖」 is about an existing 插畫.
_CREATION_CUE_RE = re.compile(
    r"((?<![插漫動版油國])畫(?![質面素])|生成|產生|做一張|設計|配一張|來一張|弄一張|製作|create|generate|draw)")


def asks_about_an_image(text: str) -> bool:
    """A question about a picture that should already exist, not a request for one.

    Context decides what to do with it: 「配圖呢」 while a draft is waiting IS a
    request for that draft's illustration, so the caller checks the task state
    before treating this as a non-request.
    """
    t = text or ""
    if _CREATION_CUE_RE.search(t):
        return False
    return bool(_IMAGE_STATUS_RE.search(t))


# 圖 alone matched 圖表 / 地圖 / 圖書館: 「把三個月的營收做成圖表」 was answered 「你想做
# 什麼樣的圖？例如一隻在海邊的貓」. A chart is drawn from data, by the spreadsheet tool.
# 趨勢圖 is not listed: 「幫我畫一張房市趨勢圖」 asks for an illustration, by design.
# A diagram is words in a structure (流程圖 / 架構圖 / 專案路線圖), and the picture route
# draws WITHOUT words: 「專案路線圖整理成表格」 went to it. The model decides how to
# make one.
# A cover for a film already cut is made from that film's own footage (video_edit
# cover-only), not drawn: 「剛剛剪好的精選房屋導覽沒有封面，幫我補一張」 went to the
# picture route (the owner's request, replayed 2026-10-21).
_COVER_OF_A_MADE_FILM_RE = re.compile(
    r"(?:剪好|剪完|剪的|做好的影片|做的影片)[^，。！？\n]{0,14}(?:封面|縮圖)"
    r"|(?:這|那)支[^，。！？\n]{0,12}(?:封面|縮圖)")


_NOT_A_PICTURE_RE = re.compile(
    r"圖表|統計圖|長條圖|折線圖|圓餅圖|柱狀圖|直條圖|chart|graph|地圖|圖書|意圖|企圖|試圖"
    r"|路線圖|流程圖|架構圖|組織圖|甘特圖|心智圖|關係圖|時間軸圖")


# Talking about the picture ENGINE is not asking for a picture: 「幫我安裝圖片 AI 引擎」
# matched 圖片 and was asked what to draw. A creation cue still wins.
_ABOUT_THE_ENGINE_RE = re.compile(r"安裝|引擎|裝好|解除安裝|移除")


# A picture that is designed, not just drawn: a poster with a date and place, a card
# that says 「中秋快樂」. 「幫我做一張活動海報：10月25日 社區二手市集，地點中正公園」 was
# asked 「你想做什麼樣的圖？」 by the fixed route, whose prompt also forbids text. The
# model lays these out with create_image (picture drawn, words set in a real font).
_DESIGNED_RE = re.compile(
    r"海報|賀卡|卡片|邀請卡|邀請函|傳單|dm|名片|菜單|封面|banner|看板|logo|貼文圖|"
    r"[「『\"][^」』\"]{1,40}[」』\"]|\d{1,2}\s*[月/]\s*\d{1,2}|[：:]", re.I)


def wants_a_designed_picture(text: str) -> bool:
    from app.agent import media_intent

    return bool(_DESIGNED_RE.search(text or "")) and not media_intent.is_video_request(text)


# A picture that is PART of something else being made is not a picture request: 「剪
# 成短影音，要加重點大字和插圖」 was asked 「你想做什麼樣的圖？」 and never reached the
# video editor. The model decides how the other thing gets its pictures.
_PART_OF_ANOTHER_DELIVERABLE_RE = re.compile(
    r"簡報|投影片|ppt|文件|報告|word|excel|試算表|網頁|網站", re.I)


# Work on pictures that already exist is file work: 「找出圖片資料夾裡重複的照片」 was
# asked 「你想做什麼樣的圖？」 (2026-10-18). 圖片資料夾 / 圖片庫 is the Pictures folder.
_PICTURES_FOLDER_RE = re.compile(r"圖片(?:資料夾|庫|夾)")
_FILE_WORK_ON_PICTURES_RE = re.compile(
    r"找出|找一下|找找|搜尋|整理|分類|歸類|搬|移到|移動|刪|重複|改名|命名|備份|壓縮|列出|幾張|哪些|打開|開啟|傳給|寄給")


# What a picture SAYS moved somewhere else is reading, not drawing: 「幫我把圖片的備註欄的
# 內容改到我們的物件特色描述內」 was asked 「你想做什麼樣的圖？」 (2026-11-20).
_WHAT_A_PICTURE_SAYS_RE = re.compile(
    r"(?:圖片|照片|截圖|圖檔|圖)[^，。,]{0,12}(?:內容|資料|文字|欄位?|備註|數字|資訊|地址|價格)")
_MOVED_INTO_RE = re.compile(
    r"改到|填到|填進|填入|放到|放進|移到|移過去|貼到|貼進|打到|打進|轉到|帶入|帶到|調到|寫到|寫進|抄到|轉成文字")


def wants_image(text: str) -> bool:
    t = (text or "").lower()
    if _WHAT_A_PICTURE_SAYS_RE.search(t) and _MOVED_INTO_RE.search(t):
        return False
    if _FILE_WORK_ON_PICTURES_RE.search(t) and not _CREATION_CUE_RE.search(t):
        return False
    t = _PICTURES_FOLDER_RE.sub("", t)
    if is_screenshot_request(t) or wants_image_edit(t):
        return False
    from app.agent import media_intent

    if media_intent.is_video_request(t) or _PART_OF_ANOTHER_DELIVERABLE_RE.search(t):
        return False
    if _NOT_A_PICTURE_RE.search(t) or _COVER_OF_A_MADE_FILM_RE.search(t):
        return False
    if _ABOUT_THE_ENGINE_RE.search(t) and not _CREATION_CUE_RE.search(t):
        return False
    return any(k in t for k in _IMAGE_WORDS)


def create_social_image(task_id: str, *, topic: str = "", label: str = "AI\u6e2c\u8a66\u4e2d",
                        sources: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Produce a social draft image artifact.

    Prefers a real AI image-generation backend (gpt-image); falls back to the
    deterministic local renderer when there is no API key, no network, or the
    generation fails \u2014 a draft image is never blocked (honest degradation). The
    returned dict shape (artifact_id / name / mime_type / prompt / local_path) is
    the stable contract the publish pipeline depends on and MUST NOT change."""
    title = _title_for(topic)
    subtitle = _subtitle_from_sources(sources or [])

    png, source = _ai_png(topic), "ai"
    if png is None:
        png, source = _render_png(title=title, subtitle=subtitle, label=label), "local_fallback"
    png = _composite_sticker(png, topic=topic)

    art = artifact_service.create_from_bytes(
        task_id,
        _safe_name(topic or "social-post") + ".png",
        png,
        type=model.IMAGE,
        mime_type="image/png",
    )
    if source == "ai":
        prompt = (f"{label}: {title}. AI \u751f\u6210\u793e\u7fa4\u914d\u5716"
                  f"\uff08\u73fe\u4ee3\u4e7e\u6de8\u3001\u53f0\u7063\u793e\u7fa4\u8cbc\u6587\u3001\u7121\u6d6e\u6c34\u5370\uff09")
    else:
        prompt = (f"{label}: {title}. \u53f0\u7063\u793e\u7fa4\u8cbc\u6587\u914d\u5716\uff0c"
                  f"\u73fe\u4ee3\u4e7e\u6de8\u98a8\u683c\uff08\u672c\u6a5f\u9000\u8def\u7e6a\u88fd\uff09")
    return {
        "artifact_id": art.artifact_id,
        "name": art.name,
        "mime_type": art.mime_type,
        "prompt": prompt,
        "local_path": art.local_path,
    }


def _ai_png(topic: str) -> bytes | None:
    """Try the real AI image backend; None on no-key/offline/failure (honest)."""
    try:
        from app.agent.providers import image_gen

        if not image_gen.available():
            return None
        return image_gen.generate_png(topic)
    except Exception:  # noqa: BLE001
        return None


def _sticker_enabled() -> bool:
    # 預設關閉:使用者不要圖上那個品牌小圖示(綠色房子)。要的人可設 SOCIAL_STICKER_ENABLED=true。
    return os.environ.get("SOCIAL_STICKER_ENABLED", "false").strip().lower() in (
        "1", "true", "yes", "on")


def _sticker_path_for(topic: str) -> Path | None:
    """Pick a theme sticker, defaulting when there's no themed one. Missing file
    -> None (caller silently skips)."""
    try:
        from app.agent.providers import image_gen

        theme = image_gen.classify_theme(topic)
    except Exception:  # noqa: BLE001
        theme = "general"
    for name in (f"{theme}.png", "default.png"):
        p = _STICKER_DIR / name
        if p.exists():
            return p
    return None


def _composite_sticker(base_png: bytes, *, topic: str = "") -> bytes:
    """Composite a transparent-background brand sticker onto the bottom-right
    corner (~20% of the short edge, with a margin). Controlled by
    SOCIAL_STICKER_ENABLED (default on). Any problem — disabled, missing sticker,
    composite error — silently returns the original image so a task never fails."""
    if not _sticker_enabled():
        return base_png
    sticker_path = _sticker_path_for(topic)
    if sticker_path is None:
        return base_png
    try:
        from PIL import Image

        base = Image.open(io.BytesIO(base_png)).convert("RGBA")
        sticker = Image.open(sticker_path).convert("RGBA")
        short_edge = min(base.width, base.height)
        target = max(1, int(short_edge * 0.20))  # ~18-22% of the short edge
        ratio = target / max(sticker.width, sticker.height)
        new_size = (max(1, int(sticker.width * ratio)), max(1, int(sticker.height * ratio)))
        sticker = sticker.resize(new_size, Image.LANCZOS)
        margin = max(8, int(short_edge * 0.04))
        x = base.width - sticker.width - margin
        y = base.height - sticker.height - margin
        base.alpha_composite(sticker, (max(0, x), max(0, y)))
        out = io.BytesIO()
        base.convert("RGB").save(out, format="PNG", optimize=True)
        return out.getvalue()
    except Exception:  # noqa: BLE001
        return base_png


def _title_for(topic: str) -> str:
    topic = (topic or "").strip()
    if "\u623f\u5730\u7522" in topic or "\u623f\u5e02" in topic:
        return "\u623f\u5e02\u8da8\u52e2\u89c0\u5bdf"
    return (topic or "\u793e\u7fa4\u8cbc\u6587").strip()[:18]


def _subtitle_from_sources(items: list[dict[str, Any]]) -> str:
    for item in items:
        title = str(item.get("title") or "").strip()
        if title:
            return title.split(" - ")[0][:36]
    return "\u6700\u65b0\u8cc7\u8a0a\u6574\u7406\u8207\u5fc3\u5f97\u5206\u4eab"


def _safe_name(value: str) -> str:
    keep = "".join(ch for ch in (value or "") if ch.isalnum() or ch in ("-", "_"))
    return (keep or "social-post-image")[:40]


def _font(size: int, *, bold: bool = False):
    try:
        from PIL import ImageFont

        candidates = [
            r"C:\Windows\Fonts\msjhbd.ttc" if bold else r"C:\Windows\Fonts\msjh.ttc",
            r"C:\Windows\Fonts\NotoSansTC-Regular.otf",
            r"C:\Windows\Fonts\arial.ttf",
        ]
        for path in candidates:
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:  # noqa: BLE001
                continue
        return ImageFont.load_default()
    except Exception:  # noqa: BLE001
        return None


def _wrap_text(text: str, width: int) -> list[str]:
    wrapped: list[str] = []
    for line in textwrap.wrap(text or "", width=width):
        wrapped.append(line)
    return wrapped[:3] or [""]


def _render_png(*, title: str, subtitle: str, label: str) -> bytes:
    from PIL import Image, ImageDraw

    w, h = 1200, 630
    img = Image.new("RGB", (w, h), "#f7fbff")
    draw = ImageDraw.Draw(img)

    for y in range(h):
        r = 247 - int(y * 8 / h)
        g = 251 - int(y * 18 / h)
        b = 255 - int(y * 30 / h)
        draw.line([(0, y), (w, y)], fill=(r, g, b))

    draw.rounded_rectangle((58, 58, 330, 128), radius=35, fill="#2563eb")
    draw.text((92, 75), label[:12], font=_font(34, bold=True), fill="#ffffff")

    draw.text((58, 215), title, font=_font(76, bold=True), fill="#172033")
    y = 355
    for line in _wrap_text(subtitle, 20):
        draw.text((62, y), line, font=_font(30), fill="#536072")
        y += 44

    # Simple skyline/house visual.
    draw.rounded_rectangle((650, 390, 1060, 552), radius=14, fill="#dfe8ef")
    draw.rounded_rectangle((690, 270, 810, 552), radius=8, fill="#8fb7d8")
    draw.rounded_rectangle((835, 200, 980, 552), radius=8, fill="#6fa2c8")
    draw.rounded_rectangle((1005, 320, 1110, 552), radius=8, fill="#9ac3b3")
    draw.line((625, 552, 1135, 552), fill="#415060", width=14)
    draw.polygon([(680, 395), (770, 318), (860, 395)], fill="#2f4157")
    draw.polygon([(702, 398), (770, 340), (838, 398), (838, 552), (702, 552)], fill="#f5b85c")
    draw.rounded_rectangle((750, 465, 795, 552), radius=6, fill="#2f4157")

    draw.text((60, 578), "Xiaoyan AI Angel draft visual", font=_font(22), fill="#58677a")

    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()
