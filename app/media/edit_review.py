"""An editor's own check of a cut, before and after it is rendered.

「剪完自己檢查」: a high-view film changes something on screen every couple of seconds
and never stacks two things in one place or puts words on a face. These used to be
caught only by a person looking at frames afterwards. Now:

  before rendering  plan_review() lists every moment something changes (a cut, a new
                    framing, a picture or line appearing, a subtitle swap in a fast
                    style) and fills any stretch longer than MAX_STILL seconds with a
                    slow push-in; it checks the on-screen pieces against each other and
                    against faces, and moves a picture that lands on text
  after rendering   measure_output() reads the finished film's own frames (how much
                    each second changes) and reports the longest still stretch, so the
                    reply states what was measured, not what was planned
"""

from __future__ import annotations

from pathlib import Path

MAX_STILL = 3.0          # seconds a short video may sit without a visual change
_MOVING = ("zoom_slow", "shake", "zoom_punch", "pulse")   # the picture keeps moving while these run


def change_times(cuts, effects, stickers, overlays, captions, *, title_seconds: float = 0.0,
                 fast_captions: bool = False, total: float) -> list[float]:
    """Every moment something visibly changes, sorted."""
    t = [0.0, total] + [float(c) for c in cuts]
    for e in effects:
        t.append(float(e.start))
        if getattr(e, "end", None) is not None:
            t.append(float(e.end))
            if getattr(e, "kind", "") in _MOVING:
                # A slow push-in is movement the whole time it runs, not one moment.
                k = float(e.start) + 1.0
                while k < float(e.end):
                    t.append(k)
                    k += 1.0
    t += [float(s.start) for s in stickers] + [float(o.start) for o in overlays]
    if title_seconds:
        t.append(title_seconds)
    if fast_captions:
        t += [float(c.start) for c in captions]
    else:
        t += [float(c.start) for c in captions if getattr(c, "anim", "") in ("slam", "pop") or c.size in
              ("huge", "giant", "hook")]
    return sorted(x for x in t if 0 <= x <= total)


def still_stretches(times: list[float], longest: float = MAX_STILL) -> list[tuple[float, float]]:
    """Gaps between changes longer than `longest`."""
    return [(a, b) for a, b in zip(times, times[1:]) if b - a > longest]


def boxes_overlap(a, b) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def sticker_box(st, aspect: float) -> tuple:
    """The frame fraction a sticker covers (the size is of the width). Pictures are taken
    as square; an animated card has its own shape - a wide number card read as a square
    half the frame tall 「landed on words」 every time and was moved to the top, where the
    next card was moved too."""
    from app.media import video_effects as fx

    x, y = fx._position(st.position)
    w = float(st.size)
    shape = 1.0
    if getattr(st, "frames", None):
        try:
            from PIL import Image

            with Image.open(st.frames[-1]) as last:
                shape = last.height / max(1, last.width)
        except OSError:
            shape = 1.0
    h = w * aspect * shape
    return (x - w / 2, y - h / 2, w, h)


_TEXT_BANDS = {"top": (0.04, 0.24), "upper": (0.18, 0.38), "center": (0.40, 0.60), "chest": (0.48, 0.62),
               "lower": (0.64, 0.76), "bottom": (0.80, 0.94)}


def text_box(cap) -> tuple:
    a, b = _TEXT_BANDS.get(cap.position, (0.80, 0.94))
    return (0.07, a, 0.86, b - a)


def plan_review(plan, captions, cuts, total: float, size: tuple[int, int], faces=()) -> dict:
    """Fix what can be fixed before rendering; return what was found and done."""
    from app.media import video_effects as fx

    aspect = size[0] / size[1]
    found = {"filled": [], "moved": [], "overlaps": []}
    # Pictures that would land on words (a subtitle or a callout) move up, then down.
    texts = [c for c in captions if c.end is not None]
    for st in plan.stickers:
        end = st.end if st.end is not None else total
        box = sticker_box(st, aspect)
        clash = [c for c in texts if c.start < end and st.start < c.end and boxes_overlap(box, text_box(c))]
        if not clash:
            continue
        x, y = fx._position(st.position)
        # Other pictures on screen at the same time: a move must not land on one of them.
        beside = [sticker_box(o, aspect) for o in plan.stickers if o is not st
                  and o.start < end and st.start < (o.end if o.end is not None else total)]
        for ny in (0.18, 0.30, 0.45):
            trial = (x - box[2] / 2, ny - box[3] / 2, box[2], box[3])
            if not any(boxes_overlap(trial, text_box(c)) for c in clash) and \
                    not any(boxes_overlap(trial, f) for f in faces or ()) and \
                    not any(boxes_overlap(trial, o) for o in beside):
                st.position = f"{x:.2f},{ny:.2f}"
                found["moved"].append(round(st.start, 1))
                break
        else:
            found["overlaps"].append(round(st.start, 1))
    # No stretch without a change: a slow push-in fills it (it reads as movement).
    fast = plan.caption_style in ("viral", "pop", "karaoke")
    times = change_times(cuts, plan.effects, plan.stickers, plan.overlays, captions,
                         title_seconds=plan.title_seconds if plan.title else 0.0, fast_captions=fast, total=total)
    # (Not on a steady film: footage moves by itself and a photo has its own slow move;
    # the push-in grew and snapped back where the stretch ended, often mid-shot.)
    for a, b in ([] if plan.steady else still_stretches(times)):
        plan.effects = list(plan.effects) + [fx.Effect("zoom_slow", a + 0.1, b, strength=0.7, focus=plan.focus)]
        found["filled"].append((round(a, 1), round(b, 1)))
    return found


def measure_output(path: Path) -> dict:
    """How the finished film actually moves: per-second picture change, and the
    longest run of seconds in which almost nothing changed."""
    from app.media import video_analysis

    try:
        scores = video_analysis.frame_scores(Path(path))
    except Exception:  # noqa: BLE001 - an unreadable result is reported by the caller's own checks
        return {}
    motion = scores.get("motion") or []
    longest = run = 0
    for m in motion[1:]:
        run = run + 1 if m < 0.8 else 0
        longest = max(longest, run)
    return {"longest_still_s": longest, "seconds": len(motion)}
