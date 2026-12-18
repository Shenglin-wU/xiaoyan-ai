"""What each scenario of a live evaluation found, saved the moment it is known (2026-11-29).

The third read-only session read the first page in full and then stopped at the owner's
mouse; the runner only returned results at the very end, so the finished read was thrown away
with the rest. Here every scenario's result is written to disk - whole or not at all
(app/files/atomic) - BEFORE the runner goes on to the next part, and a write that fails stops
the run instead of going on with nothing saved.

A scenario is in one of four states:

  completed      every part of it ran and was saved;
  partial        some parts were saved, then the run stopped (the owner, a failure);
  interrupted    it had started, and the run stopped before any part of it was saved;
  not_attempted  the run never reached it.

Only a completed scenario may count toward the results (`counts_toward_results`); a partial
or interrupted one keeps what it saw, marked as not counting. While a scenario runs, the file
already says partial / interrupted (with `running: true`), so a run cut off by a crash never
leaves a scenario that reads as completed.

Nothing here judges pass or fail: whether a completed scenario's observations are what they
should be is read from them; a scenario that did not complete is never a pass.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

COMPLETED, PARTIAL, INTERRUPTED, NOT_ATTEMPTED = "completed", "partial", "interrupted", "not_attempted"
STATES = (COMPLETED, PARTIAL, INTERRUPTED, NOT_ATTEMPTED)


class ResultsNotSaved(Exception):
    """The results file could not be written: the run stops here, nothing after it runs."""


class Recorder:
    def __init__(self, path, scenarios, *, run_info: dict | None = None, writer=None):
        """`scenarios`: [(id, title, [part, ...])] in the order they run."""
        self.path = Path(path)
        self._write = writer or self._atomic_write
        self.data = {"run": dict(run_info or {}), "saved_at": "", "stopped": "", "scenarios": {}}
        self.order = []
        for sid, title, parts in scenarios:
            self.order.append(sid)
            self.data["scenarios"][sid] = {"title": title, "parts_planned": list(parts), "parts": {},
                                           "state": NOT_ATTEMPTED, "running": False,
                                           "counts_toward_results": False}
        if self.path.exists():
            raise ResultsNotSaved(f"results_file_exists:{self.path.name}")     # never overwritten
        self._save()

    @staticmethod
    def _atomic_write(path: Path, text: str) -> None:
        from app.files import atomic

        atomic.write_text(path, text)

    def _save(self) -> None:
        self.data["saved_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self.data["summary"] = self.summary()
        try:
            self._write(self.path, json.dumps(self.data, ensure_ascii=False, indent=1, default=str))
        except Exception as exc:  # noqa: BLE001 - said as what it is; the run stops
            raise ResultsNotSaved(f"{type(exc).__name__}: {str(exc)[:120]}") from exc

    def _sc(self, sid: str) -> dict:
        if sid not in self.data["scenarios"]:
            raise KeyError(sid)
        return self.data["scenarios"][sid]

    @staticmethod
    def _unfinished_state(sc: dict) -> str:
        return PARTIAL if sc["parts"] else INTERRUPTED

    def start(self, *sids: str) -> None:
        for sid in sids:
            sc = self._sc(sid)
            if sc["state"] != NOT_ATTEMPTED:
                raise ValueError(f"scenario_started_twice:{sid}")    # nothing is run again
            sc["running"] = True
            sc["state"] = self._unfinished_state(sc)
            sc["started"] = time.strftime("%H:%M:%S")
        self._save()

    def part(self, sid: str, key: str, data) -> None:
        sc = self._sc(sid)
        if not sc["running"]:
            raise ValueError(f"scenario_not_running:{sid}")
        if sc["parts_planned"] and key not in sc["parts_planned"]:
            raise ValueError(f"unplanned_part:{sid}:{key}")
        sc["parts"][key] = data
        sc["state"] = self._unfinished_state(sc)
        self._save()

    def complete(self, sid: str, data=None) -> None:
        sc = self._sc(sid)
        if not sc["running"]:
            raise ValueError(f"scenario_not_running:{sid}")
        if data is not None:
            sc["parts"]["result"] = data
        missing = [k for k in sc["parts_planned"] if k not in sc["parts"]]
        if missing:
            raise ValueError(f"parts_missing:{sid}:{','.join(missing)}")
        sc.update(state=COMPLETED, running=False, counts_toward_results=True,
                  finished=time.strftime("%H:%M:%S"))
        self._save()

    def stop(self, why: str) -> None:
        """The run ends here (the owner, a failure): every running scenario keeps what it saved
        and is marked partial or interrupted - never completed. Best effort: a write that fails
        now is said in `stop_not_saved`, and the file keeps its last whole version."""
        self.data["stopped"] = str(why)[:200]
        for sid in self.order:
            sc = self.data["scenarios"][sid]
            if sc["running"]:
                sc.update(running=False, state=self._unfinished_state(sc), counts_toward_results=False)
        try:
            self._save()
        except ResultsNotSaved as exc:
            self.data["stop_not_saved"] = str(exc)

    def summary(self) -> dict:
        counts = {s: 0 for s in STATES}
        for sc in self.data["scenarios"].values():
            counts[sc["state"]] += 1
        return {**counts, "counting_toward_results": [sid for sid in self.order
                                                      if self.data["scenarios"][sid]["counts_toward_results"]]}

    def state_of(self, sid: str) -> str:
        return self._sc(sid)["state"]
