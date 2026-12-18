"""Watch the footage before choosing its subtitles and effects, as an editor does.

「字幕只有一種版本嗎？我需要她有智慧，能知道甚麼字幕、特效適合正在剪輯的影片」.
Subtitles were whole lines in one look whatever was being cut. An editor first asks
what the film IS, then dresses it to suit:

  someone talking to camera  -> short pop-up words, keywords in colour, a punch-in
                                zoom where they stress a point (Reels / Shorts style)
  narration over other shots -> clean subtitles, keywords picked out when it is lively
  music over moving shots    -> no word-by-word text, energetic cuts (flash / zoom)
  calm scenery, photos       -> quiet text, soft cuts (crossfade / blur)

read() measures the footage - how much of it is speech and how fast, whether a face
fills the frame (Windows' own detector), how much moves, how loud it is and how much
that changes - and names the kind and its energy. recommend() turns that into a
dressing with reasons in plain words. emphasis() finds the moments a speaker stresses
(louder than their own talking, or words like 最 / 一定 / 千萬 / numbers) so a zoom
lands on them rather than at random. Nothing leaves the machine.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Callable, Optional

KINDS = ("talking_head", "narrated", "montage", "scenic", "photos")
CAPTION_STYLES = ("plain", "karaoke", "pop", "highlight", "typewriter", "viral")

# Words a speaker uses to stress a point (and the numbers they quote).
_STRESS = re.compile(r"最|超|一定|千萬|絕對|真的|重點|關鍵|秘訣|第一|必|免費|記得|注意|竟然|居然|"
                     r"一半|全部|只要|馬上|立刻|今天|現在|唯一|不要|太|爆|狂|神")
_NUMBER = re.compile(r"\d|[一二兩三四五六七八九十百千萬億]+[個次天元塊倍%％]")
_KIND_ZH = {"screen": "螢幕錄影（操作畫面）", "talking_head": "對著鏡頭講話的影片", "narrated": "有旁白、畫面在講別的東西的影片",
            "montage": "配音樂、畫面動得快的影片", "scenic": "安靜的風景／生活畫面",
            "photos": "照片做成的影片"}
_ENERGY_ZH = {"high": "節奏快", "medium": "節奏中等", "low": "節奏慢"}


# ── reading the footage ─────────────────────────────────────────────────────

def _sample_stills(path: Path, n: int = 6) -> list:
    """n pictures spread across a video (PIL, small)."""
    import av

    out = []
    try:
        with av.open(str(path)) as box:
            video = next(s for s in box.streams if s.type == "video")
            duration = float(box.duration) / 1_000_000 if box.duration else 0.0
            if duration <= 0:
                return out
            for i in range(n):
                t = duration * (i + 0.5) / n
                box.seek(int(t * 1_000_000))
                for frame in box.decode(video):
                    img = frame.to_image()
                    img.thumbnail((640, 640))
                    out.append(img)
                    break
    except Exception:  # noqa: BLE001 - a clip we cannot sample is judged on sound
        pass
    return out


# ── screen recordings ───────────────────────────────────────────────────────

_STILL_CACHE: dict = {}
# Share of a frame left exactly as it was a second later. Measured 2026-10-09: a
# screen recording 0.94-1.0 (the app sits still, only the pointer and one field move);
# the owner's six handheld phone clips of a house 0.03-0.58, median ~0.13.
SCREEN_STILLNESS = 0.75


def stillness(path: Path, pairs: int = 4) -> float:
    """Median share of a 320x180 grey frame unchanged (within 3 levels) one second
    later, over `pairs` moments spread across the video. 0.0 when unreadable."""
    import av
    import numpy as np

    p = Path(path)
    try:
        key = (str(p.resolve()), p.stat().st_mtime_ns, pairs)
    except OSError:
        return 0.0
    if key in _STILL_CACHE:
        return _STILL_CACHE[key]
    shares = []
    try:
        with av.open(str(p)) as box:
            video = next(s for s in box.streams if s.type == "video")
            duration = float(box.duration) / 1_000_000 if box.duration else 0.0
            for i in range(pairs if duration > 1.2 else 0):
                t = (duration - 1.0) * (i + 0.5) / pairs
                pair = []
                for at in (t, t + 1.0):
                    box.seek(int(at * 1_000_000))
                    for frame in box.decode(video):
                        if float(frame.time or 0.0) + 0.02 >= at:
                            pair.append(np.asarray(frame.to_image().convert("L").resize((320, 180)),
                                                   dtype=np.int16))
                            break
                if len(pair) == 2:
                    shares.append(float((np.abs(pair[0] - pair[1]) <= 3).mean()))
    except Exception:  # noqa: BLE001 - unreadable footage is not a still screen
        shares = []
    value = sorted(shares)[len(shares) // 2] if shares else 0.0
    _STILL_CACHE.clear() if len(_STILL_CACHE) > 32 else None
    _STILL_CACHE[key] = value
    return value


def is_screen_recording(path: Path, stills: list | None = None) -> bool:
    """A screen recording looks like a screen AND sits still between moments.

    The look alone failed on phone video: compression and noise reduction make
    neighbouring pixels equal and wood grain makes sharp lines, so all six of the
    owner's handheld house clips read as screens - and were zoomed 「where the
    screen changes」 and fitted like one. A hand-held camera moves everywhere; an
    app on a screen does not."""
    stills = stills if stills is not None else _sample_stills(path, 3)
    looks = [screen_like(im) for im in stills if hasattr(im, "convert")]
    if not looks or sum(looks) < max(1, (2 * len(looks) + 2) // 3):
        return False
    return stillness(path) >= SCREEN_STILLNESS


def screen_like(img) -> bool:
    """A screen (an app, a web page, a game's menus) rather than a camera picture.

    A camera picture carries sensor noise everywhere, so neighbouring pixels are
    almost never exactly equal; a screen is made of fills where they are, and of
    sharp edges (text, borders). Read without smoothing (nearest-pixel scaling): a
    smoothed noisy gradient - a sky, a wall - looked flat and was taken for a screen.
    Measured: camera footage ~0.05 equal neighbours, screens 0.44+."""
    import numpy as np
    from PIL import Image

    g = np.asarray(img.convert("L").resize((640, 360), Image.NEAREST), dtype=np.int16)
    dx = np.abs(np.diff(g, axis=1))[:-1, :]
    dy = np.abs(np.diff(g, axis=0))[:, :-1]
    same = float(((dx <= 1) & (dy <= 1)).mean())
    sharp = float((np.maximum(dx, dy) >= 40).mean())
    return same >= 0.3 and sharp >= 0.003     # a sparse app screen measured 0.0039; noise 0.001


_SPOT_CACHE: dict = {}


def action_spots(path: Path, *, step: float = 1.0) -> list[tuple[float, float, float, float]]:
    """(t, x, y, area) for each moment something changes in ONE place on a screen
    recording: a field being typed into, a menu, a dialog. A whole-screen change (a
    new page) and a tiny one (the pointer moving) are not a place to look at."""
    import av
    import numpy as np

    p = Path(path)
    try:
        key = (str(p.resolve()), p.stat().st_mtime_ns, step)
    except OSError:
        key = (str(p), 0, step)
    if key in _SPOT_CACHE:
        return _SPOT_CACHE[key]
    out, prev, next_t = [], None, 0.0
    try:
        with av.open(str(p)) as box:
            stream = next(s for s in box.streams if s.type == "video")
            for frame in box.decode(stream):
                t = float(frame.time or 0.0)
                if t < next_t:
                    continue
                next_t = t + step
                # A second apart, at 320x180: a few typed characters add up to a place;
                # the pointer moving is a speck either side.
                g = np.asarray(frame.to_image().convert("L").resize((320, 180)), dtype=np.int16)
                if prev is not None:
                    changed = np.abs(g - prev) > 24
                    share = float(changed.mean())
                    if 0.001 <= share <= 0.25:
                        ys, xs = np.nonzero(changed)
                        out.append((round(t, 2), float(xs.mean()) / 320, float(ys.mean()) / 180, share))
                prev = g
    except Exception:  # noqa: BLE001 - footage we cannot read gives no spots
        out = []
    _SPOT_CACHE.clear() if len(_SPOT_CACHE) > 16 else None
    _SPOT_CACHE[key] = out
    return out


def focus_segments(spots: list, *, near: float = 0.18, shortest: float = 1.0,
                   gap: float = 1.0) -> list[tuple[float, float, float, float]]:
    """(start, end, x, y): stretches where the changes stay in one place, a few
    seconds apart - a zoom for each, never a camera that twitches all the time."""
    segs: list[list] = []
    for t, x, y, _a in spots:
        if segs and t - segs[-1][1] <= 1.5 and math.hypot(x - segs[-1][2], y - segs[-1][3]) <= near:
            s = segs[-1]
            n = s[4] + 1
            s[1], s[2], s[3], s[4] = t, (s[2] * s[4] + x) / n, (s[3] * s[4] + y) / n, n
        else:
            segs.append([t, t, x, y, 1])
    # Where they crowd each other, the one that lasted longer is where the work is
    # (a menu being used); a single change (a dialog closing) gives way.
    cands = sorted(([s[0], s[1] + 1.2, s[2], s[3], s[4]] for s in segs   # stay a moment after the change
                    if s[1] + 1.2 - s[0] >= shortest), key=lambda c: (-c[4], c[0]))
    kept: list[list] = []
    for c in cands:
        if all(c[0] >= k[1] + gap or c[1] + gap <= k[0] for k in kept):
            kept.append(c)
    return [(round(a, 2), round(b, 2), round(x, 3), round(y, 3)) for a, b, x, y, _n in sorted(kept)]


_FACE_CACHE: dict = {}


def face_samples(path: Path, n: int = 6) -> tuple[list, list]:
    """(stills, face boxes per still) for a video, sampled once per file version: the
    reading, the zoom focus and the layout all asked Windows' detector separately
    (three PowerShell runs, ~2 s, for the same frames)."""
    from app.media import design

    p = Path(path)
    try:
        key = (str(p.resolve()), p.stat().st_mtime_ns, n)
    except OSError:
        key = (str(p), 0, n)
    if key not in _FACE_CACHE:
        stills = _sample_stills(p, n)
        _FACE_CACHE.clear() if len(_FACE_CACHE) > 16 else None
        _FACE_CACHE[key] = (stills, design.faces_in_many(stills) if stills else [])
    return _FACE_CACHE[key]


def read(paths: list, words_of: Optional[Callable[[Path], Optional[list]]] = None, *,
         look_for_faces: bool = True) -> dict:
    """What this footage is: kind, energy and the measurements behind them."""
    from app.media import design, video_analysis
    from app.media.video_editor import _IMAGE_SUFFIXES, probe

    total = speech_s = spoken_chars = 0.0
    motion, loud, n_photos, has_sound = [], [], 0, False
    heard_any = False
    faces_seen: list = []
    stills = []
    for raw in paths:
        p = Path(raw)
        if p.suffix.lower() in _IMAGE_SUFFIXES:
            n_photos += 1
            total += 3.0
            continue
        try:
            info = probe(p)
            scores = video_analysis.frame_scores(p)
        except Exception:  # noqa: BLE001 - an unreadable clip says nothing about the rest
            continue
        dur = float(info.get("duration") or scores["duration"] or 0)
        total += dur
        motion += scores["motion"]
        loud += scores["loudness"]
        has_sound = has_sound or bool(info.get("has_audio"))
        words = words_of(p) if words_of else None
        heard_any = heard_any or words is not None
        for s, e, w in words or []:
            speech_s += max(0.0, float(e) - float(s))
            spoken_chars += len(re.sub(r"\W", "", str(w)))
        if look_for_faces:
            got_stills, got_faces = face_samples(p, 4 if len(paths) > 2 else 6)
            stills += got_stills
            faces_seen.extend(got_faces)
    faces = faces_seen
    screens = [screen_like(im) for im in stills if hasattr(im, "convert")]
    screen_ratio = sum(screens) / len(screens) if screens else 0.0
    if screen_ratio >= 0.6 and paths:
        # The look is not enough on phone video (see is_screen_recording): a screen
        # also sits still between moments.
        still = max(stillness(Path(p)) for p in paths)
        if still < SCREEN_STILLNESS:
            screen_ratio = 0.0
    with_face = [f for f in faces if f]
    face_ratio = len(with_face) / len(faces) if faces else 0.0
    face_size = (sorted(max(h for _x, _y, _w, h in f) for f in with_face)[len(with_face) // 2]
                 if with_face else 0.0)
    coverage = speech_s / total if total else 0.0
    cps = spoken_chars / speech_s if speech_s else 0.0
    mean_motion = sum(motion) / len(motion) if motion else 0.0
    loud_vals = [x for x in loud if x > 0]
    loud_change = (_spread(loud_vals) / (sum(loud_vals) / len(loud_vals))) if len(loud_vals) > 2 else 0.0

    # Motion is the mean change of a tiny grey frame a quarter second apart (0..255):
    # a slow photo push-in under subtitles measured 7-11, so moving footage starts at 10.
    talking = face_ratio >= 0.5 and face_size >= 0.1
    if n_photos and not motion:
        kind = "photos"
    elif screen_ratio >= 0.6 and not talking:
        # A tutorial, a demo, a game's menus: the camera follows what changes.
        kind = "screen"
    elif coverage >= 0.3:
        kind = "talking_head" if talking else "narrated"
    elif has_sound and not heard_any and (talking or loud_change >= 0.35):
        # Nothing could listen (no speech engine): sound that rises and falls like a
        # voice, or a face filling the frame, is still read as someone speaking.
        kind = "talking_head" if talking else "narrated"
    elif has_sound and mean_motion >= 10.0:
        kind = "montage"
    else:
        kind = "scenic" if mean_motion < 10.0 else "montage"
    lively = (cps >= 5.0) + (mean_motion >= 14.0) + (loud_change >= 0.6)
    calm = (0 < cps < 3.5) + (mean_motion < 4.0) + (loud_change < 0.25)
    # Without speech there is no talking pace to count: one strong sign is enough.
    energy = "high" if lively >= (2 if cps else 1) else "low" if calm >= 2 else "medium"
    return {"kind": kind, "energy": energy, "seconds": round(total, 1),
            "speech_coverage": round(coverage, 2), "chars_per_second": round(cps, 1),
            "face_ratio": round(face_ratio, 2), "face_size": round(face_size, 2),
            "motion": round(mean_motion, 1), "loudness_change": round(loud_change, 2),
            "has_sound": has_sound, "speech_known": heard_any, "screen_ratio": round(screen_ratio, 2)}


def _spread(values) -> float:
    m = sum(values) / len(values)
    return math.sqrt(sum((v - m) ** 2 for v in values) / len(values))


# ── deciding the dressing ───────────────────────────────────────────────────

def recommend(profile: dict) -> dict:
    """Subtitles, effects and cuts that suit this kind of footage, with the reason."""
    kind, energy = profile.get("kind", "narrated"), profile.get("energy", "medium")
    rec = {"kind": kind, "energy": energy, "auto_effects": [], "transitions": [], "edit_style": "clean"}
    if kind == "screen":
        # Over an app the words must stay readable on any background: a box; the
        # camera eases in on where things happen instead of on a face.
        rec.update(caption_style="highlight" if profile.get("speech_coverage", 0) >= 0.3 else "plain",
                   caption_size="medium", text_style="box", caption_position="bottom",
                   auto_effects=["follow"], transitions=["crossfade", "slide_left"])
        rec["reason"] = ("我看了這支片：是螢幕錄影（操作畫面），所以鏡頭跟著畫面上正在變化的地方放大"
                         "（打字的欄位、跳出的視窗），字幕放在底色框裡、在任何畫面上都看得清楚。")
        return rec
    if kind == "talking_head" and energy != "low":
        # The high-view short-video dressing: word-box subtitles, a new framing each
        # sentence, pictures on what is mentioned, sound on what moves.
        rec.update(caption_style="viral", caption_size="huge", caption_font="粗黑", text_style="outline",
                   caption_position="lower", auto_effects=["zoom_punch"], transitions=["none"],
                   edit_style="viral")
        rec["reason"] = (f"我看了這支片：是{_KIND_ZH[kind]}、{_ENERGY_ZH.get(energy, '')}，所以照高流量短影音的剪法："
                         "字幕一次幾個字、正在說的字有色塊，每句換一次景別（推近／拉遠），講到重點放大，"
                         "提到的東西跳出插圖，動作配上音效。")
        return rec
    if kind == "talking_head":
        rec.update(caption_style="pop" if energy != "low" else "highlight",
                   caption_size="huge" if energy != "low" else "large", caption_font="粗黑",
                   text_style="outline", caption_position="bottom",
                   auto_effects=["zoom_punch"] if energy != "low" else [],
                   transitions=["none"])
        why = "一次跳出幾個字、關鍵字上主色，講到重點的地方畫面放大" if energy != "low" else \
              "整句字幕、關鍵字上主色，不加花俏特效"
    elif kind == "narrated":
        if energy == "high":
            rec["edit_style"] = "viral"
        rec.update(caption_style="highlight" if energy == "high" else "plain", caption_size="medium",
                   text_style="shadow" if energy == "low" else "outline", caption_position="bottom",
                   auto_effects=["zoom_punch"] if energy == "high" else [],
                   transitions=["crossfade", "none"] if energy != "high" else ["none", "whip_left", "none"])
        why = ("關鍵字上主色的字幕、重點處放大" if energy == "high" else "乾淨的整句字幕、柔和陰影") + \
              "，段落之間用推移／溶解轉場"
    elif kind == "montage":
        rec.update(caption_style="plain", caption_size="medium", text_style="outline",
                   caption_position="bottom", auto_effects=[],
                   transitions=["none", "whip_left", "none", "zoom"] if energy == "high"
                   else ["none", "crossfade"])
        why = "畫面為主不放大段字幕，大多硬切、換場景才用簡單轉場"
    else:
        rec.update(caption_style="typewriter" if kind == "photos" and energy != "high" else "plain",
                   caption_size="medium", text_style="shadow", caption_position="bottom",
                   transitions=["crossfade", "blur", "fade_black"])
        why = "安靜的字（柔和陰影）、慢慢溶解的轉場，不加搶戲的特效"
    rec["reason"] = f"我看了這支片：是{_KIND_ZH.get(kind, '影片')}、{_ENERGY_ZH.get(energy, '')}，所以用{why}。"
    return rec


# ── where the speaker stresses a point ──────────────────────────────────────

def word_scores(words, loudness_of: Optional[Callable[[float, float], float]] = None) -> list[float]:
    """How strongly each word is stressed: louder than the speaker's own talking, a
    stress word, a number."""
    levels = [loudness_of(float(s), float(e)) if loudness_of else 0.0 for s, e, _w in words]
    spoken = sorted(x for x in levels if x > 0)
    median = spoken[len(spoken) // 2] if spoken else 0.0
    out = []
    for (s, e, w), level in zip(words, levels):
        score = 0.0
        if median > 0 and level > 0:
            score += max(0.0, 20 * math.log10(level / median)) / 3.0     # +1 for each 3 dB above
        word = str(w)
        if _STRESS.search(word):
            score += 1.2
        if _NUMBER.search(word):
            score += 0.8
        if re.search(r"[！!]", word):
            score += 0.6
        out.append(score)
    return out


def emphasis(words, loudness_of=None, *, total: float, spacing: float = 6.0,
             threshold: float = 1.2) -> list[float]:
    """Film times of the stressed moments, strongest first, kept apart by `spacing`
    seconds, about one per 8 s of film at most."""
    if not words:
        return []
    scores = word_scores(words, loudness_of)
    order = sorted(range(len(words)), key=lambda i: -scores[i])
    picked: list[float] = []
    budget = max(1, int(total // 8))
    for i in order:
        if scores[i] < threshold or len(picked) >= budget:
            break
        t = float(words[i][0])
        if all(abs(t - p) >= spacing for p in picked) and t > 1.0:
            picked.append(t)
    return sorted(picked)


# What a viewer's eye should catch in a line: a stress word with the word it stresses
# (超實用 / 最重要 / 千萬不要) and a number with its unit (三倍 / 第一步 / 50%). Read from the
# text, not from word times: Chinese is recognised a character at a time, and lighting
# single loud characters looked random (「超」 and 「方」 in 「超實用的方法」).
_KEY_PHRASE = re.compile(
    r"(?:最|超|一定要?|千萬(?:不要|別)?|絕對|重點|關鍵|秘訣|唯一|免費|記得|注意|竟然|居然)"
    r"[一-鿿]{0,2}?(?=[的了嗎呢吧啊，。！？\s]|$)"
    r"|(?:第)?[0-9０-９一二兩三四五六七八九十百千萬]+(?:[個次天年元塊倍步招點%％]|分鐘|小時|折)")


_PLAIN_COUNTS = {"一個", "一次", "一點", "一天", "兩個", "一年", "一步"}


def key_spans(text: str, *, most: int = 2) -> tuple:
    """Character spans of a subtitle line to show in the accent colour (at most two)."""
    spans = []
    for m in _KEY_PHRASE.finditer(text or ""):
        a, b = m.span()
        if m.group(0) in _PLAIN_COUNTS:
            continue
        if b - a >= 2 and len(spans) < most:
            spans.append((a, b))
    return tuple(spans)


_ASKS = re.compile(r"[？?]|嗎|為什麼|怎麼|你知道|竟然|居然|到底|真的假的")


def sentences(words, *, gap: float = 0.5, longest: float = 6.0) -> list[dict]:
    """Spoken sentences: words joined until a sentence mark, a pause, or `longest`."""
    out, cur = [], None
    for s, e, w in words or []:
        s, e, w = float(s), float(e), str(w)
        if cur and (s - cur["end"] > gap or e - cur["start"] > longest):
            out.append(cur)
            cur = None
        if cur is None:
            cur = {"start": s, "end": e, "text": ""}
        cur["text"] += w
        cur["end"] = e
        if re.search(r"[。！？!?]$", w):
            out.append(cur)
            cur = None
    if cur:
        out.append(cur)
    return out


def best_hook(words, loudness_of=None, *, shortest: float = 1.4, longest: float = 5.5) -> Optional[dict]:
    """The sentence to open with (a cold open): the strongest line in the video - a
    question, a stress word, a number, said louder than the rest - when it is NOT
    already the first thing said. None when nothing stands out."""
    said = sentences(words)
    if len(said) < 3:
        return None
    levels = [loudness_of(x["start"], x["end"]) if loudness_of else 0.0 for x in said]
    spoken = sorted(v for v in levels if v > 0)
    median = spoken[len(spoken) // 2] if spoken else 0.0
    best, best_score = None, 0.0
    for i, (x, level) in enumerate(zip(said, levels)):
        length = x["end"] - x["start"]
        if not shortest <= length <= longest:
            continue
        text = x["text"]
        score = ((1.5 if _ASKS.search(text) else 0.0) + 1.0 * len(_STRESS.findall(text))
                 + 0.8 * len(_NUMBER.findall(text)) + (0.6 if re.search(r"[！!]", text) else 0.0))
        if median > 0 and level > 0:
            score += max(0.0, 20 * math.log10(level / median)) / 4.0
        if score > best_score:
            best, best_score = {**x, "index": i, "score": round(score, 2)}, score
    if best is None or best_score < 1.5 or best["index"] == 0:
        return None
    return best


def describe(profile: dict) -> str:
    return (f"{_KIND_ZH.get(profile.get('kind'), '影片')}，說話占 {int(profile.get('speech_coverage', 0) * 100)}%"
            + (f"、每秒約 {profile['chars_per_second']} 字" if profile.get("chars_per_second") else "")
            + (f"、畫面上有人臉 {int(profile.get('face_ratio', 0) * 100)}%" if profile.get("face_ratio") else ""))
