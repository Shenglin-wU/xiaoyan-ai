"""Why the orb went away - written down, locally.

The orb runs under pythonw: there is no console, so an uncaught error in a thread, an
error in a Tk callback and a native crash all used to vanish without a word. And the
three ways to close it on purpose (the ball's menu, the tray's menu, an update) all wrote
the same 「clean shutdown」, so a report of 「小言球自己消失」 (owner, 2026-11-21) could not
say which one had happened.

`DATA_ROOT/logs/orb.log` gets one line per start and per exit with its reason, and the
traceback of any error nothing else caught (messages through problem_reporting.scrub_text;
the file never leaves the computer). A native crash is written by faulthandler to
`orb_fault.log`. Both files are cut back when they grow past MAX_BYTES.
"""

from __future__ import annotations

import datetime as dt
import faulthandler
import os
import sys
import threading
import traceback
from pathlib import Path
from typing import Optional

MAX_BYTES = 1_000_000
_FAULT_FILE = None
_LOCK = threading.Lock()
_EXIT_NOTED = False


def _logs() -> Path:
    from app import paths

    p = Path(paths.LOGS_PATH)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _trim(path: Path) -> None:
    try:
        if path.stat().st_size > MAX_BYTES:
            data = path.read_bytes()[-MAX_BYTES // 2:]
            path.write_bytes(data[data.find(b"\n") + 1:])
    except OSError:
        pass


def _scrub(text: str) -> str:
    try:
        from app.runtime import problem_reporting

        return problem_reporting.scrub_text(text)
    except Exception:  # noqa: BLE001 - writing the reason down must never fail the exit
        return text


def write(line: str) -> None:
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        path = _logs() / "orb.log"
        with _LOCK:
            _trim(path)
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{stamp} pid={os.getpid()} {line}\n")
    except Exception:  # noqa: BLE001
        pass


def error(where: str, exc_type, exc_value, tb) -> None:
    text = "".join(traceback.format_exception(exc_type, exc_value, tb))
    write(f"error in {where}: {_scrub(text).rstrip()}")


def exited(reason: str) -> None:
    """The orb is closing, and why. Only the first reason counts."""
    global _EXIT_NOTED
    if _EXIT_NOTED:
        return
    _EXIT_NOTED = True
    write(f"exit reason={reason}")


def start(*, previous_unclean: Optional[bool] = None) -> None:
    """Record this start and catch what would otherwise vanish."""
    global _FAULT_FILE, _EXIT_NOTED
    _EXIT_NOTED = False
    write("start" + ("" if previous_unclean is None else
                     f" previous_run={'did_not_close_cleanly' if previous_unclean else 'closed_cleanly'}"))
    try:
        path = _logs() / "orb_fault.log"
        _trim(path)
        _FAULT_FILE = open(path, "a", encoding="utf-8")
        _FAULT_FILE.write(f"--- {dt.datetime.now():%Y-%m-%d %H:%M:%S} pid={os.getpid()} start\n")
        _FAULT_FILE.flush()
        faulthandler.enable(file=_FAULT_FILE, all_threads=True)
    except Exception:  # noqa: BLE001
        pass
    sys.excepthook = lambda t, v, tb: error("main", t, v, tb)

    def _thread_hook(args):
        if args.exc_type is SystemExit:
            return
        name = getattr(args.thread, "name", "?")
        error(f"thread {name}", args.exc_type, args.exc_value, args.exc_traceback)

    threading.excepthook = _thread_hook
