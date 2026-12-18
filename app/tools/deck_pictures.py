"""Pictures for a deck, drawn from what the model says each should show.

Owner, 2026-11-15, on three decks made one after another: 「還是很醜 很敷衍 背景很單調…大部分
還是文字」 - twenty pages and not one picture on any of them. The model can write what a
picture should show; drawing it is this module's job:

* `design.cover.picture` - the cover's picture;
* a slide's `picture` - for a chapter page (the picture behind it), a `picture` slide (the
  picture has half the page) or a `bullets` slide (an illustration beside the points).

At most `MAX_PICTURES` a deck, drawn at the same time, each kept on disk by what was asked
for (a deck made again with the same words draws nothing twice). Pictures never carry
words - an image model garbles Chinese - and all of one deck share the style the model
wrote in `design.picture_style`. A picture that cannot be drawn is left out and said;
the page then has its background art instead.
"""
from __future__ import annotations

import hashlib
import io
import logging
from concurrent import futures
from pathlib import Path
from typing import Optional

from app import paths

logger = logging.getLogger(__name__)

MAX_PICTURES = 4
KEEP_FILES = 80
DRAW_TIMEOUT_S = 110.0
TAKES_A_PICTURE = ("section", "picture", "bullets", "")
# (Asked for 「a cover about the property market」 the model drew a poster of charts covered
# in pseudo-numbers: a picture is a scene, and the deck draws its own charts.)
_NO_WORDS = ("畫的是情境（場景、建築、人物、物件），不是圖表、表格、文件、海報或螢幕畫面；畫面乾淨、構圖簡潔、留白足夠，"
             "適合放在簡報上；畫面裡不要有任何文字、字母、數字、標誌或浮水印。")


def _folder() -> Path:
    return paths.DATA_ROOT / "deck_pictures"


def _generate(prompt: str, aspect: str, free: bool) -> dict:
    from app.agent.providers import image_gen

    return image_gen.generate(prompt, aspect=aspect, free=free, timeout=DRAW_TIMEOUT_S)


def _one(prompt: str, aspect: str, free: bool) -> tuple:
    """(path, "") for a picture drawn or already on disk; ("", why) when it could not be."""
    name = hashlib.sha1(f"{aspect}|{prompt}".encode("utf-8")).hexdigest()[:20] + ".jpg"
    target = _folder() / name
    if target.is_file() and target.stat().st_size > 2000:
        return str(target), ""
    try:
        got = _generate(prompt, aspect, free)
        if not got.get("ok") or not got.get("png"):
            return "", str(got.get("error") or "not_drawn")[:120]
        from PIL import Image

        img = Image.open(io.BytesIO(bytes(got["png"]))).convert("RGB")
        img.thumbnail((1920, 1920))
        target.parent.mkdir(parents=True, exist_ok=True)
        img.save(target, "JPEG", quality=88)
        return str(target), ""
    except Exception as e:  # noqa: BLE001 - a picture is never worth a failed deck
        logger.info("deck picture not drawn: %s", type(e).__name__)
        return "", type(e).__name__


def _prune() -> None:
    try:
        files = sorted(_folder().glob("*.jpg"), key=lambda f: f.stat().st_mtime, reverse=True)
        for old in files[KEEP_FILES:]:
            old.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


def _is_picture(path) -> bool:
    try:
        f = Path(str(path or ""))
        return bool(str(path or "").strip()) and f.is_file()
    except Exception:  # noqa: BLE001
        return False


_NO_PICTURE = ("none", "no", "無", "不要", "不用")


def wanted(design, slides: list, cover_split: bool = False, title: str = "") -> list:
    """What is to be drawn, the cover first: [{"at": "cover" | slide index, "prompt",
    "aspect"}], at most MAX_PICTURES. A slide that already has a picture file is left.

    The cover and up to two chapter pages get a picture even when the model wrote none -
    asked for a deck in the owner's own words it looked data up, found the logo, drew a
    chart and still described no picture (live, 2026-11-15): what the picture is OF is
    then the deck's own title and the idea the model wrote for its look. `picture` =
    「none」 leaves a page without one; `design.pictures` = 「none」 leaves the deck without."""
    out = []
    d = design if isinstance(design, dict) else {}
    if str(d.get("pictures") or "").strip().lower() in _NO_PICTURE:
        return out
    cover = d.get("cover") if isinstance(d.get("cover"), dict) else {}
    about = str(d.get("concept") or "").strip()
    asked = str(cover.get("picture") or "").strip()
    if not _is_picture(cover.get("image")) and asked.lower() not in _NO_PICTURE:
        prompt = asked or (f"簡報《{title}》的封面主視覺，呈現這個主題的情境" + (f"；整體感覺：{about}" if about else "")
                           if title else "")
        if prompt:
            out.append({"at": "cover", "prompt": prompt, "aspect": "3:4" if cover_split else "16:9"})
    chapters = 0
    for i, spec in enumerate(slides or []):
        if not isinstance(spec, dict) or _is_picture(spec.get("image")):
            continue
        layout = str(spec.get("layout") or "").lower()
        asked = str(spec.get("picture") or "").strip()
        if asked.lower() in _NO_PICTURE and asked:
            continue
        if not asked:
            if layout != "section" or chapters >= 2 or not str(spec.get("title") or "").strip():
                continue
            chapters += 1
            asked = f"和「{spec['title']}」這個主題有關的情境畫面" + (f"（簡報：{title}）" if title else "")
        elif layout not in TAKES_A_PICTURE:
            continue
        out.append({"at": i, "prompt": asked,
                    "aspect": "16:9" if layout == "section" else "1:1" if layout == "picture" else "3:4"})
    return out[:MAX_PICTURES]


def draw(design, slides: list, cover_split: bool = False, report=None, title: str = "") -> tuple:
    """(design, slides, info) with every drawn picture's file put where the engine reads
    it (`cover.image`, a slide's `image`); info = {"asked", "drawn", "failed": [why…],
    "left_out": how many prompts were over the limit}."""
    jobs = wanted(design, slides, cover_split, title)
    over = max(0, sum(1 for s in slides or [] if isinstance(s, dict) and str(s.get("picture") or "").strip()
                      and str(s.get("picture")).strip().lower() not in _NO_PICTURE
                      and not _is_picture(s.get("image"))) + (1 if any(j["at"] == "cover" for j in jobs) else 0)
               - len(jobs))
    info = {"asked": len(jobs), "drawn": 0, "failed": [], "left_out": over}
    if not jobs:
        return design, slides, info
    style = str((design or {}).get("picture_style") or "").strip() if isinstance(design, dict) else ""
    if report:
        report(f"畫簡報的插圖（{len(jobs)} 張，同時進行）")
    with futures.ThreadPoolExecutor(max_workers=len(jobs), thread_name_prefix="deck-picture") as pool:
        # Only the first may fall back to the free service (one picture per 45 s there).
        work = [pool.submit(_one, "。".join(x for x in (j["prompt"], style, _NO_WORDS) if x), j["aspect"], i == 0)
                for i, j in enumerate(jobs)]
        done = [w.result() for w in work]
    design = dict(design) if isinstance(design, dict) else {}
    slides = list(slides or [])
    for job, (path, why) in zip(jobs, done):
        if not path:
            info["failed"].append(why)
            continue
        info["drawn"] += 1
        if job["at"] == "cover":
            design["cover"] = dict(design.get("cover") or {}, image=path)
        else:
            spec = dict(slides[job["at"]], image=path)
            if not str(spec.get("layout") or "").strip() and not spec.get("chart") and not spec.get("table"):
                spec["layout"] = "picture"
            slides[job["at"]] = spec
    _prune()
    return design, slides, info


def reason(failed: list) -> str:
    """Why pictures were not drawn, in words for the reply."""
    text = " ".join(failed).lower()
    if any(w in text for w in ("quota", "429", "limit", "paid", "billing", "permission", "403", "not_callable")):
        return "這把金鑰目前不能畫圖（畫圖要可計費的金鑰，或今天的額度用完了）"
    if "key" in text or "missing" in text:
        return "沒有可以畫圖的金鑰"
    if "timeout" in text or "timed" in text:
        return "畫圖等太久沒有回應"
    return "畫圖這次沒有成功"


def picture_file(path: Optional[str]) -> bool:
    return _is_picture(path)
