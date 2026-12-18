"""Work asked for twice in one turn is done once.

Measured on the path of one chat turn (2026-11-11): the same sentence was classified by
`task_complexity.classify` 12 times and by `routine_intent.classify` 41-48 times, each
classification re-read every installed skill from disk and asked the settings table for
the assistant's name again - about 130 ms of a 255 ms turn before the model was called,
growing with the number of skills. Nothing was wrong with any single call; several
modules each ask the same question of the same sentence.

A turn opens a memo for its own thread (`begin` / `end`, from the router's turn core);
`once(name, key, compute)` then answers a repeated question from it. Outside a turn it
simply computes - tests and background jobs see no memo at all.

What keeps it honest:
- `forget()` is called whenever something was DONE (a tool ran, a setting was written,
  a skill was saved): what was read before may no longer be true.
- an answer is also only kept for `KEEP_S`, so a change made some other way is seen
  within a moment even in the middle of a long turn;
- a write on ANOTHER thread (the orb posting a switch while a turn runs) is seen through
  a process-wide counter.
- `keep=True` is for what a tool call cannot change (which tools are on offer).
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Hashable

KEEP_S = 1.0
KEEP_LONG_S = 20.0

_LOCAL = threading.local()
_CHANGES = 0                      # bumped by forget(), read by every thread's memo
_MISSING = object()


def begin() -> None:
    depth = getattr(_LOCAL, "depth", 0)
    if depth == 0:
        _LOCAL.store = {}
        _LOCAL.kept = {}
        _LOCAL.seen = _CHANGES
    _LOCAL.depth = depth + 1


def end() -> None:
    depth = getattr(_LOCAL, "depth", 0) - 1
    _LOCAL.depth = max(0, depth)
    if depth <= 0:
        _LOCAL.store = None
        _LOCAL.kept = None


def active() -> bool:
    return getattr(_LOCAL, "store", None) is not None


def forget() -> None:
    """Something was done: answers read before it are asked again (every thread's)."""
    global _CHANGES
    _CHANGES += 1


def once(name: str, key: Hashable, compute: Callable[[], Any], *, keep: bool = False) -> Any:
    store = getattr(_LOCAL, "kept" if keep else "store", None)
    if store is None:
        return compute()
    if not keep and getattr(_LOCAL, "seen", 0) != _CHANGES:
        store.clear()
        _LOCAL.seen = _CHANGES
    now = time.monotonic()
    try:
        found = store.get((name, key), _MISSING)
    except TypeError:                         # an unhashable key: not memoised
        return compute()
    if found is not _MISSING and now - found[0] <= (KEEP_LONG_S if keep else KEEP_S):
        return found[1]
    value = compute()
    store[(name, key)] = (now, value)
    return value
