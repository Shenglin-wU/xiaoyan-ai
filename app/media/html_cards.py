"""Animated info cards written in HTML / CSS and rendered to frames with transparency.

From the auto-edit-workspace review (2026-11-10, the owner chose it): its cards are HTML /
CSS animations rendered to video (HyperFrames: headless Chrome seeks each frame), and they
move like a designer's motion graphics, where 小言's storyboard drew text with Pillow. 小言
already ships Chromium for its own browser work (Playwright, the same way office.py renders
a PDF), so no Node.js is added: the card is loaded once, every CSS animation is paused and
set to the frame's time (document.getAnimations()), and the page is captured with a
transparent background. Only the animated opening is captured; the last frame holds.

The look comes from the film, not a template: its accent colour, its typeface role and the
words decide the card. Kinds (storyboard beats the model writes):

  steps    a process: numbered steps arrive one after another along a line that draws
  compare  before / after: two panels slide in, an arrow between them
  quote    words worth keeping: a large mark, the lines rise in one by one
  stat     a number that counts up to its value, with what it measures under it
  chapter  a section title: a bar sweeps across, the title rises

`render()` returns the frame files (RGBA PNG); the editor shows them as a Sticker with
`frames` (video_effects.put_sticker) on the film's clock.
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import os
import shutil
import threading
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

KINDS = ("steps", "compare", "quote", "stat", "chapter")
FPS = 30
ANIM_SECONDS = 1.6                     # captured; the rest of the beat holds the last frame
CARD_WIDTH = 900                       # px the card is drawn at; the editor scales it

# Typeface roles (design.py) to the Windows fonts a browser can use.
_FONTS = {"黑體": "'Microsoft JhengHei', sans-serif", "細黑": "'Microsoft JhengHei Light', 'Microsoft JhengHei', sans-serif",
          "粗黑": "'Microsoft JhengHei', sans-serif", "明體": "'PMingLiU', 'MingLiU', serif",
          "楷體": "'DFKai-SB', 'BiauKai', serif"}


def _esc(text) -> str:
    return html.escape(str(text or "").strip())


def _hex(color: str, fallback: str = "#FFB703") -> str:
    c = str(color or "").strip()
    if len(c) == 7 and c.startswith("#"):
        return c
    if len(c) == 6 and all(ch in "0123456789abcdefABCDEF" for ch in c):
        return "#" + c
    return fallback


_BASE_CSS = """
* { margin: 0; padding: 0; box-sizing: border-box; }
html, body { background: transparent; }
body { width: @W@px; font-family: @FONT@; color: #FFFFFF; padding: 24px; }
.card { background: rgba(14, 18, 28, 0.72); border-radius: 26px; padding: 30px 36px;
        border-left: 8px solid @ACCENT@; box-shadow: 0 18px 40px rgba(0,0,0,0.35); }
.accent { color: @ACCENT@; }
@keyframes rise { from { opacity: 0; transform: translateY(26px); } to { opacity: 1; transform: none; } }
@keyframes pop { 0% { opacity: 0; transform: scale(0.6); } 70% { opacity: 1; transform: scale(1.06); }
                 100% { opacity: 1; transform: scale(1); } }
@keyframes slideL { from { opacity: 0; transform: translateX(-60px); } to { opacity: 1; transform: none; } }
@keyframes slideR { from { opacity: 0; transform: translateX(60px); } to { opacity: 1; transform: none; } }
@keyframes grow { from { transform: scaleY(0); } to { transform: scaleY(1); } }
@keyframes sweep { from { transform: scaleX(0); } to { transform: scaleX(1); } }
@keyframes fadein { from { opacity: 0; } to { opacity: 1; } }
"""


def _steps(data: dict) -> str:
    items = [str(x) for x in (data.get("items") or []) if str(x).strip()][:5] or [str(data.get("text") or "")]
    gap = min(0.28, 1.1 / max(1, len(items)))
    rows = "".join(
        f"<div class='row' style='animation: rise .45s cubic-bezier(.2,.8,.2,1) {0.15 + i * gap:.2f}s both'>"
        f"<div class='dot' style='animation: pop .4s ease-out {0.15 + i * gap:.2f}s both'>{i + 1}</div>"
        f"<div class='txt'>{_esc(x)}</div></div>" for i, x in enumerate(items))
    title = f"<div class='title' style='animation: fadein .3s both'>{_esc(data.get('title'))}</div>" \
        if data.get("title") else ""
    return (f"<div class='card'>{title}<div class='steps'><div class='line'></div>{rows}</div></div>"
            "<style>.title{font-size:40px;font-weight:700;margin-bottom:18px}"
            ".steps{position:relative}.line{position:absolute;left:27px;top:18px;bottom:18px;width:4px;"
            "background:var(--accent);transform-origin:top;animation:grow 1.1s ease-out .1s both;opacity:.6}"
            ".row{display:flex;align-items:center;margin:14px 0;position:relative}"
            ".dot{width:58px;height:58px;border-radius:50%;background:var(--accent);color:#14181F;"
            "font-weight:800;font-size:30px;display:flex;align-items:center;justify-content:center;flex:none}"
            ".txt{font-size:38px;font-weight:600;margin-left:22px;line-height:1.25}</style>")


def _compare(data: dict) -> str:
    left, right = data.get("before") or data.get("left") or "", data.get("after") or data.get("right") or ""
    lt, rt = data.get("before_label") or "之前", data.get("after_label") or "之後"
    return ("<div class='grid'>"
            f"<div class='card side' style='animation: slideL .5s cubic-bezier(.2,.8,.2,1) .05s both;"
            f"border-left-color:#8A94A6'><div class='lab'>{_esc(lt)}</div><div class='val'>{_esc(left)}</div></div>"
            "<div class='arrow' style='animation: pop .4s ease-out .45s both'>➜</div>"
            f"<div class='card side' style='animation: slideR .5s cubic-bezier(.2,.8,.2,1) .3s both'>"
            f"<div class='lab accent'>{_esc(rt)}</div><div class='val'>{_esc(right)}</div></div></div>"
            "<style>.grid{display:flex;align-items:stretch;gap:18px}.side{flex:1;padding:26px 26px}"
            ".lab{font-size:30px;font-weight:700;opacity:.85;margin-bottom:10px}"
            ".val{font-size:40px;font-weight:700;line-height:1.25}"
            ".arrow{align-self:center;font-size:56px;color:var(--accent);font-weight:900}</style>")


def _quote(data: dict) -> str:
    text = str(data.get("text") or "")
    lines = [ln for ln in text.replace("／", "\n").split("\n") if ln.strip()] or [text]
    body = "".join(f"<div class='ln' style='animation: rise .5s cubic-bezier(.2,.8,.2,1) {0.25 + i * 0.22:.2f}s both'>"
                   f"{_esc(ln)}</div>" for i, ln in enumerate(lines[:4]))
    who = (f"<div class='who' style='animation: fadein .4s {0.4 + len(lines) * 0.22:.2f}s both'>— {_esc(data.get('by'))}</div>"
           if data.get("by") else "")
    return (f"<div class='card q'><div class='mark' style='animation: pop .45s ease-out both'>“</div>{body}{who}</div>"
            "<style>.q{position:relative;padding-top:56px}.mark{position:absolute;left:26px;top:-24px;"
            "font-size:150px;color:var(--accent);font-family:Georgia,serif;line-height:1}"
            ".ln{font-size:44px;font-weight:700;line-height:1.3}.who{margin-top:16px;font-size:30px;opacity:.85}</style>")


def _stat(data: dict) -> str:
    try:
        value = float(str(data.get("value") if data.get("value") is not None else data.get("to")).replace(",", ""))
    except (TypeError, ValueError):
        value = 0.0
    # CSS counts whole numbers only: the whole part counts up, a decimal appears as it lands.
    scaled = int(abs(value))
    frac = "" if value.is_integer() else f"{abs(value):.1f}".split(".")[1]
    sign = "-" if value < 0 else ""
    unit = _esc(data.get("unit") or data.get("suffix") or "")
    label = _esc(data.get("label") or data.get("text") or "")
    tail = f"<span style='animation: fadein .15s 1.05s both'>.{frac}</span>" if frac else ""
    # The number is what the card is for: as large as its digits allow (「1380 萬」 sat small
    # in the middle of a wide bar, its label too small to read on a phone).
    digits = len(str(scaled)) + (1 + len(frac) if frac else 0) + len(sign)
    px = 190 if digits <= 4 else (150 if digits <= 6 else 120)
    return ("<div class='card s'>"
            f"<div class='num accent'>{sign}<span class='c'></span>{tail}"
            f"<span class='u'>{unit}</span></div>"
            f"<div class='lab' style='animation: rise .45s ease-out .5s both'>{label}</div></div>"
            "<style>@property --n { syntax: '<integer>'; inherits: false; initial-value: 0; }"
            f".c{{--n:{scaled};counter-reset:n var(--n);animation:count 1.1s cubic-bezier(.15,.8,.2,1) both}}"
            f"@keyframes count{{from{{--n:0}}to{{--n:{scaled}}}}}"
            ".c::after{content:counter(n)}"
            f".s{{text-align:center}}.num{{font-size:{px}px;font-weight:900;line-height:1.05}}"
            f".u{{font-size:{int(px * 0.45)}px;margin-left:8px}}"
            ".lab{font-size:46px;font-weight:600;margin-top:6px}</style>")


def _chapter(data: dict) -> str:
    return ("<div class='ch'>"
            "<div class='bar' style='animation: sweep .55s cubic-bezier(.7,0,.2,1) both'></div>"
            f"<div class='no' style='animation: fadein .3s .25s both'>{_esc(data.get('number') or '')}</div>"
            f"<div class='t' style='animation: rise .5s cubic-bezier(.2,.8,.2,1) .35s both'>{_esc(data.get('text'))}</div>"
            "</div><style>.ch{position:relative;padding:22px 30px}"
            ".bar{position:absolute;inset:0;background:rgba(14,18,28,.72);border-radius:20px;"
            "border-bottom:8px solid var(--accent);transform-origin:left}"
            ".no{position:relative;font-size:32px;font-weight:800;color:var(--accent)}"
            ".t{position:relative;font-size:56px;font-weight:900;line-height:1.2}</style>")


_BUILDERS = {"steps": _steps, "compare": _compare, "quote": _quote, "stat": _stat, "chapter": _chapter}


def page(kind: str, data: dict, *, accent: str = "", font: str = "", width: int = CARD_WIDTH) -> str:
    """The card's whole HTML page."""
    css = (_BASE_CSS.replace("@W@", str(int(width))).replace("@FONT@", _FONTS.get(font or "", _FONTS["黑體"]))
           .replace("@ACCENT@", _hex(accent)))
    body = _BUILDERS[kind](data)
    return (f"<!doctype html><html><head><meta charset='utf-8'><style>{css}"
            f":root{{--accent:{_hex(accent)}}}</style></head><body><div id='card'>{body}</div></body></html>")


LOOK_VERSION = 2                       # bump when a card's HTML / CSS changes (cached frames)
KEEP_CARDS = 40                        # cached cards kept (each ~48 PNG, 1 MB)
# What each card is drawn from. When it appears (`at`, `start`, `seconds`) is not part of
# its look: the same card moved to another moment was drawn again.
_DRAWN_FROM = {"steps": ("items", "text", "title"),
               "compare": ("before", "left", "after", "right", "before_label", "after_label"),
               "quote": ("text", "by"), "stat": ("value", "to", "unit", "suffix", "label", "text"),
               "chapter": ("number", "text")}
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _prune(out_dir: Path, keep: int = KEEP_CARDS) -> None:
    """Only the cards used most recently stay: nothing else ever removed them."""
    try:
        folders = sorted((p for p in Path(out_dir).glob("card_*") if p.is_dir()),
                         key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return
    for old in folders[keep:]:
        shutil.rmtree(old, ignore_errors=True)


def render(kind: str, data: dict, out_dir: Path, *, accent: str = "", font: str = "",
           seconds: float = ANIM_SECONDS, fps: int = FPS) -> Optional[list[Path]]:
    """RGBA PNG frames of the card's animation (cached by content), or None when the card
    cannot be drawn (no Chromium) - the beat is then left off, said in the reply."""
    if kind not in _BUILDERS:
        return None
    drawn = {f: data.get(f) for f in _DRAWN_FROM[kind] if data.get(f) not in (None, "", [])}
    key = hashlib.sha1(json.dumps([LOOK_VERSION, kind, drawn, accent, font, seconds, fps], ensure_ascii=False,
                                  sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]
    folder = Path(out_dir) / f"card_{kind}_{key}"
    n = max(1, int(round(seconds * fps)))
    with _LOCKS_GUARD:
        lock = _LOCKS.setdefault(folder.name, threading.Lock())
    # The same card twice in one storyboard is drawn once (two renders wrote the same files).
    with lock:
        done = sorted(folder.glob("f*.png"))
        if len(done) == n:
            try:
                os.utime(folder)                       # used now: it stays when old cards go
            except OSError:
                pass
            return done
        frames = _draw(kind, data, folder, n, accent=accent, font=font, seconds=seconds, fps=fps)
    if frames:
        _prune(Path(out_dir))
    return frames


def _draw(kind: str, data: dict, folder: Path, n: int, *, accent: str, font: str,
          seconds: float, fps: int) -> Optional[list[Path]]:
    folder.mkdir(parents=True, exist_ok=True)
    try:
        from playwright.sync_api import sync_playwright
    except Exception:  # noqa: BLE001
        return None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                tab = browser.new_page(viewport={"width": CARD_WIDTH + 48, "height": 1400},
                                       device_scale_factor=1)
                tab.set_content(page(kind, data, accent=accent, font=font), wait_until="load")
                tab.evaluate("document.fonts && document.fonts.ready")
                seek = "t => document.getAnimations().forEach(a => { a.pause(); a.currentTime = t; })"
                # One fixed box for every frame, measured on the finished card (with room
                # for the shadow): a box per frame would make the card jitter as it moves.
                tab.evaluate(seek, 1000.0 * seconds + 2000)
                box = tab.locator("#card").bounding_box()
                if not box:
                    return None
                margin = 24
                clip = {"x": max(0.0, box["x"] - margin), "y": max(0.0, box["y"] - margin),
                        "width": box["width"] + 2 * margin, "height": box["height"] + 2 * margin}
                frames = []
                for i in range(n):
                    tab.evaluate(seek, 1000.0 * i / fps)
                    target = folder / f"f{i:03d}.png"
                    tab.screenshot(path=str(target), omit_background=True, clip=clip)
                    frames.append(target)
                return frames
            finally:
                browser.close()
    except Exception as exc:  # noqa: BLE001 - a card that cannot be drawn is left off
        logger.warning("html card not rendered (%s): %s", kind, type(exc).__name__)
        return None
