"""Motion graphics placed on what is said: illustrations, cut-aways, callouts, lists,
counters, emoji - the dressing of high-view short videos.

「我要小言剪的就是那種影片：有動畫、有插圖、有效果、有轉場，不是簡單的特效來敷衍」.
What those videos share (creator write-ups; most are vendors, so rules of thumb, not
research): show the thing when it is mentioned (a cut-away or a picture popping in),
something new on screen every couple of seconds, one big line of text for the point,
sound tied to each movement, and never one fixed template.

The model writes the storyboard after reading the transcript - it knows what each
sentence means. Each beat is anchored to the WORDS it belongs to (`at`: a quote from
the transcript), not a second count: a cut that removes pauses moves every moment,
and the words carry their own film time. Beats:

  illustration  an AI-drawn picture cut out as a sticker (white rim, soft shadow)
                that pops in beside the speaker, never over the face
  emoji         an emoji that pops in by the subtitle
  broll         a full-screen cut-away (AI picture or the owner's photo/video) with a
                slow push, faded in and out
  callout       one big line slammed in (impact sound) - the point of the moment
  list          points that build up one by one (tick on each)
  counter       a number that counts up to its value (ding when it lands)

prepare() draws the pictures (in parallel, before the edit); place() turns beats into
the editor's stickers / overlays / captions / sound events on the film's clock.
"""

from __future__ import annotations

import hashlib
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Optional

KINDS = ("illustration", "emoji", "broll", "callout", "list", "counter",
         # Animated info cards in HTML / CSS (app/media/html_cards.py, 2026-11-10).
         "steps", "compare", "quote", "stat", "chapter")
_CARD_KINDS = ("steps", "compare", "quote", "stat", "chapter")
_CARD_SECONDS = {"steps": 4.2, "compare": 3.4, "quote": 3.6, "stat": 2.8, "chapter": 2.4}
_CARD_SOUND = {"steps": "pop", "compare": "swish", "quote": "pop", "stat": "ding", "chapter": "swish"}
# Seconds until a card's own animation has brought everything in (it can be read from then).
_CARD_READY = {"steps": 1.6, "compare": 1.0, "quote": 1.2, "stat": 1.1, "chapter": 0.9}
_BOARD_TEXT = ("callout", "list", "counter") + _CARD_KINDS
_SUBTITLES_FROM = 0.64                  # the top of the highest subtitle band (「lower」)
_MIN_READ = 1.0                         # a board text stays this long once it is all there
_MAX_WAIT = 1.5                         # the next one waits no longer than this for it
_STICKER_STYLE = ("flat vector sticker illustration, bold clean shapes, vibrant colours, one subject, "
                  "centered, on a plain solid flat light grey background, no text, no letters, no frame")
_BROLL_STYLE = "photorealistic, cinematic, natural light, no text, no letters, no watermark"
_EMOJI_WORDS = re.compile(r"\b(?:emoji|emoticon|icon|3d render|3d)\b|表情符號|表情貼|圖示", re.IGNORECASE)


def _not_an_emoji(prompt: str) -> str:
    """An illustration asked for as 「broken heart emoji 3D」 came out as an emoji
    (owner: no emoji on screen). The words that ask for an emoji / icon look go; the
    sticker style says what it should look like."""
    out = re.sub(r"\s{2,}", " ", _EMOJI_WORDS.sub(" ", prompt)).strip(" ,.")
    return out or prompt

# Emoji for words a speaker often says, used when no storyboard names one.
EMOJI_FOR = {"錢": "💰", "賺": "💰", "免費": "🆓", "重點": "❗", "注意": "⚠️", "千萬": "⚠️", "時間": "⏰",
             "電腦": "💻", "手機": "📱", "吃": "😋", "好吃": "😋", "愛": "❤️", "喜歡": "❤️", "第一": "🥇",
             "快": "⚡", "速度": "⚡", "秘訣": "🔑", "方法": "💡", "想法": "💡", "成功": "🏆", "失敗": "💥",
             "笑": "😂", "哭": "😭", "驚": "😱", "竟然": "😱", "問題": "❓", "為什麼": "🤔", "注意力": "👀",
             "看": "👀", "書": "📚", "學": "📚", "工作": "💼", "回家": "🏠", "新家": "🏠", "房子": "🏠", "旅行": "✈️", "咖啡": "☕",
             # A party, a celebration, a team: what the owner's 尾牙 film was about.
             "乾杯": "🍻", "尾牙": "🎉", "派對": "🎉", "抽獎": "🎁", "大獎": "🎁", "團隊": "🤝",
             "感謝": "🙏", "謝謝": "🙏", "新年": "🧧", "恭喜": "🎊", "生日": "🎂", "加油": "💪",
             "衝": "🚀", "嗨": "🥳", "開心": "😆", "歡樂": "🥳", "冠軍": "🏆", "美食": "😋"}


def _key(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:12]


# ── pictures ────────────────────────────────────────────────────────────────

def cut_out(png_bytes: bytes, out: Path) -> Optional[Path]:
    """A drawing on a plain background as a sticker: background removed (whatever
    flat colour the model used, sampled from the border), a white rim and a soft
    shadow added. None when the background is not plain enough to take out."""
    import io

    import cv2
    import numpy as np
    from PIL import Image

    img = np.asarray(Image.open(io.BytesIO(png_bytes)).convert("RGB")).astype(np.int16)
    h, w = img.shape[:2]
    border = np.concatenate([img[0], img[-1], img[:, 0], img[:, -1]])
    bg = np.median(border, axis=0)
    near = (np.abs(img - bg).max(axis=2) < 30).astype(np.uint8)
    n, labels = cv2.connectedComponents(near)
    edge_labels = set(np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]])))
    background = np.isin(labels, [lb for lb in edge_labels if lb != 0] or [-1]) & (near == 1)
    alpha = np.where(background, 0, 255).astype(np.uint8)
    alpha = cv2.morphologyEx(alpha, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    kept = float((alpha > 0).mean())
    if not 0.04 < kept < 0.92:
        return None                                  # nothing separated, or nothing left
    rim = max(3, int(min(h, w) * 0.025))
    outline = cv2.dilate(alpha, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * rim + 1, 2 * rim + 1)))
    shadow = cv2.GaussianBlur(outline, (0, 0), rim)
    canvas = np.zeros((h + 4 * rim, w + 4 * rim, 4), dtype=np.float32)
    o = 2 * rim
    sh = np.zeros(canvas.shape[:2], dtype=np.float32)
    sh[o + rim // 2:o + rim // 2 + h, o + rim // 2:o + rim // 2 + w] = shadow / 255.0 * 0.45
    canvas[..., 3] = sh * 255
    rim_a = np.zeros(canvas.shape[:2], dtype=np.float32)
    rim_a[o:o + h, o:o + w] = outline / 255.0
    canvas[..., :3] = canvas[..., :3] * (1 - rim_a[..., None]) + 255 * rim_a[..., None]
    canvas[..., 3] = np.maximum(canvas[..., 3], rim_a * 255)
    pic_a = np.zeros(canvas.shape[:2], dtype=np.float32)
    pic_a[o:o + h, o:o + w] = cv2.GaussianBlur(alpha, (0, 0), 0.8) / 255.0
    rgb = np.zeros(canvas.shape[:2] + (3,), dtype=np.float32)
    rgb[o:o + h, o:o + w] = img
    canvas[..., :3] = canvas[..., :3] * (1 - pic_a[..., None]) + rgb * pic_a[..., None]
    canvas[..., 3] = np.maximum(canvas[..., 3], pic_a * 255)
    ys, xs = np.nonzero(canvas[..., 3] > 8)
    canvas = canvas[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(canvas.clip(0, 255).astype(np.uint8), "RGBA").save(out)
    return out


def prepare(beats: list[dict], work: Path, aspect: str, *,
            draw: Callable[[str, str], Optional[bytes]],
            progress: Optional[Callable[[str], None]] = None,
            find: Optional[Callable[[str], Optional[Path]]] = None) -> tuple[list[dict], list[str]]:
    """Draw every picture the storyboard needs (in parallel). Returns the beats with
    an `image` path where one was made, and notes on what could not be drawn (an
    illustration that could not be drawn falls back to an emoji).

    A cut-away with `find` (「台南 牛肉湯」) is first looked for among the owner's own
    pictures and videos (`find`, app/media/video_finder.finder): their real bowl of
    soup beats a drawn one. Only when nothing of theirs matches is it drawn, from its
    `prompt` (or the words it looked for)."""
    work.mkdir(parents=True, exist_ok=True)
    notes: list[str] = []
    own = []
    for b in beats:
        if b.get("kind") != "broll" or b.get("path") or not str(b.get("find") or "").strip():
            continue
        if progress and not own:
            progress("正在你的照片和影片裡找合適的插入畫面")
        got = find(str(b["find"])) if find is not None else None
        if got is not None:
            b["path"] = str(got)
            own.append(Path(got).name)
        elif not b.get("prompt"):
            b["prompt"] = str(b["find"])
    if own:
        notes.append("插入畫面用了你自己的" + "、".join(f"「{n}」" for n in own[:4])
                     + (f"等 {len(own)} 個檔案" if len(own) > 4 else ""))
    todo = [b for b in beats if b.get("kind") in ("illustration", "broll") and not b.get("path")]

    def one(beat: dict) -> None:
        prompt = _not_an_emoji(str(beat.get("prompt") or beat.get("text") or "").strip())
        if not prompt:
            return
        if beat["kind"] == "illustration":
            target = work / f"sticker_{_key(prompt)}.png"
            if target.exists():
                beat["image"] = str(target)
                return
            png = draw(f"{prompt}. {_STICKER_STYLE}", "1:1")
            made = cut_out(png, target) if png else None
            if made is not None:
                beat["image"] = str(made)
            else:
                notes.append(f"「{prompt[:20]}」的插圖這次沒畫成，改用表情符號")
                beat["kind"], beat["emoji"] = "emoji", beat.get("emoji") or "✨"
        else:
            target = work / f"broll_{_key(prompt, aspect)}.png"
            if target.exists():
                beat["image"] = str(target)
                return
            png = draw(f"{prompt}. {_BROLL_STYLE}", aspect)
            if png:
                target.write_bytes(png)
                beat["image"] = str(target)
            else:
                notes.append(f"「{prompt[:20]}」的插入畫面這次沒畫成，略過")
                beat["kind"] = "skip"

    if todo:
        if progress:
            progress(f"正在畫 {len(todo)} 張插圖和插入畫面")
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(one, todo))
    for b in beats:
        if b.get("kind") == "broll" and b.get("path") and not b.get("image"):
            b["image"] = str(b["path"])
    return beats, notes


# ── placing on the film ─────────────────────────────────────────────────────

def time_of(quote: str, words, after: float = 0.0, *, exact: bool = False) -> Optional[float]:
    """Film time at which `quote` begins being said (None if it is not in the words).
    With `after`, the first time it is said from then on (a line repeated in a cold
    open is found where it belongs in the story). `exact` looks for the whole quote only."""
    from app.media import motion_graphics as mg

    plain = lambda t: re.sub(r"[\W_]", "", str(t or ""))  # noqa: E731
    want = plain(quote)
    if not want or not words:
        return None
    text, starts = "", []
    for s, _e, w in words:
        piece = plain(mg._DROP.sub("", str(w or "")))
        starts += [float(s)] * len(piece)
        text += piece
    def find(needle: str) -> int:
        k = text.find(needle)
        while 0 <= k and starts[k] < after:
            nxt = text.find(needle, k + 1)
            if nxt < 0:
                return k                              # only said before: that one
            k = nxt
        return k

    i = find(want)
    for n in (() if exact else range(len(want) - 1, 2, -1)):   # the model paraphrased the tail:
        if i >= 0:                                    # the longest opening it really said
            break
        i = find(want[:n])
    return starts[i] if 0 <= i < len(starts) else None


_SPOTS = ((0.25, 0.20), (0.75, 0.20), (0.25, 0.42), (0.75, 0.42), (0.5, 0.16), (0.5, 0.45))


# Where a callout / list / counter may go. 「chest」 sits just above the subtitles: in a
# talking-head close-up it is often the only band with no head in it.
_TEXT_BANDS = {"upper": (0.18, 0.38), "center": (0.40, 0.60), "chest": (0.48, 0.62)}


def _heads(faces) -> list:
    """Face boxes grown to whole heads: a detector boxes eyes to chin, and a callout
    on the forehead and hair covers the person just the same."""
    return [(x - w * 0.1, y - h * 0.6, w * 1.2, h * 1.7) for x, y, w, h in faces or []]


def _regions_by_faces(faces, extra=()) -> tuple:
    """The text regions in order of how little of anyone's head (or the picture's
    subject, `extra`) they cover."""
    heads = _heads(faces) + list(extra)

    def covered(region: str) -> float:
        a, b = _TEXT_BANDS[region]
        return sum(max(0.0, min(b, y + h) - max(a, y)) * w for _x, y, w, h in heads)
    return tuple(sorted(("upper", "center", "chest"), key=lambda r: (round(covered(r), 3), r != "upper")))


def _spot_for(size: float, faces, aspect: float, taken, bands=(), extra=()) -> tuple[float, float]:
    """Where a picture of `size` (share of the frame's width) covers no face and
    nothing else on screen: the free spot with the least face under it (`bands` are
    horizontal strips already used, such as the opening title's)."""
    best, best_cost = _SPOTS[0], 99.0
    for k, (x, y) in enumerate(_SPOTS):
        if (x, y) in taken:
            continue
        hw, hh = size / 2, size / 2 * aspect          # a square picture in frame fractions
        cost = sum(5.0 for a, b in bands if y + hh > a and y - hh < b)
        for fx_, fy_, fw, fh in _heads(faces) + list(extra):
            ox = max(0.0, min(x + hw, fx_ + fw) - max(x - hw, fx_))
            oy = max(0.0, min(y + hh, fy_ + fh) - max(y - hh, fy_))
            cost += ox * oy / max(1e-6, fw * fh)
        cost += 0.01 * k                               # earlier spots win a tie
        if cost < best_cost:
            best, best_cost = (x, y), cost
    return best


class _Board:
    """What occupies each region of the frame, and until when."""

    def __init__(self):
        self.busy: dict[str, list[tuple[float, float]]] = {}

    def free(self, region: str, a: float, b: float) -> bool:
        """Nothing is in this region then - nor in a region whose band crosses it: 「center」
        and 「chest」 share a strip of the frame, and a callout was drawn over the list
        that held the other one."""
        lo, hi = _TEXT_BANDS[region]
        for other, spans in self.busy.items():
            band = _TEXT_BANDS.get(other)
            if band is None or hi <= band[0] or lo >= band[1]:
                continue
            if any(not (b <= s or a >= e) for s, e in spans):
                return False
        return True

    def take(self, region: str, a: float, b: float) -> None:
        self.busy.setdefault(region, []).append((a, b))

    def first_free(self, regions, a: float, b: float) -> Optional[str]:
        def clear(r: str) -> bool:
            lo, hi = _TEXT_BANDS[r]
            return all(b <= s or a >= e or hi <= y0 or lo >= y1
                       for (y0, y1), (s, e) in self.busy.get("bands", []))
        return next((r for r in regions if self.free(r, a, b) and clear(r)), None)


def place(beats: list[dict], words, total: float, *, focus: Optional[tuple] = None,
          accent: str = "", font: str = "", faces=None, aspect: float = 16 / 9,
          reserved=(), skip_until: float = 0.0, subjects=(), look: str = "", heard=()) -> dict:
    """The editor's pieces for a prepared storyboard: stickers, overlays, captions,
    sound events, and what could not be placed. `look` is the film's letter look
    (text_fx): callouts, lists and counters wear it with nothing behind the words
    (owner: no background behind words) - they were set on an accent block. `heard` is
    what was heard when `words` are a script's (script_align): the model copies its quotes
    from the transcript, misheard words and all, so a quote is looked for in both."""
    from app.media import video_editor as ve
    from app.media import video_effects as fx

    out = {"stickers": [], "overlays": [], "captions": [], "sfx": [], "placed": [], "missed": [],
           "beats": []}
    board = _Board()
    text_regions = _regions_by_faces(faces)
    for band, a, b in reserved:                        # (y0, y1), start, end - e.g. the opening title
        board.busy.setdefault("bands", []).append((band, (a, b)))
    face_x = float(focus[0]) if focus else 0.5
    side = 0.27 if face_x >= 0.5 else 0.73
    cards = _render_cards([b for b in beats if b.get("kind") in _CARD_KINDS], accent, font)

    def when(quote, after: float = 0.0) -> Optional[float]:
        for said, exact in ((words, True), (heard, True), (words, False), (heard, False)):
            at = time_of(quote, said, after, exact=exact) if said else None
            if at is not None:
                return at
        return None

    # One board text at a time (owner, 2026-10-11, of lines: 「第一個文字沒有完全消失就又出現
    # 下一段」): a callout arrived over the list still up, and a second number card over the
    # first. What is up leaves when the next arrives, once it has been read; when it has
    # not, the next one waits a moment for it - or, too long a wait, goes where there is room.
    shown: list[dict] = []

    def arrive(start: float) -> float:
        up = [s for s in shown if start < s["end"]]
        if not up:
            return start
        free_at = max(s["ready"] for s in up) + _MIN_READ
        if free_at - start > _MAX_WAIT or free_at >= total - 0.8:
            return start
        begin = max(start, free_at)
        cut = begin - 0.12
        for s in up:
            for piece in s["pieces"]:
                piece.end = min(piece.end if piece.end is not None else total, cut)
            spans = board.busy.get(s["region"], [])
            if (s["start"], s["end"]) in spans:
                spans[spans.index((s["start"], s["end"]))] = (s["start"], cut)
            s["end"] = cut
        return begin

    def up_now(region: str, start: float, end: float, ready: float, pieces: list) -> None:
        board.take(region, start, end)
        shown.append({"region": region, "start": start, "end": end, "ready": ready, "pieces": pieces})

    timed = []
    for beat in beats:
        start = beat.get("start")
        start = float(start) if isinstance(start, (int, float)) else when(beat.get("at"), skip_until)
        timed.append((start if start is not None else 1e9, beat))
    for n, (start, beat) in enumerate(sorted(timed, key=lambda x: x[0])):
        kind = beat.get("kind")
        if kind not in KINDS:
            continue
        if start >= 1e9 or start >= total:
            out["missed"].append(str(beat.get("at") or kind))
            continue
        if kind in _BOARD_TEXT:
            start = arrive(start)
        dur = float(beat.get("seconds") or {"illustration": 2.2, "emoji": 1.6, "broll": 2.6, "callout": 1.8,
                                             "list": 4.0, "counter": 2.0, **_CARD_SECONDS}[kind])
        end = min(total, start + dur)
        # What the picture under this beat is about (a dish, a product) is kept clear too.
        extra = [box for box, a, b in subjects if a < end and start < b]
        text_regions = _regions_by_faces(faces, extra)
        if kind in ("illustration", "emoji") and (beat.get("image") or kind == "emoji"):
            size = float(beat.get("size") or (0.42 if kind == "illustration" else 0.2))
            taken = {spot for spot, (a, b) in board.busy.get("spots", []) if not (end <= a or start >= b)}
            bands = [band for band, (a, b) in board.busy.get("bands", []) if not (end <= a or start >= b)]
            spot = _spot_for(size, faces, aspect, taken, bands, extra) if (faces or bands or extra) else (
                (side if n % 3 != 2 else 1 - side, 0.30 if kind == "illustration" else 0.55))
            board.busy.setdefault("spots", []).append((spot, (start, end)))
            where = str(beat.get("position") or f"{spot[0]:.2f},{spot[1]:.2f}")
            if kind == "illustration":
                out["stickers"].append(fx.Sticker(image=Path(beat["image"]), start=start, end=end,
                                                  position=where, size=size, animation="pop"))
            else:
                out["stickers"].append(fx.Sticker(emoji=str(beat.get("emoji") or "✨"), start=start, end=end,
                                                  position=where, size=size, animation="pop"))
            out["sfx"].append((start, "pop"))
        elif kind in _CARD_KINDS:
            frames = cards.get(id(beat))
            if not frames:
                out["missed"].append(str(beat.get("at") or kind))
                continue
            region = board.first_free(text_regions, start, end)
            if region is None:
                out["missed"].append(str(beat.get("at") or kind))
                continue
            size = 0.88 if aspect < 1 else (0.62 if aspect < 1.5 else 0.5)
            from PIL import Image

            with Image.open(frames[-1]) as last:
                tall = last.height / max(1, last.width) * size * aspect     # card height / frame height
            band = _TEXT_BANDS.get(region, (0.40, 0.60))
            # Its lower edge stays above where subtitles sit (the 「lower」 band starts at
            # 0.64): a card taller than its band reached into them and the review moved
            # it to the top of the frame, onto the forehead.
            y = min(max((band[0] + band[1]) / 2, tall / 2 + 0.04), _SUBTITLES_FROM - 0.01 - tall / 2)
            card = fx.Sticker(start=start, end=end, position=f"0.50,{y:.3f}", size=size,
                              animation="none", frames=tuple(frames))
            out["stickers"].append(card)
            up_now(region, start, end, start + _CARD_READY[kind], [card])
            out["sfx"].append((start, _CARD_SOUND[kind]))
        elif kind == "broll" and beat.get("image"):
            out["overlays"].append(fx.Overlay(path=Path(beat["image"]), start=start, end=end, layout="full",
                                              fade=0.18, motion="in"))
            out["sfx"].append((start, "swish"))
        elif kind == "callout":
            region = board.first_free(text_regions, start, end)
            if region is None:
                out["missed"].append(str(beat.get("at") or kind))
                continue
            word = ve.Caption(str(beat.get("text") or ""), start, end, position=region,
                              size="huge", style=look or "accent", accent=accent, font=font or "粗黑",
                              anim="slam", fade=True)
            out["captions"].append(word)
            up_now(region, start, end, start + 0.3, [word])
            out["sfx"].append((start, "impact"))
        elif kind == "list":
            items = [str(x) for x in beat.get("items") or [] if str(x).strip()]
            ats = [when(q) for q in (beat.get("item_at") or [])]
            times = [t for t in ats if t is not None] if len([t for t in ats if t is not None]) == len(items) \
                else [start + i * min(1.2, (end - start) / max(1, len(items))) for i in range(len(items))]
            end = max(end, (times[-1] if times else start) + 1.5)
            region = board.first_free(text_regions, start, end)
            if region is None or not items:
                out["missed"].append(str(beat.get("at") or kind))
                continue
            rows = []
            for i, t in enumerate(times):
                so_far = "\n".join(f"● {x}" for x in items[:i + 1])
                nxt = times[i + 1] if i + 1 < len(times) else min(total, end)
                rows.append(ve.Caption(so_far, t, nxt, position=region, size="large", style=look or "box",
                                       align="left", font=font or "黑體", anim="pop" if i == 0 else ""))
                out["sfx"].append((t, "tick"))
            out["captions"] += rows
            up_now(region, start, end, times[-1] if times else start, rows)
        elif kind == "counter":
            target = float(beat.get("to") or 0)
            begin = float(beat.get("from") or 0)
            suffix = str(beat.get("suffix") or "")
            decimals = 0 if float(target).is_integer() and float(begin).is_integer() else 1
            steps = 14
            region = board.first_free(text_regions, start, end)
            if region is None:
                out["missed"].append(str(beat.get("at") or kind))
                continue
            counts = []
            for i in range(steps + 1):
                t = start + 0.9 * i / steps
                value = begin + (target - begin) * (1 - (1 - i / steps) ** 2)
                text = f"{value:,.{decimals}f}{suffix}"
                nxt = start + 0.9 * (i + 1) / steps if i < steps else end
                counts.append(ve.Caption(text, t, max(nxt, t + 0.05), position=region, size="hook",
                                         style=look or "accent", accent=accent, font=font or "粗黑"))
            out["captions"] += counts
            up_now(region, start, end, start + 0.9, counts)
            out["sfx"].append((start + 0.9, "ding"))
        else:
            out["missed"].append(str(beat.get("at") or kind))
            continue
        out["placed"].append(kind)
        # What is on screen and when, for the numbered sheet a revision points at.
        from app.media import edit_history

        out["beats"].append({"kind": kind, "what": edit_history.what_of(beat), "start": round(start, 2),
                             "src": beat.get("src"), "auto": bool(beat.get("auto"))})
    return out


def _render_cards(beats: list[dict], accent: str, font: str) -> dict:
    """{id(beat): frames} for the animated cards, drawn in parallel and kept by content
    (a re-edit does not draw them again)."""
    if not beats:
        return {}
    from app import paths
    from app.media import html_cards

    cache = paths.DATA_ROOT / "html_cards"

    def one(beat: dict):
        return id(beat), html_cards.render(beat["kind"], beat, cache, accent=accent, font=font)

    with ThreadPoolExecutor(max_workers=3) as pool:
        return dict(pool.map(one, beats))


def emoji_from_captions(captions, *, every: float = 3.0) -> list[dict]:
    """Pop-up emoji for a film without speech, from the lines the model wrote for it:
    the emoji a line carries, else one for a word it names. A party montage set to
    music had subtitles and nothing on screen ever moved but the cuts."""
    from app.media import text_draw

    beats, last = [], -99.0
    for c in sorted(captions or [], key=lambda c: float(getattr(c, "start", 0.0) or 0.0)):
        text = str(getattr(c, "text", "") or "")
        start = float(getattr(c, "start", 0.0) or 0.0) + 0.25
        if start - last < every:
            continue
        joiners = {0x200D, 0xFE0E, 0xFE0F}
        found = next((piece for piece, emoji in text_draw.runs(text)
                      if emoji and any(ord(ch) not in joiners for ch in piece)), "")
        found = found[:2] if found else next((e for w, e in EMOJI_FOR.items() if w in text), "")
        if found:
            beats.append({"kind": "emoji", "emoji": found, "start": start, "auto": True})
            last = start
    return beats


def auto_emoji(chunks, *, every: float = 4.0) -> list[dict]:
    """Emoji beats for subtitle chunks that name something in EMOJI_FOR, a few
    seconds apart (when no storyboard was written)."""
    beats, last = [], -99.0
    for c in chunks:
        for word, emoji in EMOJI_FOR.items():
            if word in c["text"] and c["start"] - last >= every:
                beats.append({"kind": "emoji", "emoji": emoji, "start": c["start"], "auto": True})
                last = c["start"]
                break
    return beats
