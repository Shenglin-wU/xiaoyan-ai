"""Run due routines through the ONE scheduler.

This module used to run them itself. The docstring said it was not a second
automation engine while being exactly that, and it had missed everything the
scheduler learned since: it never advanced next_run (so a routine that did not
finish re-fired on every call), never notified, never spoke the result, had no
error handling (one failure aborted the batch), used the same English word list
for 「已完成」 that made every routine look unfinished, and - worst - never marked
the turn as scheduler-originated, so a fired reminder could book another copy of
itself. All of that was fixed in app.runtime.proactive and none of it reached
here, because this was a separate copy.

/api/routines/run-due now runs the same tick the background scheduler runs.
"""

from __future__ import annotations

from typing import Any, Callable

from app.routines import store
from app.runtime import proactive

ChatHandler = Callable[[str, str], dict[str, Any]]


def run_due(handler: ChatHandler, *, owner_confirmed: bool = False,
            limit: int = 5) -> dict[str, Any]:
    """Run due routines now, exactly as the scheduler would.

    A routine is a scheduled owner instruction; creating it is the authorization,
    so nothing is asked again at execution time. ``owner_confirmed`` is accepted
    for the endpoint's existing shape and changes nothing - the scheduler does not
    ask either.
    """
    due = {r["id"]: r for r in store.due_routines()[:max(1, limit)]}
    tick = proactive.tick(handler, limit=limit)
    finished = set(tick.get("completed") or [])
    outcomes = tick.get("outcomes") or {}
    # Each routine's status is what the tick actually did with it. A routine whose
    # handler raised used to be reported "executed"; one the tick never ran
    # (paused, another tick in progress, no longer due) is "skipped".
    skipped_reason = ("paused" if tick.get("paused")
                      else "busy" if tick.get("busy") else "not_run")
    results = []
    for rid, routine in due.items():
        status = outcomes.get(rid) or "skipped"
        entry = {
            "routine": routine,
            "status": status,
            "completed": rid in finished,
            "result": None,
            "updated": store.get_routine(rid),
        }
        if status == "skipped":
            entry["reason"] = skipped_reason
        results.append(entry)
    out = {"ok": True, "count": len(results), "results": results,
           "tick_at": tick.get("tick_at", "")}
    if tick.get("paused"):
        out["paused"] = True
    if tick.get("busy"):
        out["busy"] = True
    return out
