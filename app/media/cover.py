"""A cover for a finished video: the picture a platform shows before anyone presses play.

Taken from the footage (or the film's own pictures), never from the finished film -
its frames carry subtitles and stickers half-way through an animation. Several
moments are looked at and the clearest one wins: sharp, properly exposed, and with
a face when there is one (a face makes people stop scrolling). It is cut to the
film's shape around that face, and the title is set where the picture is calm
(app/media/design.py, the same decisions the film's own words use) - not a fixed
band at the bottom of every cover.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional



def frames_of(path: Path, n: int = 8) -> list:
    """n full-size pictures spread across a video, away from its first and last moments
    (a fade in or out is not a cover)."""
    import av

    out = []
    try:
        with av.open(str(path)) as box:
            video = next(s for s in box.streams if s.type == "video")
            duration = float(box.duration) / 1_000_000 if box.duration else 0.0
            if duration <= 0:
                return out
            for i in range(n):
                t = duration * (0.08 + 0.84 * (i + 0.5) / n)
                box.seek(int(t * 1_000_000))
                for frame in box.decode(video):
                    out.append(frame.to_image())
                    break
    except Exception:  # noqa: BLE001 - footage we cannot read gives no cover candidates
        pass
    return out


def clearness(img) -> float:
    """Sharp and properly exposed scores high; blur, black and blown-out score low."""
    import cv2
    import numpy as np

    small = img.convert("L")
    small.thumbnail((320, 320))
    g = np.asarray(small, dtype=np.uint8)
    sharp = float(cv2.Laplacian(g, cv2.CV_64F).var())
    mean = float(g.mean())
    exposure = max(0.15, 1.0 - abs(mean - 125.0) / 125.0)
    return min(1.0, sharp / 600.0) * exposure


def ranked(images: list, faces: Optional[list] = None) -> list:
    """Frame indexes, best cover picture first (see `pick`)."""
    return sorted(range(len(images)), key=lambda k: -_score(images[k], (faces or [])[k]
                                                                if faces and k < len(faces) else []))


def _score(img, found) -> float:
    score = clearness(img)
    if found:
        biggest = max(w * h for _x, _y, w, h in found)
        score = score * 1.4 + min(0.6, biggest * 8)
    return score


def pick(images: list, faces: Optional[list] = None) -> int:
    """Index of the best cover picture. A clearly visible face is worth more than a
    little extra sharpness."""
    best, best_score = 0, -1.0
    for k, img in enumerate(images):
        score = clearness(img)
        found = (faces or [])[k] if faces and k < len(faces) else []
        if found:
            biggest = max(w * h for _x, _y, w, h in found)
            score = score * 1.4 + min(0.6, biggest * 8)
        if score > best_score:
            best, best_score = k, score
    return best


def framed(img, aspect: str, faces=()):
    """The picture cut to the film's shape, around the face when there is one."""
    from app.media import aspects

    want = aspects.value(aspect)
    if not want:
        return img
    w, h = img.size
    if max(w / h / want, want / (w / h)) >= 1.6 and (w < h) != (want < 1):
        # A tall picture for a wide cover (or the reverse): cutting it kept one big face
        # without the top of the head. The whole picture over a blurred, darker copy.
        from PIL import ImageEnhance, ImageFilter

        cw, ch = (int(h * want), h) if want >= 1 else (w, int(w / want))
        back = img.resize((cw, int(cw * h / w)) if want >= 1 else (int(ch * w / h), ch))
        left, top = (back.width - cw) // 2, (back.height - ch) // 2
        back = back.crop((left, top, left + cw, top + ch)).filter(ImageFilter.GaussianBlur(28))
        back = ImageEnhance.Brightness(back).enhance(0.6)
        scale = min(cw / w, ch / h)
        front = img.resize((max(1, int(w * scale)), max(1, int(h * scale))))
        back.paste(front, ((cw - front.width) // 2, (ch - front.height) // 2))
        return back
    cx, cy = 0.5, 0.5
    if faces:
        x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])
        cx, cy = x + fw / 2, y + fh / 2
    if w / h > want:
        cw = int(h * want)
        left = int(min(max(0, cx * w - cw / 2), w - cw))
        return img.crop((left, 0, left + cw, h))
    ch = int(w / want)
    top = int(min(max(0, cy * h - ch * 0.4), h - ch))
    return img.crop((0, top, w, top + ch))


_THUMB_LOOKS = ("variety", "sticker", "extrude", "outline", "gradient")


def cover_lines(title: str, title_break: int = 0) -> tuple[str, int]:
    """(the title as it is shown, where its second line starts or 0). A cover is read
    at thumbnail size, so anything past six characters goes on two lines - at the
    writer's break, else between whole words, else not at all - and half-width marks
    become the full-width ones Chinese is set with (「呢?」 looked like a typo)."""
    from app.media import video_editor as ve

    text = (title or "").strip().replace("?", "？").replace("!", "！")
    # The writer's own break mark (「第一次買房／最容易踩的三個坑」): the line breaks there
    # and the mark is not drawn. Callers that pass the title as written - a production's
    # cover - printed 「第一次買房／最」 over 「容易踩的三個坑」 (2026-10-27).
    head, mark, tail = text.partition("／")
    if mark and not title_break and head.strip() and tail.strip():
        text = head.strip() + tail.replace("／", "").strip()
        title_break = len(head.strip())
    text = text.replace("／", "")
    if 0 < title_break < len(text):
        return text[:title_break] + "\n" + text[title_break:], title_break
    cut = (ve._title_break(text) or _asked_break(text) or _loose_break(text)) if len(text) >= 6 else 0
    if cut:
        return text[:cut] + "\n" + text[cut:], cut
    return text, 0


_NEVER_STARTS = "的了呢嗎吧啊呀喔哦啦嘛？！，。、"
_BREAKS: dict = {}


def _asked_break(text: str) -> int:
    """Where a reader would break the title, asked of the language model once (Windows'
    word breaker cuts many titles into single characters: 「這家牛肉｜麵超好吃」). The
    answer is used only when it is the same characters with one 「／」, neither line
    under two characters and the second not starting with a particle; 0 otherwise."""
    if text in _BREAKS:
        return _BREAKS[text]
    cut = 0
    try:
        import json

        from app.agent import model_router
        from app.agent.providers.gemini import generate_once
        from app.security import keystore

        key = keystore.get_api_key("gemini")
        if key:
            prompt = ("把這個短影音封面標題分成上下兩行，在換行處插入一個「／」。"
                      "斷在讀者自然停頓、詞語完整的地方，兩行長度接近；一個字都不能改、不能增減。"
                      f"只回傳加了「／」的標題。標題：{text}")
            body = json.dumps({"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                               "generationConfig": {"temperature": 0}}).encode("utf-8")
            data = generate_once(model_router.select_model("gemini", model_router.FAST), body, key, timeout=20)
            cand = (data.get("candidates") or [{}])[0]
            got = "".join(p.get("text", "") for p in ((cand.get("content") or {}).get("parts") or [])).strip()
            head, sep, tail = got.replace("/", "／").partition("／")
            if (sep and head + tail == text and len(head) >= 2 and len(tail) >= 2
                    and tail[0] not in _NEVER_STARTS):
                cut = len(head)
    except Exception:  # noqa: BLE001 - the local rule decides instead; not remembered,
        return 0       # a free key's busy minute is not this title's answer
    if len(_BREAKS) > 256:
        _BREAKS.clear()
    _BREAKS[text] = cut
    return cut


def _loose_break(text: str) -> int:
    """A break between words for a cover when the strict rule finds none (Windows'
    breaker cut 「名字要買誰的名字呢」 into single characters): neither line under a third,
    never a line starting with a particle or a mark, nearest the middle."""
    from app.media import zh_words

    edges = sorted({0, len(text)} | set(zh_words.boundaries(text) or ()))
    best, best_cost = 0, 1e9
    for i, c in enumerate(edges[1:-1], start=1):
        if not len(text) / 3 <= c <= len(text) * 2 / 3 or text[c] in _NEVER_STARTS:
            continue
        # A one-character word beside the break is often half of a longer one the
        # breaker split (女僕|裝, 必|看): such a break costs more than being off-centre.
        cost = (abs(c - len(text) / 2) + 2.0 * (c - edges[i - 1] < 2)
                + 2.0 * (edges[i + 1] - c < 2))
        if cost < best_cost:
            best, best_cost = c, cost
    return best


def _title_layer(pic, title: str, where: str, accent: str, look: str, title_break: int,
                 scale: float = 1.0):
    """(RGBA array, ink box) of the cover's title, designed to be read small: heavy type
    always (the film may use a light face; at thumbnail size it reads as nothing -
    owner: 「封面設計有點醜」), two lines when long, the second line in a highlight colour
    so the title has a first and a second beat, as big as the cover allows, in the film's
    letter look (a soft glow or neon becomes the plain heavy edge), nothing behind it."""
    from app.media import video_editor as ve

    shown, cut = cover_lines(title, title_break)
    style = look if look in _THUMB_LOOKS else "outline"
    mark = (cut, len(shown) - 1) if cut else None
    layer, ink, _yuv = ve._text_layer(shown, pic.width, pic.height, where, "hook", "white", False, mark, None,
                                      scale, "yellow", "粗黑", style, accent or "", "center")
    return layer, ink


def _on_heads(ink, size: tuple, heads: list) -> float:
    """Share of the title's box that lies over anyone's head."""
    if not ink:
        return 0.0
    w, h = size
    top, bottom, left, right = ink[0] / h, ink[1] / h, ink[2] / w, ink[3] / w
    area = max(1e-6, (bottom - top) * (right - left))
    over = 0.0
    for x, y, fw, fh in heads:
        over += max(0.0, min(right, x + fw) - max(left, x)) * max(0.0, min(bottom, y + fh) - max(top, y))
    return over / area


_SIGHT: dict = {}


def heads_by_sight(pic) -> list:
    """Every person's head (hair included) as (x, y, w, h) fractions, seen by the vision
    model once per cover. Windows' face detector misses turned, tilted and partly hidden
    faces - on a party frame it found one small face in a crowd of five, and the title
    went over the face of the woman in front. [] when there is no key or no answer."""
    import hashlib
    import io

    small = pic.copy()
    small.thumbnail((768, 768))
    buf = io.BytesIO()
    small.convert("RGB").save(buf, "JPEG", quality=85)
    data = buf.getvalue()
    key_ = hashlib.sha1(data).hexdigest()
    if key_ in _SIGHT:
        return _SIGHT[key_]
    heads: list = []
    try:
        import base64
        import json
        import re

        from app.agent import model_router
        from app.agent.providers.gemini import generate_once
        from app.security import keystore

        key = keystore.get_api_key("gemini")
        if key:
            prompt = ("找出這張照片裡每一個人的頭部（包含頭髮、側臉、被遮住一半的也算）。"
                      "每個頭回一個 box_2d：[ymin, xmin, ymax, xmax]，0 到 1000 的比例。"
                      "只回 JSON：{\"heads\":[{\"box_2d\":[ymin,xmin,ymax,xmax]}]}，"
                      "沒有人就回 {\"heads\":[]}。")
            parts = [{"text": prompt},
                     {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(data).decode("ascii")}}]
            body = json.dumps({"contents": [{"role": "user", "parts": parts}],
                               "generationConfig": {"responseMimeType": "application/json",
                                                    "temperature": 0}}).encode("utf-8")
            got = generate_once(model_router.select_model("gemini", model_router.VISION), body, key, timeout=30)
            cand = (got.get("candidates") or [{}])[0]
            text = "".join(p_.get("text", "") for p_ in ((cand.get("content") or {}).get("parts") or []))
            m = re.search(r"\{.*\}", text, re.DOTALL)
            for box in (json.loads(m.group(0) if m else text).get("heads") or [])[:12]:
                # Gemini's own detection format, box_2d = [ymin, xmin, ymax, xmax] on
                # 0-1000: asked for [x1, y1, x2, y2] (even with named fields) it still
                # answered y first, and every head landed beside the real one.
                b2 = box.get("box_2d") if isinstance(box, dict) else None
                if isinstance(b2, (list, tuple)) and len(b2) == 4:
                    y1, x1, y2, x2 = (max(0.0, min(1000.0, float(v))) / 1000.0 for v in b2)
                    if x2 > x1 and y2 > y1:
                        heads.append((x1, y1, x2 - x1, y2 - y1))
    except Exception:  # noqa: BLE001 - the detector's faces still decide; a failed
        return []      # look is not remembered as 「nobody here」
    if len(_SIGHT) > 64:
        _SIGHT.clear()
    _SIGHT[key_] = heads
    return heads


def _place_title(pic, title: str, accent: str, look: str, title_break: int, faces: list):
    """The title where it covers no one's head: the calmest band first, then the others,
    then the calm band a size smaller; failing all, wherever it covers least. A face
    box stops at the eyebrows, so heads are the faces grown upward - the title had sat
    on a speaker's hair and on the face of someone behind the dancer."""
    import numpy as np
    from PIL import Image

    from app.media import design, storyboard

    seen = heads_by_sight(pic)
    heads = storyboard._heads(faces) + seen
    # Without the vision model's heads, what the picture is about counts too, at half
    # the weight of a head (the detector alone misses turned faces).
    subject = None if seen else design.subject_box(pic)
    calm = design.calm_position(pic, faces=faces)
    tries = [(calm, 1.0)] + [(b, 1.0) for b in ("top", "bottom", "center") if b != calm] \
        + [(calm, 0.8), ("top", 0.8), ("bottom", 0.8), ("top", 0.65)]
    best = None
    for where, scale in tries:
        layer, ink = _title_layer(pic, title, where, accent, look, title_break, scale)
        over = _on_heads(ink, pic.size, heads) + (0.5 * _on_heads(ink, pic.size, [subject]) if subject else 0.0)
        if best is None or over < best[0] - 1e-6:
            best = (over, where, layer)
        if over <= 0.02:
            break
    over, where, layer = best
    out = pic.convert("RGBA")
    out.alpha_composite(Image.fromarray(np.asarray(layer)))
    return out.convert("RGB"), where, over


def make(sources: list, out_png: Path, *, title: str = "", aspect: str = "9:16", accent: str = "",
         font: str = "粗黑", long_side: int = 1920, look: str = "", title_break: int = 0) -> Optional[dict]:
    """Write the cover. `sources` are video paths and/or pictures (PIL images or
    picture paths). Returns {"path", "width", "height", "face", "title_position"}, or
    None when there was nothing to make it from."""
    from PIL import Image

    from app.media import design

    images = []
    for s in sources:
        if hasattr(s, "size"):
            images.append(s.convert("RGB"))
            continue
        p = Path(s)
        if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
            try:
                with Image.open(p) as im:
                    images.append(im.convert("RGB").copy())
            except OSError:
                continue
        else:
            images += frames_of(p, 8 if len(sources) == 1 else 3)
    if not images:
        return None
    faces = design.faces_in_many(images)
    order = ranked(images, faces)
    where, best = "bottom", None
    # The title chooses the frame too: on a crowded party frame every band covered
    # someone's head, so the next-clearest frames are tried (three at most) and the
    # first one the title fits on without covering anyone is kept.
    for k in order[:3 if title else 1]:
        found = faces[k] if k < len(faces) else []
        pic = framed(images[k], aspect, found)
        scale = long_side / max(pic.size)
        if scale < 1.0:
            pic = pic.resize((max(2, int(pic.width * scale)), max(2, int(pic.height * scale))), Image.LANCZOS)
        if not title:
            best = (0.0, pic, where, found)
            break
        # The faces again, on the cut picture, so the title never lands on one.
        done, spot, over = _place_title(pic, title, accent, look, title_break, design.faces_in(pic))
        if best is None or over <= 0.02:
            # A weaker frame wins only when the title fits it cleanly; otherwise the
            # clearest frame keeps the place that covers least.
            best = (over, done, spot, found)
        if over <= 0.02:
            break
    _over, pic, where, found = best
    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    pic.save(out_png, "PNG")
    with Image.open(out_png) as check:                  # read back: a cover that is really there
        width, height = check.size
    return {"path": str(out_png), "width": width, "height": height, "face": bool(found),
            "title_position": where if title else ""}


def _alike(a, b) -> bool:
    """Two frames that would make the same cover (one moment, a second apart)."""
    import numpy as np

    sa, sb = a.convert("L").resize((48, 48)), b.convert("L").resize((48, 48))
    return float(np.abs(np.asarray(sa, dtype=np.float32) - np.asarray(sb, dtype=np.float32)).mean()) < 14.0


def make_options(sources: list, out_png: Path, *, count: int = 3, titles: Optional[list] = None,
                 title: str = "", aspect: str = "9:16", accent: str = "", font: str = "粗黑",
                 long_side: int = 1920, look: str = "", title_break: int = 0) -> list[dict]:
    """Up to `count` different covers to choose from (a cover is what makes people press
    play, and one guess is a guess). Each is a different moment - near-identical frames
    are skipped - and wears a different lettering; `titles` gives each its own wording
    (else they share `title`). Files are <stem>1.png, <stem>2.png…, each read back.
    Returns [{"path", "width", "height", "face", "title", "look"}]."""
    from PIL import Image

    from app.media import design

    count = max(1, min(3, int(count or 1)))
    images = []
    for s in sources:
        if hasattr(s, "size"):
            images.append(s.convert("RGB"))
            continue
        p = Path(s)
        if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
            try:
                with Image.open(p) as im:
                    images.append(im.convert("RGB").copy())
            except OSError:
                continue
        else:
            images += frames_of(p, 12 if len(sources) == 1 else 5)
    if not images:
        return []
    faces = design.faces_in_many(images)
    chosen: list[int] = []
    for k in ranked(images, faces):
        if all(not _alike(images[k], images[c]) for c in chosen):
            chosen.append(k)
        if len(chosen) == count:
            break
    wordings = [str(t).strip() for t in (titles or []) if str(t).strip()]
    looks = [look] if look in _THUMB_LOOKS else []
    looks += [l for l in _THUMB_LOOKS if l not in looks]
    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    made = []
    for i, k in enumerate(chosen):
        found = faces[k] if k < len(faces) else []
        pic = framed(images[k], aspect, found)
        scale = long_side / max(pic.size)
        if scale < 1.0:
            pic = pic.resize((max(2, int(pic.width * scale)), max(2, int(pic.height * scale))), Image.LANCZOS)
        words = wordings[i] if i < len(wordings) else (wordings[0] if wordings else title)
        style = looks[i % len(looks)]
        if words:
            pic, _spot, _over = _place_title(pic, words, accent, style,
                                             title_break if words == title else 0, design.faces_in(pic))
        target = out_png.with_name(f"{out_png.stem}{i + 1}.png")
        pic.save(target, "PNG")
        with Image.open(target) as check:
            width, height = check.size
        made.append({"path": str(target), "width": width, "height": height, "face": bool(found),
                     "title": words, "look": style})
    return made
