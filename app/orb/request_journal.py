"""The ball's own record of requests it sent and has not yet shown the answer to.

Written BEFORE a request leaves the ball (2026-12-07). Until then the request id lived only
in the sending thread, and was written down only when the ball NOTICED the line drop
(remember_lost_reply): a ball that crashed, was closed or was killed while the server was
working lost the id, and the finished result was never shown.

A row holds only what is needed to ask the server for that one result again - the request
id, the conversation id, when it was sent and how far it got. Never the message, never a
login token, never a key. Rows:

  sending   written before the request left; the server may or may not have it
  accepted  the server said it took it (its first stream event)
  lost      the line dropped after the server took it; the poller asks for the result

A row goes away only after the answer was shown (or what happened to it was said). The
file is replaced whole (temporary file, flushed to disk, then swapped in) and a copy is kept
beside it, so a crash or a power cut in the middle of a write never leaves half a row:
either the old list or the new one is read back.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)

SENDING = "sending"
ACCEPTED = "accepted"
LOST = "lost"
STATES = (SENDING, ACCEPTED, LOST)
MAX_ROWS = 50
_LOCK = threading.RLock()
# Requests this ball process is still waiting on itself: the poller leaves them to the
# thread that sent them (a reply shown twice is as wrong as one never shown).
_LIVE: set[str] = set()
_FIELDS = ("request_id", "conversation_id", "state", "since")


class Journal:
    def __init__(self, path: str | os.PathLike) -> None:
        self.path = Path(path)
        self.copy = self.path.with_name(self.path.name + ".bak")

    # -- reading --------------------------------------------------------------------
    def _read(self, path: Path):
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            raise ValueError("not a list")
        return [self._clean(r) for r in data if isinstance(r, dict) and r.get("request_id")]

    @staticmethod
    def _clean(row: dict) -> dict:
        out = {k: row.get(k) for k in _FIELDS}
        out["request_id"] = str(out["request_id"])
        out["conversation_id"] = str(out.get("conversation_id") or "")
        out["state"] = out["state"] if out.get("state") in STATES else LOST
        try:
            out["since"] = float(out.get("since") or 0.0)
        except (TypeError, ValueError):
            out["since"] = 0.0
        return out

    def rows(self) -> list[dict]:
        """The rows as kept; a damaged file is read from its copy, never half-read.

        A damaged file - the list or its copy - is set aside the first time it is found
        (renamed, never deleted, so what went wrong can still be looked at) and said once in
        the log. Left in place, a damaged copy was read and warned about at every poll, every
        16 s for as long as the ball ran (integrated acceptance, 2026-12-08). The next write
        puts a good list and a good copy back."""
        with _LOCK:
            for path in (self.path, self.copy):
                if not path.exists():
                    continue
                try:
                    return self._read(path)
                except Exception as exc:  # noqa: BLE001 - try the copy
                    logger.warning("request journal %s unreadable (%s), set aside", path.name,
                                   type(exc).__name__)
                    self._set_aside(path)
            return []

    @staticmethod
    def _set_aside(path: Path) -> None:
        aside = path.with_name(f"{path.name}.broken-{int(time.time())}-{secrets.token_hex(2)}")
        try:
            os.replace(path, aside)
        except OSError as exc:
            logger.warning("request journal %s could not be set aside (%s)", path.name, type(exc).__name__)

    # -- writing --------------------------------------------------------------------
    def _write_one(self, path: Path, rows: list[dict]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp-" + secrets.token_hex(4))
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(rows, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            for attempt in range(5):
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.05 * (attempt + 1))
        finally:
            tmp.unlink(missing_ok=True)

    def _save(self, rows: list[dict]) -> bool:
        rows = [self._clean(r) for r in rows][-MAX_ROWS:]
        try:
            self._write_one(self.path, rows)
        except Exception as exc:  # noqa: BLE001 - said in the log; the old list stays whole
            logger.warning("request journal not written (%s)", type(exc).__name__)
            return False
        try:
            self._write_one(self.copy, rows)
        except Exception:  # noqa: BLE001 - the main file is right; the copy is a spare
            pass
        return True

    # -- the steps of one request ------------------------------------------------------
    def begin(self, request_id: str, conversation_id: str, *, now: float | None = None) -> bool:
        """Before the request leaves: keep its id. True when it is kept on disk."""
        if not request_id:
            return False
        with _LOCK:
            _LIVE.add(request_id)
            rows = self.rows()
            if any(r["request_id"] == request_id for r in rows):
                return True
            rows.append({"request_id": request_id, "conversation_id": conversation_id or "",
                         "state": SENDING, "since": time.time() if now is None else now})
            return self._save(rows)

    def mark(self, request_id: str, state: str) -> None:
        if not request_id or state not in STATES:
            return
        with _LOCK:
            rows = self.rows()
            changed = False
            for r in rows:
                if r["request_id"] == request_id and r["state"] != state:
                    r["state"] = state
                    changed = True
            if state == LOST:
                _LIVE.discard(request_id)           # from now on the poller asks for it
                if not any(r["request_id"] == request_id for r in rows):
                    rows.append({"request_id": request_id, "conversation_id": "", "state": LOST,
                                 "since": time.time()})
                    changed = True
            if changed:
                self._save(rows)

    def finish(self, request_id: str) -> None:
        """The answer was shown (or what happened to it was said): forget the row."""
        if not request_id:
            return
        with _LOCK:
            _LIVE.discard(request_id)
            rows = self.rows()
            kept = [r for r in rows if r["request_id"] != request_id]
            if len(kept) != len(rows):
                self._save(kept)

    def waiting(self) -> list[dict]:
        """Rows nobody in this process is waiting on: what the poller asks the server for."""
        with _LOCK:
            return [r for r in self.rows() if r["request_id"] not in _LIVE]

    def forget(self, request_ids) -> None:
        ids = set(request_ids)
        if not ids:
            return
        with _LOCK:
            rows = self.rows()
            kept = [r for r in rows if r["request_id"] not in ids]
            if len(kept) != len(rows):
                self._save(kept)


def hold(request_ids) -> None:
    """These answers are being shown by this process now: the next poll leaves them alone."""
    with _LOCK:
        _LIVE.update(str(r) for r in request_ids if r)


def release(request_id: str) -> None:
    """Nobody in this process will show this answer after all: the poller asks for it."""
    with _LOCK:
        _LIVE.discard(str(request_id or ""))


def live_ids() -> set[str]:
    with _LOCK:
        return set(_LIVE)
