"""Process-local per-session caches shared by the router and its extracted feature
modules (router_news, …).

Holding them here lets feature modules import the SAME dict objects without importing
`router.py` — imports stay one-directional (router → feature module → router_state), so
there is no import cycle. Cleared on restart, which is fine for within-session continuity;
no DB migration.
"""

from __future__ import annotations

import time


class _Recent(dict):
    """A per-conversation dict whose entries are forgotten after `ttl` seconds.

    A news list on Monday was still what 「第二個」 or a bare 「開」 opened on Wednesday
    in the same orb conversation: these follow-ups mean the list just shown, and
    nothing cleared it. At most `cap` conversations are kept."""

    def __init__(self, ttl: float, cap: int = 200):
        super().__init__()
        self._ttl, self._cap, self._at = ttl, cap, {}

    def __setitem__(self, key, value):
        if key not in self and len(self) >= self._cap:
            oldest = min(self._at, key=self._at.get)
            self.pop(oldest, None)
        super().__setitem__(key, value)
        self._at[key] = time.time()

    def _fresh(self, key) -> bool:
        if dict.__contains__(self, key) and time.time() - self._at.get(key, 0) > self._ttl:
            super().pop(key, None)
            self._at.pop(key, None)
        return dict.__contains__(self, key)

    def get(self, key, default=None):
        return super().get(key, default) if self._fresh(key) else default

    def __contains__(self, key):
        return self._fresh(key)

    def __getitem__(self, key):
        if not self._fresh(key):
            raise KeyError(key)
        return super().__getitem__(key)

    def pop(self, key, *default):
        self._at.pop(key, None)
        return super().pop(key, *default)


# Last ranked candidate set per conversation, so an elliptical follow-up 「第N個」 can be
# resolved without a DB migration. Forgotten after an hour.
LAST_CANDIDATES: dict[str, list] = _Recent(3600)

# Pending 「{label}沒有找到…要不要找近期的?」 widen offers, per conversation (時間範圍誠實).
PENDING_WIDEN: dict[str, dict] = _Recent(3600)
