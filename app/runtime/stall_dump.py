"""When the server stops answering, write down what it was doing.

Another computer (2026-11-15): the API went silent at about 20:50 - its health probe timed
out for three minutes, the owner's question at 20:52 never reached the router, and the log
held nothing between 20:40 and the restart, so why it froze could not be told. A tick
on the event loop marks it alive each second; a thread outside the loop notices when the
ticks stop for STALL_S and writes every thread's stack into the log (once per stall).
Read-only and cheap: nothing is stopped or restarted here (the supervisor does that).
"""
from __future__ import annotations

import asyncio
import faulthandler
import io
import logging
import sys
import threading
import time

logger = logging.getLogger("app.runtime.stall")

STALL_S = 30.0
CHECK_EVERY_S = 5.0
_LAST_TICK = {"at": time.monotonic()}
_STARTED = {"done": False}


async def _tick() -> None:
    while True:
        _LAST_TICK["at"] = time.monotonic()
        await asyncio.sleep(1.0)


def stacks() -> str:
    """Every thread's stack, as faulthandler writes it."""
    buf = io.StringIO()
    try:
        import tempfile

        with tempfile.TemporaryFile("w+", encoding="utf-8") as f:   # faulthandler needs a real file
            faulthandler.dump_traceback(file=f, all_threads=True)
            f.seek(0)
            buf.write(f.read())
    except Exception as exc:  # noqa: BLE001
        frames = sys._current_frames()                              # the plain way, as a fallback
        import traceback

        for ident, frame in frames.items():
            buf.write(f"Thread {ident}:\n" + "".join(traceback.format_stack(frame)) + "\n")
        buf.write(f"(faulthandler: {type(exc).__name__})\n")
    return buf.getvalue()


def _watch() -> None:
    reported = False
    while True:
        time.sleep(CHECK_EVERY_S)
        silent = time.monotonic() - _LAST_TICK["at"]
        if silent >= STALL_S and not reported:
            reported = True
            try:
                from app.runtime import machine_load

                load = machine_load.describe()
            except Exception:  # noqa: BLE001
                load = "unknown"
            logger.error("event loop has not run for %.0f s (%s) - every thread's stack follows:\n%s",
                         silent, load, stacks()[:20000])
        elif silent < STALL_S:
            reported = False


def start() -> None:
    """Called from the server's startup, inside the running event loop."""
    if _STARTED["done"]:
        return
    _STARTED["done"] = True
    asyncio.get_running_loop().create_task(_tick())
    threading.Thread(target=_watch, name="xiaoyan-stall-dump", daemon=True).start()
