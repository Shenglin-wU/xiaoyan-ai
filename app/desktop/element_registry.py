"""Per-snapshot desktop element registry.

Each desktop_snapshot assigns a stable per-snapshot ref (d1, d2 …) to each
operable control and bumps a revision, so a later action that names a ref can be
checked against the current snapshot (a revision mismatch is rejected rather
than acting on a stale element). Mirrors the browser snapshot's ref discipline.
"""

from __future__ import annotations

import threading


class ElementRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._revision = 0
        self._by_ref: dict[str, dict] = {}
        self._window_handle = ""

    def store(self, window_handle: str, controls: list[dict]) -> tuple[int, list[dict]]:
        with self._lock:
            self._revision += 1
            self._window_handle = window_handle
            self._by_ref = {}
            tagged = []
            for i, c in enumerate(controls, start=1):
                ref = f"d{i}"
                rec = dict(c)
                rec["ref"] = ref
                self._by_ref[ref] = rec
                tagged.append(rec)
            return self._revision, tagged

    def resolve(self, ref: str, revision: int | None) -> tuple[dict | None, str]:
        with self._lock:
            if revision is not None and revision != self._revision:
                return None, "stale_revision"
            rec = self._by_ref.get(ref)
            if rec is None:
                return None, "ref_not_found"
            return rec, "ok"

    @property
    def revision(self) -> int:
        return self._revision
