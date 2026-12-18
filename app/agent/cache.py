"""Safe caches (§18) — speed up repeated work without ever faking results.

Rules baked in:
  - Everything is TTL-bounded; nothing is cached forever.
  - A page-structure / locator entry is keyed by snapshot revision, so when the
    page changes the old entry simply isn't found (stale refs never reused).
  - Sensitive/PII payloads are NOT meant for these caches (callers pass only
    structural/transient data); TTLs are short for result caches.
  - The user can clear everything (clear_all → /api/cache/clear).
  - A cache HIT never substitutes for post-execution verification — these speed
    up reads/derivations, not the act/verify step.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Optional, Tuple

_MISS = object()


class TTLCache:
    def __init__(self, ttl_seconds: float, max_entries: int = 256, name: str = "") -> None:
        self.ttl = float(ttl_seconds)
        self.max_entries = int(max_entries)
        self.name = name
        self._store: dict[Any, Tuple[float, Any]] = {}
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get(self, key: Any, now: Optional[float] = None) -> Tuple[bool, Any]:
        now = now if now is not None else time.monotonic()
        with self._lock:
            item = self._store.get(key, _MISS)
            if item is _MISS:
                self.misses += 1
                return False, None
            expires_at, value = item
            if now >= expires_at:
                self._store.pop(key, None)
                self.misses += 1
                return False, None
            self.hits += 1
            return True, value

    def set(self, key: Any, value: Any, now: Optional[float] = None) -> None:
        now = now if now is not None else time.monotonic()
        with self._lock:
            if len(self._store) >= self.max_entries:
                # drop the soonest-to-expire entry (cheap eviction)
                oldest = min(self._store, key=lambda k: self._store[k][0], default=None)
                if oldest is not None:
                    self._store.pop(oldest, None)
            self._store[key] = (now + self.ttl, value)

    def clear(self) -> int:
        with self._lock:
            n = len(self._store)
            self._store.clear()
            return n

    def stats(self) -> dict:
        return {"name": self.name, "entries": len(self._store),
                "hits": self.hits, "misses": self.misses, "ttl": self.ttl}


# Named caches for the targets the brief lists.
SCHEMAS = TTLCache(ttl_seconds=15, max_entries=8, name="tools_schema")
RESULTS = TTLCache(ttl_seconds=120, max_entries=128, name="short_term_results")
PAGE_STRUCTURE = TTLCache(ttl_seconds=300, max_entries=64, name="page_structure")
LOCATOR_STRATEGY = TTLCache(ttl_seconds=600, max_entries=256, name="locator_strategy")
USER_PREFS = TTLCache(ttl_seconds=300, max_entries=16, name="user_prefs")

_ALL = [SCHEMAS, RESULTS, PAGE_STRUCTURE, LOCATOR_STRATEGY, USER_PREFS]


def clear_all() -> dict:
    """Clear every cache; returns how many entries were dropped per cache."""
    return {c.name: c.clear() for c in _ALL}


def all_stats() -> list[dict]:
    return [c.stats() for c in _ALL]
