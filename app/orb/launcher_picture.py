"""The ball draws its rest loop for the startup window (owner, 2026-11-20:
「啟動時的小言球 改成現在的形象」).

The launcher runs before PIL exists, so it cannot draw this ball itself. The ball writes
its own rest animation - in the colour the owner chose - to the data folder whenever its
look changes, and the launcher plays it (app/bootstrap/orb_picture.py).

    python -m app.orb.launcher_picture [--out FILE] [--scale S]
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
from pathlib import Path

from app.bootstrap import orb_picture
from app.orb import layered, render

FRAMES = 90                      # 12 s rest loop -> 7.5 frames a second
VERSION = 1                      # bump when render.LiveOrb's look changes


def screen_scale() -> float:
    if sys.platform != "win32":
        return 1.0
    try:
        user32 = ctypes.windll.user32
        try:
            user32.GetDpiForSystem.restype = ctypes.c_uint
            return max(1.0, user32.GetDpiForSystem() / 96.0)
        except AttributeError:
            return 1.0
    except OSError:
        return 1.0


def _data_root() -> Path:
    return Path(os.environ.get("XIAOYAN_DATA_ROOT") or Path(__file__).resolve().parents[2] / "runtime")


def meta_now() -> dict:
    return {"tint": render.current_tint(), "version": VERSION, "loop_s": render.IDLE_PERIOD}


def up_to_date(path: Path) -> bool:
    meta = orb_picture.read_meta(path)
    if not meta:
        return False
    want = meta_now()
    return all(meta.get(k) == v for k, v in want.items())


def draw(size: int, frames: int = FRAMES) -> list[bytes]:
    hud = render.LiveOrb(size, 2 if size <= 200 else 1)
    return [layered.premultiplied_bgra(f) for f in hud.idle_cycle(frames)]


def write(out: Path | None = None, scale: float | None = None, *, force: bool = False) -> Path | None:
    """Draw and keep the rest loop for this screen's scale; None when already current."""
    size = orb_picture.size_for(screen_scale() if scale is None else scale)
    path = Path(out) if out else _data_root() / orb_picture.file_name(size)
    if not force and up_to_date(path):
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    return orb_picture.write(path, draw(size), size, **meta_now())


def refresh_quietly() -> None:
    """From the ball's own background thread: never let this disturb the ball."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return                       # tests that build a ball do not draw 90 frames each
    try:
        write()
    except Exception:  # noqa: BLE001
        pass


def _tint_from_state() -> None:
    try:
        state = json.loads((_data_root() / "orb_state.json").read_text(encoding="utf-8"))
        render.set_tint(state.get("tint"))
    except (OSError, ValueError, AttributeError):
        pass


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--scale", type=float)
    ap.add_argument("--default-tint", action="store_true", help="the design blue (for the installer)")
    args = ap.parse_args(argv)
    if not args.default_tint:
        _tint_from_state()
    written = write(args.out, args.scale, force=bool(args.out))
    print(written or "up to date")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
