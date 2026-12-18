"""Single typed home for the per-task visual observation state (S4).

This was an anonymous module-level dict (_OBS) in runtime_router, written from several
places. ObservationState makes it an EXPLICIT, named, defaulted type — the ONE source of
the current observation (revision / targets / capture geometry / page_type /
player_state / window_handle / screenshot), with a named write method `record(...)`.

It subclasses dict ON PURPOSE so every existing access (.get / [] / .update / setitem)
and the test seams remain byte-for-byte unchanged — only the global's identity becomes
explicit and its writes get a name. Cross-execute() persistence is preserved (it stays a
module singleton); turning it into a passed argument would change that persistence model
and is out of scope for a behavior-preserving refactor.
"""

from __future__ import annotations


class ObservationState(dict):
    """The current visual observation (a dict subclass — full dict compatibility)."""

    def __init__(self) -> None:
        super().__init__()
        # exact original _OBS defaults (capture / window_handle are added on first record)
        self.update(task_id=None, revision=0, targets=[], screenshot="",
                    page_type="", player_state={})

    def record(self, **fields) -> None:
        """Explicit observation write (same effect as .update — names the intent).

        A read that came back after an armed live session stopped is not stored: it would
        become 「what the page shows」 and the next decision would be made from it
        (app/runtime/input_gate.check_read; the normal app is never armed)."""
        from app.runtime import input_gate

        input_gate.check_read("store_read")
        self.update(fields)
