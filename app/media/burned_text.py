"""Does this footage already carry subtitles in its pictures?

A film 小言 made (or anyone's exported video) cut into shorts came back with two layers of
words: the subtitles burned into the source, cropped at the sides by the vertical frame,
and new subtitles over them (2026-10-26, owner had just said the text was too busy). A few
frames' lower bands are read with Windows' own OCR (app.media.ocr, offline); words found
in most of them mean the footage speaks for itself: no second layer, and the whole frame
kept so its own subtitles are not cut off.
"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path
from typing import Optional

_MEMO: dict[tuple, bool] = {}
_CJK_RE = re.compile(r"[一-鿿]")


def _band_with_text(lines: Optional[list], min_cjk: int = 4) -> bool:
    """A subtitle-like line: `min_cjk`+ Chinese characters (or ten letters). The top of a
    street scene is full of short shop signs, so a heading there must be longer."""
    for line in lines or []:
        text = str(line)
        if len(_CJK_RE.findall(text)) >= min_cjk:
            return True
        # A subtitle in English is a sentence (lower-case letters, three words or more); a
        # sign or a form's heading drawn in the picture is not - 「HOME LOAN EVALUATION」 on
        # an AI-drawn document took a short's subtitles away (2026-10-27).
        if (len(re.findall(r"[A-Za-z]", text)) >= 10 and re.search(r"[a-z]", text)
                and len(re.findall(r"[A-Za-z']+", text)) >= 3):
            return True
    return False


def has_burned_subtitles(path: Path, *, start: float = 0.0, end: Optional[float] = None,
                         samples: int = 3, read=None) -> bool:
    """True when most sampled frames carry text in the lower part of the picture."""
    import av

    from app.media import ocr

    path = Path(path)
    # A film 小言 narrated knows whether it burned its words in: no reading needed.
    from app.media import video_transcript as vt

    known = vt.cached(path) if path.exists() else None
    if known and known.get("engine") == "narration" and "burned_captions" in known:
        return bool(known["burned_captions"])
    try:
        key = (str(path), path.stat().st_mtime, round(start, 1), round(end or -1, 1))
    except OSError:
        return False
    if key in _MEMO:
        return _MEMO[key]
    if read is None:
        if not ocr.available():
            return False
        read = ocr.read_lines
    try:
        with av.open(str(path)) as box:
            total = float(box.duration or 0) / 1e6
            stop = min(end or total, total) if total else (end or 0)
            span = max(0.5, stop - start)
            times = [start + span * (k + 1) / (samples + 1) for k in range(samples)]
            stream = box.streams.video[0]
            frames = []
            for t in times:
                box.seek(int(t / stream.time_base), stream=stream, any_frame=False, backward=True)
                for fr in box.decode(video=0):
                    if float(fr.pts * stream.time_base) >= t - 0.05:
                        frames.append(fr.to_image())
                        break
    except Exception:  # noqa: BLE001 - not knowing is "no": the edit goes on as before
        return False
    hits = 0
    with tempfile.TemporaryDirectory(prefix="burned_") as tmp:
        for i, img in enumerate(frames):
            w, h = img.size
            # Subtitles sit low; a film's own headings sit high (a 小言 film's yellow
            # labels were cut to 「形成本」 in its shorts while only the bottom was read).
            for name, box, least in (("low", (0, int(h * 0.6), w, h), 4),
                                     ("high", (0, 0, w, int(h * 0.32)), 6)):
                p = Path(tmp) / f"band{i}_{name}.png"
                img.crop(box).save(p)
                try:
                    if _band_with_text(read(p), least):
                        hits += 1
                        break
                except Exception:  # noqa: BLE001
                    continue
    found = bool(frames) and hits * 2 > len(frames)
    _MEMO[key] = found
    return found
