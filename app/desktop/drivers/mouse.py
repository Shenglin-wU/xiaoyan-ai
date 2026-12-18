"""Mouse driver via Win32 SendInput (ctypes).

Coordinate clicking is the LAST-RESORT channel (開發指令 §2). It is provided
here for completeness and for the vision/coordinate fallback, but the desktop
tools prefer window + keyboard + control-text channels.

Movement is direct and deterministic. Until 2026-11-16 there was a 「human」 mode: a
curved, jittered path to the target, random pauses before and during a press - meant to
look like a hand. Removed (owner, M9-B): 小言 does not disguise automation. What stays is
what the interface itself needs:
* `hover` puts the pointer on a point and sends one move, so a page shows controls that
  appear only under the pointer;
* `drag` moves in fixed straight-line steps with the button held, because Windows and
  web pages start a drag only after the pointer has moved past a threshold while down,
  and a drop target needs to see the pointer arrive.
"""

from __future__ import annotations

import sys
import time

_AVAILABLE = sys.platform == "win32"

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
WHEEL_DELTA = 120
# 小言's own label in each event's extra-info word.
from app.runtime.input_gate import OWN_INPUT_TAG as _OWN  # noqa: E402

DRAG_STEPS = 12          # straight-line steps of a drag (enough to pass the drag threshold)
DRAG_STEP_S = 0.015      # fixed time between two steps of a drag


def available() -> bool:
    return _AVAILABLE


def line_points(x0: int, y0: int, x1: int, y1: int, steps: int = DRAG_STEPS) -> list[tuple[int, int]]:
    """Evenly spaced points on the straight line from (x0, y0) to (x1, y1), ending exactly
    on the target. Pure, for tests."""
    steps = max(1, int(steps))
    pts = [(int(round(x0 + (x1 - x0) * i / steps)), int(round(y0 + (y1 - y0) * i / steps)))
           for i in range(1, steps + 1)]
    pts[-1] = (int(x1), int(y1))
    return pts


def _cursor_pos():
    import ctypes

    class _P(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    p = _P()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def _gate():
    from app.runtime import input_gate

    return input_gate


def move(x: int, y: int) -> bool:
    if not _AVAILABLE:
        return False
    import ctypes

    return bool(_gate().dispatch("pointer_move", f"{int(x)},{int(y)}",
                                 lambda: ctypes.windll.user32.SetCursorPos(int(x), int(y))))


def hover(x: int, y: int) -> bool:
    """Put the pointer at (x, y) and send one mouse-move, so the window under it gets a
    move event and shows what appears only under the pointer."""
    if not move(int(x), int(y)):
        return False
    import ctypes

    _gate().dispatch("mouse_hover", f"{int(x)},{int(y)}",
                     lambda: ctypes.windll.user32.mouse_event(MOUSEEVENTF_MOVE, 0, 0, 0, _OWN))
    return True


def click(x: int, y: int) -> bool:
    if not _AVAILABLE:
        return False
    import ctypes

    if not move(int(x), int(y)):
        return False
    # Down and up go out together, as one gated input: never a button left down.
    _press_release(MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, f"left_click {int(x)},{int(y)}")
    return True


# A left click was the whole mouse. Everything else a person does inside software --
# opening a context menu, opening a file, reading further down a list, moving
# something -- had no way to happen at all. These are the rest of it.


def _press_release(down: int, up: int, detail: str = "") -> None:
    import ctypes

    u = ctypes.windll.user32

    def both():
        u.mouse_event(down, 0, 0, 0, _OWN)
        u.mouse_event(up, 0, 0, 0, _OWN)

    _gate().dispatch("mouse_button", detail or f"{down:#x}/{up:#x}", both)


def right_click(x: int, y: int) -> bool:
    """Open the context menu -- half of what Windows software is driven with."""
    if not _AVAILABLE or not move(int(x), int(y)):
        return False
    _press_release(MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, f"right_click {int(x)},{int(y)}")
    return True


def double_click(x: int, y: int) -> bool:
    """Two clicks inside the system double-click time, or it is just two clicks."""
    if not _AVAILABLE or not move(int(x), int(y)):
        return False
    import ctypes

    interval = int(ctypes.windll.user32.GetDoubleClickTime() or 500) / 1000.0
    _press_release(MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, f"double_click 1/2 {int(x)},{int(y)}")
    time.sleep(min(0.06, max(0.01, interval / 6)))
    try:
        _press_release(MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, f"double_click 2/2 {int(x)},{int(y)}")
    except _gate().OwnerInterrupt:
        _gate().sequence_cut("double_click", f"{int(x)},{int(y)}", 1, 2)   # one click went out
        raise
    return True


def scroll(x: int, y: int, notches: int) -> bool:
    """Wheel notches at a point. Positive scrolls up, negative down, as Windows does.

    The pointer is moved there first because the wheel goes to whatever is under the
    cursor, not to the focused window -- scrolling without moving would scroll
    whatever the user happened to leave the mouse on.
    """
    if not _AVAILABLE or not int(notches):
        return False
    if not move(int(x), int(y)):
        return False
    import ctypes

    u = ctypes.windll.user32
    step = 1 if int(notches) > 0 else -1
    total = abs(int(notches))
    done = 0
    try:
        for _ in range(total):
            _gate().dispatch("mouse_wheel", f"{done + 1}/{total}",
                             lambda: u.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, step * WHEEL_DELTA, _OWN))
            done += 1
            time.sleep(0.01)
    except _gate().OwnerInterrupt:
        _gate().sequence_cut("scroll", f"{int(x)},{int(y)}", done, total)
        raise
    return True


def drag(x0: int, y0: int, x1: int, y1: int) -> bool:
    """Press at one point, move, release at another.

    Held down across the move on purpose: sending a click at each end drops whatever
    was being dragged. The move goes in fixed straight-line steps (`line_points`):
    a single jump with the button down never passes the drag threshold, and is ignored.
    """
    if not _AVAILABLE or not move(int(x0), int(y0)):
        return False
    import ctypes

    u = ctypes.windll.user32
    gate = _gate()
    points = line_points(int(x0), int(y0), int(x1), int(y1))
    gate.dispatch("mouse_drag_down", f"{int(x0)},{int(y0)}", lambda: u.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, _OWN))
    moved = 0
    try:
        time.sleep(0.05)
        for px, py in points:
            gate.dispatch("mouse_drag_move", f"{px},{py}", lambda px=px, py=py: u.SetCursorPos(px, py))
            moved += 1
            time.sleep(DRAG_STEP_S)
        time.sleep(0.05)
    except gate.OwnerInterrupt:
        # Cut in the middle: where it was dropped is not known - uncertain, never retried.
        gate.sequence_cut("drag", f"{int(x0)},{int(y0)}->{int(x1)},{int(y1)}", moved + 1, len(points) + 2)
        raise
    finally:
        # The button is always let go, gate or not: a button left down would drag whatever
        # the owner touches next. Recorded as what it is.
        u.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, _OWN)
        gate.released("mouse_drag_up", f"{int(x1)},{int(y1)}")
    return True
