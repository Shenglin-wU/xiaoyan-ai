"""A whole video from a script: pictures, narration, subtitles, music, effects - made
here and cut by the same editor as everything else (app/media/video_editor.py).

The model writes the script (scenes: what is said, what is seen, the words on screen);
this module turns it into a film without asking anything on the way:

  each scene's picture   -> the owner's own photo/video, or drawn by the image model
                            (no words in it), or an AI video clip when asked; when no
                            picture can be drawn, a plain coloured card with the scene's
                            words - and the result says so
  each scene's narration -> spoken by Gemini's voice, or Windows' own voice when that
                            is unavailable, or none (the words still show on screen)
  timing                 -> every scene lasts as long as its narration (plus breath and
                            the transition), so picture and voice stay together
  subtitles              -> the narration's own words (it is known - nothing is heard
                            back), timed by their share of the spoken length
  music                  -> made locally (app/media/music_gen.py) the film's length,
                            lowered under the voice

Generation runs in parallel (pictures and voices at once). The drawing, speaking and
AI-video functions are passed in, so the timing and assembly are tested offline.
"""

from __future__ import annotations

import re
import wave
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from app.media import design, footage_read
from app.media import video_editor as ve
from app.media import video_effects as fx

# A picture every 3-6 s (popular shorts change every 2-3 s): a 2-minute film needs about
# twenty scenes; at 14 a 75-second film held each picture for 15 s (2026-10-26).
MAX_SCENES = 24
MAX_AI_CLIPS = 2
LEAD = 0.25                # breath before a scene's narration
TAIL = 0.35                # and after it
CHARS_PER_SECOND = 4.5     # reading pace of on-screen words when nothing is spoken


@dataclass
class Scene:
    narration: str = ""
    picture: str = ""                      # what to draw (the model's own description)
    file: Optional[Path] = None            # the owner's own photo or video instead
    text: str = ""                         # big words on screen for this scene
    seconds: Optional[float] = None        # length when nothing is spoken
    effect: str = ""                       # one of video_effects.EFFECTS at the scene's start
    motion: str = ""                       # photo camera move: in / out / left / right
    ai_video: bool = False                 # an AI video clip instead of a still
    stock: str = ""                        # English search terms for real stock footage
    start: float = 0.0                     # from the owner's video: where to begin
    transition: str = ""                   # the transition INTO this scene ("" = by the mood)
    text_position: str = ""                # top / center / bottom ("" = the calm part of the picture)
    caption_lines: list = field(default_factory=list)   # the model's own subtitle line breaks
    text_color: str = ""
    # filled in while producing
    media: Optional[Path] = None
    voice: Optional[Path] = None
    voice_seconds: float = 0.0
    hold: float = 0.0                      # seconds added after the narration (fit_to_length)
    drawn: str = ""                        # "own" / "stock" / "ai_picture" / "ai_video" / "card"
    credit: str = ""                       # who made a stock clip and where it came from


@dataclass
class Production:
    scenes: list[Scene]
    title: str = ""
    aspect: str = "9:16"
    style: str = ""                        # words added to every picture description
    colour_marks: bool = False             # subtitle words change colour (only when asked)
    voice: str = "Kore"
    narrate: bool = True
    captions: bool = True
    music_mood: str = "warm"
    transition: object = "mix"
    transition_seconds: float = 0.5
    progress_bar: bool = False
    look: str = "none"
    notes: list = field(default_factory=list)
    # Design: what the model chose; anything left "" is decided from the content.
    style_key: str = ""                    # photo / ink / cartoon ... (for the typeface)
    font: str = ""
    text_style: str = ""                   # box / outline / shadow / accent / underline / plain
    caption_style: str = ""
    accent: str = ""
    title_style: str = ""
    title_position: str = ""
    caption_position: str = "bottom"
    caption_size: str = "medium"
    caption_kind: str = ""                 # pop / highlight / plain / typewriter / viral ("" = by the mood)
    caption_look: str = ""                 # viral subtitles: box / color / underline / card ("" = by the film)
    storyboard: list = field(default_factory=list)   # beats on the narration (app/media/storyboard.py)
    also_formats: list = field(default_factory=list)  # other screen shapes to render ("16:9", "1:1")
    cover: bool = True                     # a cover picture beside the film
    cover_options: int = 1                 # covers to choose from (1-3), different scene and lettering
    cover_titles: list = field(default_factory=list)  # each cover's own title
    # Every film is high-view and fun (owner, 2026-10-09) - the mood still picks the
    # typeface, colours, cuts and moves. Only a film the owner asked to keep plain is not.
    plain: bool = False
    # The length the owner asked for (「約 2 分鐘」 = 120): the film is fitted to it once its
    # voices are known (fit_to_length). 0 = as long as the narration takes.
    target_seconds: float = 0.0
    # Also write the film as a CapCut / 剪映 project the owner can change by hand
    # (capcut_draft.py), when one of them is installed.
    editor_draft: bool = True


def wav_seconds(path: Path) -> float:
    with wave.open(str(path)) as w:
        return w.getnframes() / float(w.getframerate() or 1)


# Where a long clause may break: after a particle, or before a joining word -
# 「更結交並肩作｜戰」 was cut at a fixed width; 「更結交｜並肩作戰的好隊友」 reads.
_BREAK_AFTER = set("了著過得地吧呢啊")
_BREAK_BEFORE = set("並和跟與及或也還就才都而但讓把被在從到再更")
# ...and where it never may, even between two words: a line does not start with a
# particle (「最道地｜的吃法」) or end on a linking word (「美食之｜都台南」).
_NO_LINE_START = set("的了嗎呢吧啊著過得地")
_NO_LINE_END = set("之與及")
# Inside a clause 的 ties a description to the noun after it: 「給家人最舒適的｜生活空間」,
# 「開啟您的｜理想生活」 read as two halves (free-key stability check, 2026-11-03). Cutting
# there costs extra; a clause that ends on 的 already ends at its punctuation.
_TIES_TO_NEXT = set("的")
# A number is read whole: 「總價一千六百｜三十八萬」 was cut in the middle.
_NUMBER_CHARS = set("0123456789０１２３４５６７８９零〇一二兩三四五六七八九十百千萬億.,%％")


def _natural_cut(text: str, max_chars: int, words=None, phrases=None) -> int:
    """Where to cut a clause longer than a line: between two words (`words` = the
    positions where one ends, from Windows' word breaker), at the most natural place
    near `max_chars` - a line may run two over rather than split a word. With
    `phrases` (zh_words.phrase_boundaries) between two phrases by preference: 只｜看
    and 簽約｜前 are each two words."""
    # From the 2nd character: 「總價｜一千六百三十八萬」 is the only clean cut in that clause.
    lo, hi = 2, min(len(text) - 2, max_chars + 2)
    best, best_cost = min(max_chars, len(text) - 1), 99.0
    for p in range(lo, hi + 1):
        natural = text[p - 1] in _BREAK_AFTER or text[p] in _BREAK_BEFORE
        between_phrases = phrases is not None and p in phrases
        inside_word = words is not None and p not in words and not between_phrases
        awkward = text[p] in _NO_LINE_START or text[p - 1] in _NO_LINE_END
        ties = text[p - 1] in _TIES_TO_NEXT
        in_number = text[p - 1] in _NUMBER_CHARS and text[p] in _NUMBER_CHARS
        cost = ((0.0 if natural or between_phrases else 2.0) + abs(p - max_chars) * 0.25
                + (6.0 if inside_word else 0.0) + (4.0 if awkward else 0.0)
                + (3.0 if ties else 0.0) + (12.0 if in_number else 0.0)
                + (5.0 if phrases is not None and not between_phrases else 0.0))
        rest = len(text) - p
        if rest <= max_chars + 2:
            # The last cut of a clause: lines of even length read better than a full
            # line and a stub (「或是個人信用與收入評估｜不通過」).
            cost += 0.15 * abs(p - rest)
        if cost < best_cost:
            best, best_cost = p, cost
    return best


def caption_pieces(text: str, max_chars: int, *, use_words: bool = True) -> list[str]:
    """The narration as subtitle lines: broken at punctuation, merged up to
    `max_chars`, long runs cut between words; the punctuation that ends a line is
    dropped."""
    from app.media import zh_words

    parts = [p.strip() for p in re.split(r"(?<=[，。！？；：、,.!?;:])|\s+", text or "") if p and p.strip()]
    whole = "".join(parts)
    phrases = zh_words.phrase_boundaries(whole) if use_words and len(whole) > max_chars + 2 else None
    lines: list[str] = []
    cur, at = "", 0                               # at: where `cur` starts inside `whole`
    for part in parts:
        if cur and len(cur) + len(part) > max_chars:
            lines.append(cur)
            at += len(cur)
            cur = ""
        cur += part
        while len(cur.rstrip("，。！？；：、,.!?;:")) > max_chars + 2:   # its end mark is dropped
            here = None if phrases is None else frozenset(c - at for c in phrases if 0 < c - at < len(cur))
            cut = _natural_cut(cur, max_chars, zh_words.boundaries(cur) if use_words else None, here)
            lines.append(cur[:cut])
            at += cut
            cur = cur[cut:]
    if cur:
        lines.append(cur)
    # A line of one or two characters (「嗎？」) reads as a mistake: it joins the line before.
    merged: list[str] = []
    for ln in lines:
        if merged and len(re.sub(r"[，。！？；：、,.!?;:\s]", "", ln)) <= 2:
            merged[-1] += ln
        else:
            merged.append(ln)
    cleaned = [re.sub(r"[，。；：、,.;:]+$", "", ln).strip() for ln in merged]
    return [ln for ln in cleaned if ln]


def own_lines(narration: str, lines) -> list[str]:
    """The model's own subtitle lines for a narration, if they really are that
    narration cut into lines (punctuation aside); else []."""
    import difflib

    lines = [str(x).strip() for x in (lines or []) if str(x).strip()]
    plain = lambda t: re.sub(r"[\W_]", "", t)  # noqa: E731
    if not lines or difflib.SequenceMatcher(None, plain("".join(lines)), plain(narration)).ratio() < 0.85:
        return []
    return [re.sub(r"[，。；：、,.;:]+$", "", ln) for ln in lines]


def timed_captions(text: str, start: float, seconds: float, max_chars: int,
                   lines=None, words=None) -> list[tuple[float, float, str]]:
    """Subtitle lines over [start, start+seconds], each for its share of the words - or,
    with the scene's spoken `words` (spoken_words), from when its first word is said."""
    pieces = own_lines(text, lines) or caption_pieces(text, max_chars)
    if not pieces or seconds <= 0:
        return []
    timed = _lines_on_words(pieces, words or [])
    if timed:
        return timed
    weights = [max(1, len(p)) for p in pieces]
    total = float(sum(weights))
    out, t = [], start
    for p, w in zip(pieces, weights):
        span = seconds * w / total
        out.append((round(t, 3), round(t + span, 3), p))
        t += span
    return out


def scene_lengths(scenes: list[Scene], transition_seconds: float) -> list[float]:
    """Film seconds of each scene: its narration with a breath either side, plus the
    transitions that overlap it, so a voice never runs under a cut."""
    n = len(scenes)
    out = []
    for k, sc in enumerate(scenes):
        lap_in = transition_seconds if k > 0 else 0.0
        lap_out = transition_seconds if k < n - 1 else 0.6
        if sc.voice_seconds > 0:
            body = LEAD + sc.voice_seconds + TAIL
        else:
            words = len(re.sub(r"\s", "", (sc.text or "") + (sc.narration or "")))
            body = sc.seconds or max(2.5, min(8.0, words / CHARS_PER_SECOND + 1.0))
        body += sc.hold
        out.append(round(lap_in + max(1.5, body) + lap_out, 3))
    return out


# A film asked to last N seconds lasts N seconds (owner, 2026-10-27: 「說約 2 分鐘就要
# 精準到 2 分鐘」 - it came out 148 s). The narration's real length is known only once it
# is spoken, so the film is fitted then: every voice said a little faster or slower
# (same pitch, within what still sounds natural), the breath after each scene a little
# longer or shorter, and the last scene takes the remaining frames.
FIT_SLOWEST = 0.92
FIT_FASTEST = 1.12
HOLD_LEAST = -0.2          # a scene's breath may shrink this much (TAIL is 0.35)...
HOLD_MOST = 1.2            # ...or grow this much
LAST_HOLD_MOST = 4.0       # what the last scene may absorb on top, either way


def laid_out_seconds(scenes: list[Scene], transitions, transition_seconds: float, fps: int) -> float:
    """How long the film made from these scenes runs, frame-exact."""
    lengths = scene_lengths(scenes, transition_seconds)
    return ve.layout(lengths, transitions, transition_seconds, fps)[3] / fps


def retimed_voice(path: Path, factor: float) -> Optional[Path]:
    """The narration said `factor` times as fast, same pitch, beside the original (always
    made from the ORIGINAL: a revision fitted again never stretches a stretched voice)."""
    import numpy as np

    source = path.with_name(path.stem[:-4] + path.suffix) if path.stem.endswith("_fit") else path
    if not source.exists():
        source = path
    try:
        with wave.open(str(source)) as w:
            rate, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
            raw = w.readframes(w.getnframes())
        if width != 2 or not raw:
            return None
        pcm = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        if ch > 1:
            pcm = pcm.reshape(-1, ch).mean(axis=1)
        if abs(factor - 1.0) < 0.005:
            return source
        tempo = ve._Tempo(factor, rate=rate)
        parts = [p for p in tempo.feed(np.stack([pcm, pcm])) + tempo.close() if getattr(p, "size", 0)]
        if not parts:
            return None
        out = np.concatenate(parts, axis=1)[0]
        made = source.with_name(source.stem + "_fit" + source.suffix)
        with wave.open(str(made), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes((np.clip(out, -1, 1) * 32767).astype("<i2").tobytes())
        return made
    except Exception:  # noqa: BLE001 - a voice that cannot be retimed keeps its own pace
        return None


def fit_to_length(scenes: list[Scene], target: float, transitions, transition_seconds: float,
                  fps: int = 30) -> dict:
    """Fit the film to `target` seconds: voices' pace, then each scene's breath, then the
    last scene. Returns {target, natural, rate, made}; `made` is what the film now runs."""
    natural = laid_out_seconds(scenes, transitions, transition_seconds, fps)
    report = {"target": target, "natural": round(natural, 2), "rate": 1.0, "made": round(natural, 2)}
    if target <= 0 or not scenes:
        return report
    voiced = [sc for sc in scenes if sc.voice is not None and sc.voice_seconds > 0]
    spoken = sum(sc.voice_seconds for sc in voiced)
    rest = natural - spoken
    if spoken > 0 and abs(natural - target) > 0.5 and target > rest:
        rate = min(FIT_FASTEST, max(FIT_SLOWEST, spoken / (target - rest)))
        if abs(rate - 1.0) >= 0.01:
            for sc in voiced:
                made = retimed_voice(sc.voice, rate)
                if made is not None:
                    sc.voice, sc.voice_seconds = made, wav_seconds(made)
            report["rate"] = round(rate, 3)
    now = laid_out_seconds(scenes, transitions, transition_seconds, fps)
    each = min(HOLD_MOST, max(HOLD_LEAST, (target - now) / len(scenes)))
    for sc in scenes:
        sc.hold = each
    now = laid_out_seconds(scenes, transitions, transition_seconds, fps)
    scenes[-1].hold += min(LAST_HOLD_MOST, max(-LAST_HOLD_MOST, target - now))
    report["made"] = round(laid_out_seconds(scenes, transitions, transition_seconds, fps), 2)
    return report


def narration_track(scenes: list[Scene], starts_s: list[float], laps_in: list[float],
                    total: float, out_path: Path) -> list[float]:
    """One WAV on the film's clock with each scene's narration at its place. Returns
    each narration's start (seconds) on the film."""
    import numpy as np

    rate = 24_000
    track = np.zeros(int(total * rate) + rate, dtype=np.float32)
    begins = []
    for sc, at, lap in zip(scenes, starts_s, laps_in):
        begin = at + lap + LEAD
        begins.append(begin)
        if sc.voice is None:
            continue
        with wave.open(str(sc.voice)) as w:
            sr, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
            raw = w.readframes(w.getnframes())
        if width != 2:
            continue
        pcm = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        if ch > 1:
            pcm = pcm.reshape(-1, ch).mean(axis=1)
        if sr != rate and pcm.size:
            pcm = np.interp(np.arange(0, pcm.size, sr / rate), np.arange(pcm.size), pcm).astype(np.float32)
        peak = float(np.abs(pcm).max()) if pcm.size else 0.0
        if peak > 0:
            pcm *= min(4.0, 0.85 / peak)            # every voice at the same level
        i = int(begin * rate)
        j = min(track.size, i + pcm.size)
        if j > i:
            track[i:j] += pcm[:j - i]
    with wave.open(str(out_path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(track[:int(total * rate)], -1, 1) * 32767).astype("<i2").tobytes())
    return begins


def _still(path: Optional[Path]):
    """The scene's picture as an image to look at (a video's first frame), or None."""
    if path is None:
        return None
    try:
        if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
            from PIL import Image

            with Image.open(path) as im:
                return im.convert("RGB").copy()
        import av

        with av.open(str(path)) as box:
            for frame in box.decode(video=0):
                return frame.to_image()
    except Exception:  # noqa: BLE001 - a picture we cannot read gets no design from it
        return None
    return None


_GLYPHS = ("variety", "neon", "gradient", "extrude", "sticker", "glow", "outline")


def _design(prod: Production, scenes: list[Scene]) -> dict:
    """This film's look: the model's choices, and the rest read from its own pictures
    and mood (app/media/design.py) - never one template for every film."""
    mood = prod.music_mood or "warm"
    key = prod.title or " ".join(sc.narration for sc in scenes)[:60]
    stills = [_still(sc.media) for sc in scenes]
    accent = prod.accent or next((c for c in (design.accent_color(im) for im in stills if im is not None) if c), "")
    glyph_title = glyph_lines = ""
    if not prod.plain and prod.text_style not in design.TEXT_STYLES and stills and stills[0] is not None:
        # Effects on the letters, from the film's own pictures and mood (text_fx).
        from app.media import text_fx

        seen_luma = [design.band_luma(im) for im in stills if im is not None]
        glyph_title, glyph_lines = text_fx.choose("photos", "", mood, sum(seen_luma) / len(seen_luma),
                                                  design.seed(key, "glyph"))
    text_style = (prod.text_style if prod.text_style in design.TEXT_STYLES
                  else glyph_title or design.text_style_for(mood))
    caption_style = (prod.caption_style if prod.caption_style in design.TEXT_STYLES
                     # Never a box behind the words unless asked (owner: 「文字為什麼一直會有背景色」).
                     else glyph_lines or ("outline" if text_style == "plain" else text_style))
    # Nothing behind the words unless the owner asked: a mood's 「accent」 set a title on a
    # navy block and every subtitle on a grey card (2026-10-26).
    backed = design.owner_asked_for_backing()
    text_style = design.without_backing(text_style, backed)
    caption_style = design.without_backing(caption_style, backed)
    caption_band = prod.caption_position or "bottom"
    first = stills[0] if stills else None
    seen = [im for im in stills if im is not None]
    found = iter(design.faces_in_many(seen))
    faces = [next(found) if im is not None else [] for im in stills]
    title_calm = design.calm_position(first, avoid=(caption_band,), faces=faces[0]) if first is not None else "top"
    title_position = (design.keep_or_move(first, prod.title_position, title_calm, faces[0])
                      if prod.title_position else title_calm)
    positions, colors = [], []
    for k, (sc, im) in enumerate(zip(scenes, stills)):
        # The first scene may share the title's band: its words come after the title (below).
        calm = design.calm_position(im, avoid=(caption_band,), faces=faces[k]) if im is not None else "top"
        # Asked for a place that would put the words on the subject (a face, the dish),
        # a designer moves them, and so does this.
        where = design.keep_or_move(im, sc.text_position, calm, faces[k]) if sc.text_position else calm
        positions.append(where)
        if sc.text_color:
            colors.append(sc.text_color)
        elif text_style == "plain" and im is not None and design.light_behind(im, where):
            colors.append("#202020")
        else:
            colors.append("white")
    # Transitions: one the model named for a scene wins; the rest suit the mood, in an
    # order of this film's own.
    given = prod.transition
    n_cuts = max(1, len(scenes) - 1)
    if isinstance(given, (list, tuple)) and given:
        cuts = [str(given[i % len(given)]) for i in range(n_cuts)]
    elif given and given not in ("auto", "mix"):
        cuts = [str(given)] * n_cuts
    else:
        cuts = design.transitions_for(mood, n_cuts, key)
    for k, sc in enumerate(scenes[1:]):
        if sc.transition and sc.transition in fx.TRANSITIONS:
            cuts[k] = sc.transition
    steady = not design.owner_asked_for_motion()
    for sc, move in zip(scenes, design.motions_for(len(scenes), key, steady=steady)):
        if not sc.motion or (steady and sc.motion == "out"):
            sc.motion = move
    # Subtitles by the film's character: lively films get words that pop in a few at a
    # time, informative and warm ones whole lines with their key words in colour, tender
    # ones quiet lines that fade - unless the model chose.
    caption_kind = prod.caption_kind if prod.caption_kind in ("pop", "highlight", "plain", "typewriter",
                                                              "viral") else ("viral" if not prod.plain else {
        "energetic": "viral", "cheerful": "pop", "tech": "highlight", "warm": "highlight"}.get(mood, "plain"))
    mark_look = (prod.caption_look if prod.caption_look in design.CAPTION_LOOKS
                 else design.caption_look(mood, first, key))
    return {"caption_kind": caption_kind, "mark_look": mark_look,
            "accent": accent, "font": design.font_role(prod.font) if prod.font else
            design.font_for(prod.style_key, mood),
            "text_style": text_style, "caption_style": caption_style,
            "title_style": prod.title_style or design.title_style_for(mood),
            "title_position": title_position, "text_positions": positions, "text_colors": colors,
            "align": "center", "transitions": cuts}


def _narration_words(scenes: list, begins: list) -> list:
    """(start, end, character) for every spoken character, on the film's clock."""
    out = []
    for sc, begin in zip(scenes, begins):
        text = re.sub(r"[\W_]", "", sc.narration or "")
        if not text:
            continue
        span = sc.voice_seconds if sc.voice is not None else max(1.0, len(text) / CHARS_PER_SECOND)
        step = span / len(text)
        out += [(begin + i * step, begin + (i + 1) * step, ch) for i, ch in enumerate(text)]
    return out


def _word_box_captions(narration: str, start: float, seconds: float, narrow: bool, lines, look: dict,
                       position: str, words=None) -> list:
    """High-view subtitles for a narration whose words are known but not timed: a few
    words at a time, the word being said on a block of the accent colour. TTS speaks at
    an even pace, so each word gets its share of the line's time; word edges come from
    Windows' word breaker."""
    from app.media import zh_words

    out = []
    for a, b, line in timed_captions(narration, start, seconds, 6 if narrow else 9, lines, words=words):
        cuts = sorted(zh_words.boundaries(line) or [])
        edges = [0] + [c for c in cuts if 0 < c < len(line)] + [len(line)]
        words = [(x, y) for x, y in zip(edges, edges[1:]) if y > x]
        t = a
        for i, (x, y) in enumerate(words):
            span = (b - a) * (y - x) / max(1, len(line))
            out.append(ve.Caption(line, round(t, 3), round(t + span, 3), position=(
                "lower" if (position or "bottom") in ("bottom", "lower") else position),
                size="huge", font="粗黑", style=(look["caption_style"] if look.get("caption_style") in _GLYPHS
                                                  else "plain" if look.get("mark_look") == "card" else "outline"),
                accent=look["accent"], mark=(x, y), mark_box=True, mark_look=look.get("mark_look", ""),
                anim="pop" if i == 0 else ""))
            t += span
    return out


def produce(prod: Production, out_path: Path, work: Path, *,
            draw: Callable[[str, str], Optional[bytes]],
            speak: Callable[[str, str], Optional[Path]],
            ai_clip: Optional[Callable[[str, str], Optional[bytes]]] = None,
            card: Callable[[str, tuple[int, int]], object],
            music: Optional[Callable[[str, float], Optional[Path]]] = None,
            progress: Optional[Callable[[str], None]] = None,
            stock: Optional[Callable[[str, str, float], Optional[dict]]] = None,
            find: Optional[Callable[[str], Optional[Path]]] = None) -> dict:
    """Make the film. `draw(prompt, aspect) -> png bytes`, `speak(text, voice) -> wav`,
    `ai_clip(prompt, aspect) -> mp4 bytes`, `card(text, size) -> PIL image`,
    `music(mood, seconds) -> wav`. Each may fail (return None); the film is still made
    with what there is, and the returned counts say what each scene got."""
    scenes = prod.scenes[:MAX_SCENES]
    if not scenes:
        raise ve.VideoEditError("沒有任何場景可以做成影片。")
    work.mkdir(parents=True, exist_ok=True)
    from app.media import aspects

    shape = aspects.normalize(prod.aspect)
    shape = "9:16" if shape == "original" else shape
    size = ve.target_size(shape, (1080, 1920))
    ai_left = MAX_AI_CLIPS if ai_clip is not None else 0

    def make_picture(k: int, sc: Scene) -> None:
        nonlocal ai_left
        if sc.media is not None and sc.media.exists():
            return                                   # kept from the last version
        if sc.file is not None:
            sc.media, sc.drawn = sc.file, "own"
            return
        if sc.stock and stock is not None:
            # Real footage first where the model asked for it (MoneyPrinterTurbo's idea);
            # nothing fitting found, and the scene is drawn as before.
            need = sc.seconds or max(3.0, len(sc.narration) / 4.5)
            got = stock(sc.stock, prod.aspect, need)
            if got:
                sc.media, sc.drawn = Path(got["path"]), "stock"
                sc.credit = f"{got.get('source', '')}：{got.get('by') or '作者未署名'}"
                return
        prompt = ". ".join(x for x in (sc.picture or sc.text or sc.narration, prod.style,
                                       "No text, letters, captions or watermarks anywhere.") if x)
        if sc.ai_video and ai_left > 0:
            ai_left -= 1
            got = ai_clip(prompt, prod.aspect)
            if got:
                path = work / f"scene{k + 1:02d}.mp4"
                path.write_bytes(got)
                sc.media, sc.drawn = path, "ai_video"
                return
        png = draw(prompt, prod.aspect) if (sc.picture or sc.narration) else None
        path = work / f"scene{k + 1:02d}.png"
        if png:
            path.write_bytes(png)
            sc.drawn = "ai_picture"
        else:
            card(sc.text or prod.title or sc.narration[:24], size).save(path)
            sc.drawn = "card"
        sc.media = path

    def make_voice(k: int, sc: Scene) -> None:
        if not (prod.narrate and sc.narration.strip()):
            sc.voice = None
            return
        if sc.voice is not None and sc.voice.exists():
            sc.voice_seconds = wav_seconds(sc.voice)  # kept from the last version
            return
        wav = speak(sc.narration.strip(), prod.voice)
        if wav is not None and Path(wav).exists():
            sc.voice = Path(wav)
            sc.voice_seconds = wav_seconds(sc.voice)

    n = len(scenes)
    n_voice = sum(1 for sc in scenes if prod.narrate and sc.narration.strip())
    if progress:
        progress(f"腳本寫好了，共 {n} 段，正在畫畫面" + ("、錄旁白" if n_voice else ""))
    # Pictures and voices are network calls that mostly wait: with 8 at once this stage
    # measured ~13 s live for five scenes (it was ~26 s for six with 4).
    with ThreadPoolExecutor(max_workers=8) as pool:
        pictures = [pool.submit(make_picture, k, sc) for k, sc in enumerate(scenes)]
        voices = [pool.submit(make_voice, k, sc) for k, sc in enumerate(scenes)]
        kind = {**{f: "pic" for f in pictures}, **{f: "voice" for f in voices}}
        done = {"pic": 0, "voice": 0}
        for job in as_completed(pictures + voices):
            job.result()
            done[kind[job]] += 1
            if progress:
                line = f"畫面 {done['pic']}/{n} 段完成"
                if n_voice:
                    line += f"、旁白 {min(done['voice'], n_voice)}/{n_voice} 段"
                progress(line)

    fps = 30
    look = _design(prod, scenes)
    mood = prod.music_mood or "warm"
    fitted = fit_to_length(scenes, prod.target_seconds, look["transitions"], prod.transition_seconds, fps)
    if prod.target_seconds and abs(fitted["made"] - prod.target_seconds) > 1.0:
        prod.notes.append(f"旁白比要的長度{'長' if fitted['made'] > prod.target_seconds else '短'}太多，"
                          f"語速和停頓調到極限後片長 {fitted['made']:.0f} 秒（要的是 {prod.target_seconds:.0f} 秒）。")
    lengths = scene_lengths(scenes, prod.transition_seconds)
    clips = []
    for sc, length in zip(scenes, lengths):
        if sc.media is None:
            raise ve.VideoEditError("有一個場景沒有畫面。")
        if sc.media.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
            clips.append(ve.Clip(sc.media, seconds=length, motion=sc.motion))
            continue
        info = ve.probe(sc.media)
        own = max(0.5, float(info.get("duration") or length) - sc.start)
        if own >= length:
            clips.append(ve.Clip(sc.media, start=sc.start, end=sc.start + length))
        else:
            # A short clip under a long narration: slowed a little, then held.
            speed = max(0.6, own / length)
            played = own / speed
            clips.append(ve.Clip(sc.media, start=sc.start, end=sc.start + own, speed=speed,
                                 freeze=max(0.0, length - played)))
    counts, overlaps, starts, total_frames = ve.layout(lengths, look["transitions"], prod.transition_seconds, fps)
    total = total_frames / fps
    starts_s = [s / fps for s in starts]
    laps_in = [0.0] + [lap / fps for _kind, lap in overlaps]

    voiced = [sc for sc in scenes if sc.voice is not None]
    voiceover = None
    begins = [at + lap + LEAD for at, lap in zip(starts_s, laps_in)]
    if voiced:
        voiceover = work / "narration.wav"
        begins = narration_track(scenes, starts_s, laps_in, total, voiceover)

    narrow = size[0] < size[1]
    captions = []
    sound_beats: list = []
    by_scene = spoken_words(scenes, begins, per_scene=True)
    spoken = [w for ws in by_scene for w in ws]
    if prod.captions:
        # Every scene's phrases asked at once, in parallel; caption_pieces then finds them kept.
        from app.media import zh_words

        zh_words.phrase_boundaries_many(["".join(re.split(r"\s+", sc.narration or "")) for sc in scenes
                                         if len(sc.narration or "") > 8])
    for k, sc in enumerate(scenes):
        scene_end = starts_s[k] + counts[k] / fps
        if sc.text:
            where = look["text_positions"][k]
            shown = starts_s[k] + laps_in[k] + 0.1
            if k == 0 and prod.title and where == look["title_position"]:
                shown = max(shown, 3.2)            # after the title, never on top of it
            lively = not prod.plain
            captions.append(ve.Caption(sc.text, shown,
                                       scene_end - (overlaps[k][1] / fps if k < len(overlaps) else 0.3),
                                       position=where, size="huge" if lively else "large",
                                       color=look["text_colors"][k],
                                       fade=True, font=look["font"],
                                       # Headings were set on an accent block (blue boxes over a
                                       # house-buying film, 2026-10-26): white letters, black edge.
                                       style=(look["text_style"] if look["text_style"] in _GLYPHS or not lively
                                              else "outline"),
                                       accent=look["accent"], align=look["align"],
                                       anim="slam" if lively else ""))
            if lively:
                sound_beats.append((shown, "impact" if k == 0 else "pop"))
        if prod.captions and sc.narration.strip():
            span = sc.voice_seconds if sc.voice is not None else max(
                1.0, scene_end - begins[k] - TAIL - (overlaps[k][1] / fps if k < len(overlaps) else 0))
            kind = look["caption_kind"]
            if kind == "viral":
                captions += _word_box_captions(sc.narration, begins[k], span, narrow, sc.caption_lines,
                                               look, prod.caption_position, words=by_scene[k])
                continue
            width = (6 if narrow else 8) if kind == "pop" else (12 if narrow else 18)
            for a, b, line in timed_captions(sc.narration, begins[k], span, width, sc.caption_lines,
                                             words=by_scene[k]):
                spans = footage_read.key_spans(line) if kind in ("pop", "highlight") else ()
                captions.append(ve.Caption(
                    line, a, b, position=prod.caption_position or "bottom",
                    size="huge" if kind == "pop" else (prod.caption_size or "medium"),
                    font="粗黑" if kind == "pop" and not prod.font else look["font"],
                    style=look["caption_style"], accent=look["accent"], mark=spans or None,
                    anim={"pop": "pop", "typewriter": "typewriter"}.get(kind, ""),
                    fade=kind == "plain"))

    effects = []
    for k, sc in enumerate(scenes):
        if sc.effect in fx.EFFECTS and sc.effect != "countdown":
            effects.append(fx.Effect(sc.effect, starts_s[k] + laps_in[k]))

    dressing = None
    if prod.storyboard:
        # Illustrations, callouts, lists and counters on the narration: its words are
        # known and evenly spoken, so each character gets its share of its scene's time.
        from app.media import storyboard as sb

        beats, story_notes = sb.prepare([dict(b) for b in prod.storyboard], work / "storyboard", prod.aspect,
                                        draw=draw, progress=progress, find=find)
        prod.notes += story_notes
        words = _narration_words(scenes, begins)
        # The scene headings already hold their bands: the storyboard keeps clear of them.
        bands = {"top": (0.04, 0.24), "center": (0.40, 0.60), "bottom": (0.70, 0.90)}
        reserved = [(bands.get(c.position, (0.04, 0.24)), c.start, c.end if c.end is not None else total_frames / fps)
                    for c in captions if c.size in ("huge", "large") and not c.mark_box and c.anim != "pop"]
        if prod.title:
            reserved.append((bands.get(look["title_position"], (0.04, 0.24)), 0.0, 3.0))
        subjects = []
        stills_now = [_still(sc.media) for sc in scenes]
        seen = [im for im in stills_now if im is not None]
        found = iter(design.faces_in_many(seen))
        for k, still in enumerate(stills_now):
            if still is None:
                continue
            span = (starts_s[k], starts_s[k] + counts[k] / fps)
            heads = sb._heads(next(found, []))
            # A person is their head (the detector is surer than saliency on people);
            # anything else, the region the eye goes to.
            subjects += [(h, *span) for h in heads]
            box = design.subject_box(still) if not heads else None
            if box:
                subjects.append((box, *span))
        dressing = sb.place(beats, words, total_frames / fps, accent=look["accent"],
                            font="粗黑" if not prod.plain else look["font"],
                            aspect=size[0] / size[1], reserved=reserved, subjects=subjects,
                            # The film's letter look, nothing behind the words (a list of costs
                            # sat on a dark panel, 2026-10-26).
                            look=look["text_style"] if look["text_style"] in _GLYPHS else "outline")
        # One block of big words at a time besides the subtitles: a callout written for the
        # narration (「隱形成本別忽視」) appeared under the scene's own heading (「坑一：忽略隱形
        # 成本」) and read as a second subtitle (2026-10-27). The heading wins; the callout goes.
        headings = [(c.start, c.end if c.end is not None else total_frames / fps) for c in captions
                    if c.size in ("huge", "large") and not c.mark_box and c.anim != "pop"]
        if prod.title:
            headings.append((0.0, 3.0))
        kept = [c for c in dressing["captions"]
                if not any(c.start < hb and (c.end if c.end is not None else total_frames / fps) > ha
                           for ha, hb in headings)]
        prod.notes += [] if len(kept) == len(dressing["captions"]) else [
            "有幾張重點字卡跟段落標題同時出現，留標題、拿掉字卡，畫面上一次只有一組大字。"]
        captions += kept
        sound_beats += dressing["sfx"]

    music_path = None
    if prod.music_mood and music is not None:
        if progress:
            progress("配樂製作中")
        music_path = music(prod.music_mood, total + 2.0)

    # A film made from pictures holds still between its slow camera moves: no punch-ins,
    # beat pulses or flung transitions unless the owner's words ask (owner, 2026-10-27:
    # 「畫面怎會亂跳？…畫面不要亂跳」).
    steady = not design.owner_asked_for_motion()
    plan = ve.Plan(clips=clips, aspect=shape, colour_marks=prod.colour_marks, steady=steady,
                   fps=fps, long_side=1920, captions=captions, title=prod.title,
                   title_size="hook" if not prod.plain else "large",
                   title_style=look["title_style"],
                   # The opening title above the subtitles, never over them (2026-10-26).
                   title_position="top" if prod.captions and look["title_position"] in ("center", "bottom",
                                                                                         "lower", "")
                   else look["title_position"],
                   font=look["font"], text_style=look["text_style"], accent=look["accent"],
                   music=music_path, music_volume=0.45 if voiceover else 0.7,
                   original_volume=0.25 if voiceover else 1.0,
                   transition=look["transitions"], transition_seconds=prod.transition_seconds,
                   fade_in=0.4, fade_out=1.0, look=prod.look, effects=effects,
                   progress_bar="yellow" if prod.progress_bar else "",
                   voiceover=voiceover,
                   # Lively films get sound on what moves (whoosh under each cut, impact under
                   # the title and first words); tender ones stay quiet.
                   sound_effects=not prod.plain,
                   # Films move on the music's beat.
                   beat_pulse=not prod.plain and not steady,
                   sfx=sound_beats)
    if progress:
        progress("畫面和旁白都好了，開始剪接（轉場、字幕、配樂）")
    if dressing is not None:
        plan.stickers = list(plan.stickers) + dressing["stickers"]
        plan.overlays = list(plan.overlays) + dressing["overlays"]
        plan.sfx = list(sound_beats)
        if dressing["placed"]:
            plan.sound_effects = True
    shapes = ve.plans_for_shapes(plan, prod.also_formats)
    made = ve.edit(plan, out_path,
                   progress=(lambda f: progress(f"剪接輸出中 {int(f * 100)}%")) if progress else None)
    made.pop("layout", None)               # the production writes its own project (_draft_timeline)
    made["also"] = []
    for k, (aspect, other) in enumerate(shapes):
        if progress:
            progress(f"另外輸出 {aspect} 的版本（{k + 1}/{len(shapes)}）")
        try:
            got = ve.edit(other, ve.variant_path(out_path, aspect))
        except Exception:  # noqa: BLE001 - one shape failing leaves the main film
            continue
        made["also"].append({"aspect": aspect, "path": got["path"], "width": got["width"],
                             "height": got["height"]})
    made["cover"] = None
    if prod.cover:
        from app.media import cover as cv

        if progress:
            progress("正在挑封面")
        pictures = [sc.media for sc in scenes if sc.media is not None]
        try:
            if prod.cover_options > 1 or len(prod.cover_titles) > 1:
                options = cv.make_options(pictures[:6], out_path.with_name(f"{out_path.stem}_封面.png"),
                                          count=max(prod.cover_options, len(prod.cover_titles)),
                                          titles=prod.cover_titles, title=prod.title, aspect=plan.aspect,
                                          accent=look["accent"], font="粗黑" if not prod.plain else look["font"])
                made["covers"] = options
                made["cover"] = options[0] if options else None
            else:
                made["cover"] = cv.make(pictures[:6], out_path.with_name(f"{out_path.stem}_封面.png"),
                                        title=prod.title, aspect=plan.aspect, accent=look["accent"],
                                        font="粗黑" if not prod.plain else look["font"])
        except Exception:  # noqa: BLE001 - a cover is extra; the film stands
            made["cover"] = None
    made["editor_draft"] = None
    from app.media import capcut_draft

    cover_path = (made.get("cover") or {}).get("path") if isinstance(made.get("cover"), dict) else None
    try:
        timeline = _draft_timeline(prod, scenes, starts_s, counts, laps_in, overlaps, fps, total, begins,
                                   by_scene, voiceover, music_path, size, out_path, cover_path)
        capcut_draft.remember(out_path, timeline)     # a project asked for later needs no re-make
    except Exception as exc:  # noqa: BLE001 - the film stands without a kept timeline
        timeline, timeline_error = None, f"{type(exc).__name__}: {exc}"[:200]
    if prod.editor_draft and capcut_draft.editors():
        if progress:
            progress("另外存一份 CapCut 草稿")
        try:
            if timeline is None:
                raise RuntimeError(timeline_error)
            made["editor_draft"] = capcut_draft.write(timeline)
        except Exception as exc:  # noqa: BLE001 - the film stands; the reply says the draft failed
            made["editor_draft"] = {"error": f"{type(exc).__name__}: {exc}"[:200]}
    made["scenes"] = [{"drawn": sc.drawn, "voiced": sc.voice is not None, "credit": sc.credit,
                       "seconds": round(length, 2)} for sc, length in zip(scenes, lengths)]
    made["voiced"] = len(voiced)
    made["spoken"] = spoken
    made["design"] = {k: look[k] for k in ("font", "text_style", "accent", "title_style", "title_position",
                                           "caption_kind", "mark_look")}
    made["design"]["transitions"] = fx.calm_transition(look["transitions"]) if steady else look["transitions"]
    made["planned_seconds"] = round(total, 2)
    made["fitted"] = fitted
    return made


def _draft_timeline(prod, scenes, starts_s, counts, laps_in, overlaps, fps, total, begins, by_scene,
                    voiceover, music_path, size, out_path, cover_path):
    """The film as an editor's timeline: scenes back to back on the main track (a transition
    is the editor's to add), narration and music on their own tracks, every subtitle line
    and heading as text."""
    from app.media import capcut_draft as cd

    pieces, words = [], []
    narrow = size[0] < size[1]
    for k, sc in enumerate(scenes):
        begin = starts_s[k]
        end = starts_s[k + 1] if k + 1 < len(scenes) else total
        if sc.media is None or end - begin < 0.1:
            continue
        seconds = end - begin
        still = sc.media.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp")
        if not still:
            own = float(ve.probe(sc.media).get("duration") or seconds) - sc.start
            seconds = max(0.1, min(seconds, own))
        pieces.append(cd.Piece(sc.media, begin, seconds, source_start=0.0 if still else sc.start,
                               push_in=still, volume=1.0 if still else (0.25 if voiceover else 1.0)))
        scene_end = starts_s[k] + counts[k] / fps
        if sc.text:
            words.append(cd.Words(sc.text, starts_s[k] + laps_in[k] + 0.1,
                                  scene_end - (overlaps[k][1] / fps if k < len(overlaps) else 0.3), "title"))
        if prod.captions and sc.narration.strip():
            span = sc.voice_seconds if sc.voice is not None else max(1.0, scene_end - begins[k] - TAIL)
            for a, b, line in timed_captions(sc.narration, begins[k], span, 12 if narrow else 18,
                                             sc.caption_lines, words=by_scene[k]):
                words.append(cd.Words(line, a, b, "subtitle"))
    if prod.title:
        words.append(cd.Words(prod.title.replace("／", " "), 0.3, min(3.0, total), "title"))
    sounds = []
    if voiceover is not None:
        sounds.append(cd.Sound(Path(voiceover), 0.0, total, 1.0, "旁白"))
    if music_path is not None and Path(music_path).exists():
        sounds.append(cd.Sound(Path(music_path), 0.0, min(total, cd._sound_seconds(Path(music_path))),
                               0.3 if voiceover is not None else 0.7, "配樂", fade_out=1.0))
    return cd.Timeline(name=f"小言_{Path(out_path).stem}", width=size[0], height=size[1], seconds=total,
                       fps=fps, pieces=pieces, sounds=sounds, words=words,
                       cover=Path(cover_path) if cover_path else None)


def spoken_words(scenes: list, begins: list, per_scene: bool = False) -> list:
    """Every narrated character with the time it is said in the finished film, read from
    each scene's own voice clip (no music under it) where it is placed on the track.
    A short cut from this film used to hear it again over the music, which the voice
    detector took for speech, and its subtitles ran up to a second early or late
    (2026-10-27); what the film itself knows is exact."""
    from app.media import cloud_speech

    out = [[] for _ in scenes]
    for k, sc in enumerate(scenes):
        if sc.voice is None or not str(sc.narration or "").strip() or sc.voice_seconds <= 0 or k >= len(begins):
            continue
        try:
            frames = cloud_speech.voiced_frames(str(sc.voice))
        except Exception:  # noqa: BLE001 - spread over the clip evenly instead
            frames = None
        for a, b, t in cloud_speech.spread_words([(0.0, sc.voice_seconds, sc.narration)], voiced=frames):
            out[k].append((round(begins[k] + a, 2), round(begins[k] + b, 2), t))
    return out if per_scene else [w for ws in out for w in ws]


_UNSPOKEN = re.compile(r"[\s，。！？、；：,.!?;:…~～「」『』（）()／/]")


def _lines_on_words(pieces: list, words: list) -> list:
    """Each subtitle line from when its first word is said to when the next line starts
    (the last to its last word plus a breath); [] when the lines and the words do not
    hold the same characters."""
    if not pieces or not words:
        return []
    chars = []
    for a, b, t in words:
        token = _UNSPOKEN.sub("", str(t))
        for i, ch in enumerate(token):
            share = (b - a) / max(1, len(token))
            chars.append((a + i * share, a + (i + 1) * share, ch))
    flat = [_UNSPOKEN.sub("", p) for p in pieces]
    if "".join(flat) != "".join(c[2] for c in chars):
        return []
    starts, at = [], 0
    for f in flat:
        starts.append(chars[min(at, len(chars) - 1)][0])
        at += len(f)
    out = []
    for i, p in enumerate(pieces):
        end = starts[i + 1] if i + 1 < len(pieces) else chars[-1][1] + 0.25
        out.append((round(starts[i], 3), round(max(end, starts[i] + 0.3), 3), p))
    return out


def sentences_of(words: list) -> list:
    """(start, end, text) sentences from timed words that carry their marks."""
    out, cur = [], []
    for w in words:
        cur.append(w)
        if re.search(r"[。！？!?；;]$", str(w[2])):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return [(ws[0][0], ws[-1][1], "".join(re.sub(r"[，。！？、；：,.!?;:…~～]", "", str(x[2])) for x in ws))
            for ws in out]
