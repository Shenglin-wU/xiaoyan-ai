"""Moving text the way an editor uses it: karaoke subtitles, name bars, title moves.

Karaoke subtitles show a few words at a time and light up the word being said
(each word carries its own time from the recogniser). A name bar (lower third)
slides in at the bottom left with the speaker's name and role, then slides away.
A title can fade, rise, zoom in or type itself out.

Everything here is pure arithmetic or a picture drawn once and cached; the editor
pastes it onto each frame.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

TITLE_STYLES = ("fade", "slide_up", "zoom", "typewriter")
_ASCII_WORD = re.compile(r"[A-Za-z0-9]")
_DROP = re.compile(r"[，。！？、；：,.!?;:…「」『』\"]+")


# ── karaoke ──────────────────────────────────────────────────────────────────

def joined_text(words) -> str:
    """The words as one text the way karaoke_chunks counts characters (marks dropped,
    no joiners) - for asking where the word boundaries fall."""
    return "".join(_DROP.sub("", str(w or "").strip()) for _s, _e, w in words or [])


# Words that open what comes next: a line ending on them reads as cut off (「先溝通好如果」
# 「下場可能就會」「這些都必須在」, from a real talking-head edit) - they start the next line.
_OPENS_NEXT = ("如果", "可是", "但是", "因為", "所以", "然後", "而且", "不過", "就會", "就要", "還是",
               "或是", "只要", "除非", "雖然", "要是", "可能", "應該", "一定", "必須")
_OPENS_NEXT_CHAR = "在把被讓跟和給對從向往與及或就也要會很最更比先只才都還再又"
_CLAUSE = ("如果", "可是", "但是", "因為", "所以", "然後", "而且", "不過", "雖然", "要是", "只要", "除非")


def _opens_next(text: str) -> int:
    """How many characters at the end of `text` belong to the line after it: one opener
    (「如果」, 「在」), plus a word of the same kind just before it (「可能｜就會」,
    「必須｜在」) - never more, and never leaving under two characters."""
    n = next((len(w) for w in _OPENS_NEXT if text.endswith(w) and len(text) > len(w)), 0)
    if not n and len(text) > 1 and text[-1] in _OPENS_NEXT_CHAR:
        n = 1
    if n:
        rest = text[:-n]
        n += next((len(w) for w in _OPENS_NEXT if rest.endswith(w) and len(rest) - len(w) >= 2), 0)
    return n


def _hand_on_openers(chunks: list[dict], max_chars: int, max_gap: float, cuts=None, phrases=None) -> None:
    """A line's last words that open the next line move to it, when the two are said
    together and the next line has room. Sentence ends are left alone."""
    for i in range(len(chunks) - 2, -1, -1):          # from the end: a line takes its words
        cur, nxt = chunks[i], chunks[i + 1]             # before it hands its own on
        if cur.get("sentence_end") or nxt["start"] - cur["end"] > max_gap:
            continue
        text = cur["text"]
        # Where the next clause starts inside this line (「溝通好｜如果沒有」), else the
        # dangling words at its end (「必須｜在」).
        starts = [text.rfind(w) for w in _CLAUSE if text.rfind(w) >= 2]
        tail = _opens_next(text)
        options = sorted({x for x in starts} | ({len(text) - tail} if tail else set()))
        k = cut_at = None
        for at in options:
            if at < 2 or len(nxt["text"]) + len(text) - at > max_chars + 3:
                continue
            # Whole words only: the moved part must start exactly on a word.
            j = next((j for j, wd in enumerate(cur["words"]) if wd[0] == at), None)
            # And a whole word of the LANGUAGE, not of the recogniser, which times Chinese
            # a character at a time: 要 opens a clause, but 需要 had its 要 handed on and
            # the line read 「可能就需｜要多準備」 (2026-10-26).
            if j and cuts is not None and cur["words"][j - 1][4] not in cuts:
                continue
            # ...and between two phrases when they are known (「簽約｜前」 is two words).
            if j and phrases is not None and cur["words"][j - 1][4] not in phrases:
                continue
            if j:
                k, cut_at = j, at
                break
        if k is None:
            continue
        n = len(text) - cut_at
        moved = cur["words"][k:]
        cur["words"] = cur["words"][:k]
        cur["text"] = cur["text"][:cut_at]
        cur["end"] = cur["words"][-1][3]
        tail = "".join(wd[5] for wd in moved)
        if len(tail) != n:                         # an ASCII joiner in the way: put it back
            cur["words"] += moved
            cur["text"] += tail
            cur["end"] = moved[-1][3]
            continue
        shifted = [(a - cut_at, b - cut_at, *rest) for a, b, *rest in moved]
        nxt["words"] = shifted + [(a + n, b + n, *rest) for a, b, *rest in nxt["words"]]
        nxt["text"] = tail + nxt["text"]
        nxt["start"] = min(nxt["start"], moved[0][2])


# A line never starts with these: they lean on the word before (「的名字呢」, 「呢這些都」).
_NEVER_STARTS_LINE = "的了呢吧啊嗎耶喔啦呀著過得地們嘛哦欸咧"


def _chunk_from(items: list) -> dict:
    """A chunk made from word tuples (a, b, start, end, pos, word), its spans recounted."""
    text, out = "", []
    for _a, _b, s0, e0, p0, t0 in items:
        joiner = " " if text and _ASCII_WORD.match(t0[0]) and _ASCII_WORD.match(text[-1]) else ""
        a1 = len(text) + len(joiner)
        text += joiner + t0
        out.append((a1, a1 + len(t0), s0, e0, p0, t0))
    return {"start": out[0][2], "end": out[-1][3], "text": text, "words": out}


def _rebalance_runs(chunks: list[dict], max_chars: int, cuts, phrases=None) -> list[dict]:
    """A clause too long for one line is broken where it reads best, not wherever the
    line filled up: 「可是他們看｜起來很恩愛耶」 and 「說要一起買｜房子」 came from filling
    each line to six characters. Lines of even length, breaks only between words (when
    word boundaries are known), no line starting on a word that leans on the one before
    and none ending on one that opens the next - chosen over the whole clause at once."""
    import math

    out: list[dict] = []
    run: list[dict] = []
    for c in chunks + [None]:
        if c is not None:
            run.append(c)
            if c.get("full"):
                continue
        if len(run) > 1:
            items = [w for r in run for w in r["words"]]
            n = len(items)
            total = sum(len(w[5]) for w in items)
            # A clause one character over the limit stays one line (「電腦就會快三倍」).
            pieces = 1 if total <= max_chars + 1 else math.ceil(total / max_chars)
            target = total / pieces
            # best[i] = (cost, cut positions) for words[:i] ending a line at i.
            best = {0: (0.0, [])}
            for i in range(1, n + 1):
                for j in range(i - 1, -1, -1):
                    length = sum(len(w[5]) for w in items[j:i])
                    if length > max_chars + 1:
                        break
                    if j not in best:
                        continue
                    piece = "".join(w[5] for w in items[j:i])
                    cost = (length - target) ** 2
                    if length == 1:
                        cost += 12
                    if i < n:                                # a break after word i-1
                        if cuts is not None and items[i - 1][4] not in cuts:
                            # Inside a word: far worse than lines of uneven length. At 9 a
                            # three-character difference outweighed it and lines read
                            # 「可能就需｜要多準備幾｜十萬預算」 (2026-10-26).
                            cost += 40
                        elif phrases is not None and items[i - 1][4] not in phrases:
                            # Between two words but inside a phrase (只｜看, 房屋｜總價,
                            # 居住｜品質): worse than uneven lines, not as bad as a split word.
                            cost += 14
                        if items[i][5][:1] in _NEVER_STARTS_LINE:
                            cost += 7
                        if _opens_next(piece):
                            cost += 3
                    total_cost = best[j][0] + cost
                    if i not in best or total_cost < best[i][0]:
                        best[i] = (total_cost, best[j][1] + [i])
            if n in best:
                bounds = [0] + best[n][1]
                rebuilt = [_chunk_from(items[a:b]) for a, b in zip(bounds, bounds[1:])]
                if run[-1].get("sentence_end"):
                    rebuilt[-1]["sentence_end"] = True
                out.extend(rebuilt)
            else:
                out.extend(run)
        else:
            out.extend(run)
        run = []
    for c in out:
        c.pop("full", None)
    return out


def karaoke_chunks(words, *, max_chars: int = 10, max_gap: float = 0.6, cuts=None,
                   phrases=None) -> list[dict]:
    """Words grouped into short on-screen chunks.

    Each chunk: {"start", "end", "text", "words": [(a, b, start, end)]} where a..b is
    the word's character span inside the chunk text. A chunk breaks at a pause, at a
    sentence mark, or when it would grow past `max_chars` - and with `cuts` (positions
    in joined_text where one word ends and the next begins) never inside a word: the
    recogniser times Chinese a character at a time, so 「並肩作｜戰」 happened. `phrases`
    (positions between two phrases, zh_words.phrase_boundaries) are where a long clause
    is broken by preference."""
    chunks: list[dict] = []
    cur: Optional[dict] = None
    last_end = None
    pos = 0                                       # where this word starts in joined_text
    for s, e, w in words or []:
        raw = str(w or "").strip()
        ends_sentence = bool(re.search(r"[。！？!?.]$", raw))
        # A clause ends here (「真假？可是…」, a comma, or a pause the recogniser ended a
        # sentence at): the line ends with it unless that leaves it a single character.
        ends_clause = bool(re.search(r"[，、；：,;:]$", raw))
        word = _DROP.sub("", raw)
        if not word:
            continue
        s, e = float(s), float(e)
        gap = s - last_end if last_end is not None else 0.0
        joiner = " " if cur and _ASCII_WORD.match(word[0]) and _ASCII_WORD.match(cur["text"][-1]) else ""
        # A short breath inside a word is not where a line ends: a voice paused between
        # 親 and 自 and the line read 「以及雨天各親｜自跑一趟」 (2026-10-26).
        mid_word = cuts is not None and cur is not None and pos not in cuts
        if mid_word and max_gap < gap <= max(1.0, max_gap):
            gap = max_gap
        if cur is None or gap > max_gap or len(cur["text"]) + len(joiner) + len(word) > max_chars:
            carried = []
            if cur and cuts is not None and gap <= max_gap and pos not in cuts:
                # Too long, but this is the middle of a word: carry the word's start over.
                keep = len(cur["words"])
                while keep > 1 and cur["words"][keep - 1][4] not in cuts:
                    keep -= 1
                if keep > 1 and keep < len(cur["words"]):
                    carried = cur["words"][keep:]
                    cur["words"] = cur["words"][:keep]
                    cur["text"] = cur["text"][:cur["words"][-1][1]]
                    cur["end"] = cur["words"][-1][3]
            if cur:
                # Closed only because it was full: the same clause goes on in the next
                # line, and where it breaks is chosen again below (`_rebalance_runs`).
                cur["full"] = gap <= max_gap
                chunks.append(cur)
            cur, joiner = {"start": s, "end": e, "text": "", "words": []}, ""
            for a0, b0, s0, e0, p0, t0 in carried:
                a1 = len(cur["text"])
                cur["text"] += t0
                cur["words"].append((a1, a1 + len(t0), s0, e0, p0, t0))
                cur["start"] = min(cur["start"], s0)
        a = len(cur["text"]) + len(joiner)
        cur["text"] += joiner + word
        pos += len(word)
        cur["words"].append((a, a + len(word), s, e, pos, word))      # pos: where it ends overall
        cur["end"] = e
        last_end = e
        if (ends_sentence or ends_clause) and len(cur["text"]) == 1 and chunks \
                and not chunks[-1].get("sentence_end") and s - chunks[-1]["end"] <= max_gap:
            # The clause's last character spilled over a full line (「啊在代書…」,
            # 「耶說要一起買」): it ends the line it belongs to instead.
            prev, shift = chunks[-1], len(chunks[-1]["text"])
            prev["text"] += cur["text"]
            prev["words"] += [(a0 + shift, b0 + shift, *rest) for a0, b0, *rest in cur["words"]]
            prev["end"] = cur["end"]
            prev["sentence_end"] = ends_sentence
            prev["full"] = False                      # the clause ends with it
            cur = None
        elif ends_sentence:
            cur["sentence_end"] = True
            chunks.append(cur)
            cur = None
        elif ends_clause and len(cur["text"]) >= 2:
            chunks.append(cur)
            cur = None
    if cur:
        chunks.append(cur)
    chunks = _rebalance_runs(chunks, max_chars, cuts, phrases)
    _hand_on_openers(chunks, max_chars, max_gap, cuts, phrases)
    for c in chunks:
        c.pop("sentence_end", None)
    # A chunk of one character (「倍」 cut from 「快三倍」) reads as a mistake: it joins
    # the chunk before when they are said together.
    merged: list[dict] = []
    for c in chunks:
        if merged and len(c["text"]) == 1 and c["start"] - merged[-1]["end"] < 0.35:
            prev = merged[-1]
            shift = len(prev["text"])
            prev["text"] += c["text"]
            prev["words"] += [(a + shift, b + shift, s, e, *rest) for a, b, s, e, *rest in c["words"]]
            prev["end"] = c["end"]
        else:
            merged.append(c)
    chunks = merged
    # Hold each chunk until the next one starts when the gap is short (no flicker),
    # else a moment after its last word.
    for c in chunks:
        c["words"] = [tuple(wd[:4]) for wd in c["words"]]             # (a, b, start, end) outside
    for i, c in enumerate(chunks):
        nxt = chunks[i + 1]["start"] if i + 1 < len(chunks) else None
        c["end"] = nxt if nxt is not None and nxt - c["end"] < 0.4 else c["end"] + 0.3
        c["start"], c["end"] = round(c["start"], 3), round(c["end"], 3)
    return chunks


def karaoke_spans(chunks) -> list[tuple[float, float, str, tuple[int, int]]]:
    """(start, end, chunk text, lit span) — one per word, covering the chunk without holes."""
    out = []
    for c in chunks:
        ws = c["words"]
        for i, (a, b, s, _e) in enumerate(ws):
            start = c["start"] if i == 0 else s
            end = ws[i + 1][2] if i + 1 < len(ws) else c["end"]
            if end > start:
                out.append((round(start, 3), round(end, 3), c["text"], (a, b)))
    return out


# ── title moves ──────────────────────────────────────────────────────────────

def _ease_out(p: float) -> float:
    p = max(0.0, min(1.0, p))
    return 1 - (1 - p) ** 3


def _ease_out_back(p: float) -> float:
    p = max(0.0, min(1.0, p))
    c = 1.4
    return 1 + (c + 1) * (p - 1) ** 3 + c * (p - 1) ** 2


HOOK_ENTRANCES = ("drop", "rise", "slam")


def _step10(x: float) -> int:
    """A lift rounded to tens of hundredths of the type size: few distinct layers to draw."""
    return int(round(x / 10)) * 10


def hook_title_motion(entrance: str, t: float, seconds: float, chars: int) -> dict:
    """How a hook title moves at `t`: {"alpha", "dy", "scale", "reveal", "lift", "gleam_at"}.

    Owner, 2026-10-19: 「大標題都沒啥動畫」 - the title popped in for 0.45 s, gleamed, then
    stood still for two seconds. The motion is in the LETTERS, never the picture (eye
    comfort): they come in (dropping one by one, rising from below, or the whole title
    slamming in), a gleam crosses them, a soft wave runs through them once, and at the
    end they lift away one after another. `lift` is per character in hundredths of the
    type size (negative = up); `gleam_at` is when the gleam starts."""
    import math

    n = max(1, chars)
    lift = [0.0] * n
    alpha = min(1.0, max(0.0, (seconds - t) / 0.35))
    scale, reveal = 1.0, None
    if entrance == "slam":
        p = _ease_out_back(t / 0.32)
        scale = round(max(0.3, 1.55 - 0.55 * p), 2)
        alpha = min(alpha, t / 0.12)
        landed = 0.34
    else:
        gap, fall = (0.05, 0.18) if entrance == "drop" else (0.04, 0.22)
        start = -60.0 if entrance == "drop" else 45.0
        shown = int(t / gap) + 1
        reveal = shown if shown < n else None
        for i in range(min(n, shown)):
            k = min(1.0, max(0.0, (t - i * gap) / fall))
            lift[i] = start * (1 - k) ** 2
        landed = gap * n + fall
    # Once landed: the gleam, then a soft wave through the letters.
    wave_at = landed + 0.8
    if wave_at <= t < wave_at + 0.05 * n + 0.45:
        for i in range(n):
            k = min(1.0, max(0.0, (t - wave_at - i * 0.05) / 0.45))
            lift[i] += -26 * math.sin(math.pi * k)
    # The last moments: the letters lift away, first to last.
    leave_at = seconds - 0.4
    if t >= leave_at:
        for i in range(n):
            k = min(1.0, max(0.0, (t - leave_at - i * 0.015) / 0.3))
            lift[i] += -55 * k * k
    steps = tuple(_step10(x) for x in lift)
    return {"alpha": alpha, "dy": 0.0, "scale": scale, "reveal": reveal,
            "lift": steps if any(steps) else (), "gleam_at": landed}


def title_pose(style: str, t: float, seconds: float, chars: int) -> dict:
    """How the title looks at `t` seconds: alpha, dy (fraction of height), scale, reveal."""
    out = max(0.0, min(1.0, (seconds - t) / 0.35))
    if style == "slide_up":
        p = _ease_out(t / 0.5)
        return {"alpha": min(p * 1.5, out), "dy": 0.06 * (1 - p), "scale": 1.0, "reveal": None}
    if style == "zoom":
        p = _ease_out_back(t / 0.45)
        return {"alpha": min(1.0, t / 0.2, out), "dy": 0.0,
                "scale": round(max(0.3, 0.55 + 0.45 * p), 2), "reveal": None}
    if style == "typewriter":
        per_char = min(0.08, max(0.03, (seconds * 0.5) / max(1, chars)))
        return {"alpha": out, "dy": 0.0, "scale": 1.0, "reveal": min(chars, int(t / per_char) + 1)}
    return {"alpha": min(1.0, t / 0.35, out), "dy": 0.0, "scale": 1.0, "reveal": None}


# ── name bars (lower thirds) ─────────────────────────────────────────────────

@dataclass
class LowerThird:
    name: str
    title: str = ""
    start: float = 0.0
    end: Optional[float] = None     # default: 4 seconds after start
    color: str = "blue"             # the accent stripe

    def until(self, total: float) -> float:
        return min(total, self.end if self.end is not None else self.start + 4.0)


def lower_third_pose(lt: LowerThird, t: float, end: float, width: int) -> tuple[int, float]:
    """(dx in pixels, alpha): slides in from the left, slides back out at the end."""
    since, left = t - lt.start, end - t
    if since < 0.45:
        p = _ease_out(since / 0.45)
        return int(-width * 0.5 * (1 - p)), min(1.0, p * 2)
    if left < 0.35:
        p = _ease_out(1 - left / 0.35)
        return int(-width * 0.5 * p), max(0.0, 1 - p)
    return 0, 1.0


@lru_cache(maxsize=8)
def lower_third_layer(name: str, title: str, width: int, height: int, accent: tuple):
    """(RGBA, ink box, yuv layer) of a name bar at the bottom left."""
    import numpy as np
    from PIL import Image, ImageDraw

    from app.media import video_effects as fx
    from app.media.video_editor import _font

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    unit = min(width, height)
    big, small = max(16, int(unit * 0.062)), max(12, int(unit * 0.04))
    f_big, f_small = _font(big), _font(small)
    pad = int(big * 0.45)
    inner_w = max(draw.textlength(name, font=f_big), draw.textlength(title, font=f_small) if title else 0)
    inner_h = big + (int(small * 1.35) if title else 0)
    x0 = int(width * 0.05)
    y1 = int(height * 0.80)
    y0 = y1 - inner_h - 2 * pad
    stripe = max(4, int(unit * 0.012))
    draw.rectangle((x0, y0, x0 + stripe, y1), fill=accent + (255,))
    draw.rectangle((x0 + stripe, y0, x0 + stripe + inner_w + 2 * pad, y1), fill=(15, 15, 20, 190))
    draw.text((x0 + stripe + pad, y0 + pad * 0.8), name, font=f_big, fill=(255, 255, 255, 255))
    if title:
        draw.text((x0 + stripe + pad, y0 + pad * 0.8 + big * 1.15), title, font=f_small,
                  fill=(225, 225, 225, 255))
    arr = np.asarray(img)
    box = fx._ink_box(arr)
    return arr, box, fx.yuv_layer(arr, box)
