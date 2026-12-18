"""One structured outcome for every page input 小言 makes (2026-11-30, after the held-out GUI
evaluation: name-based presses came back with no outcome state, typing and choosing never had
one, and a result with no `verified` key was read as verified).

Every press, entry, choice, field setting and key press ends in exactly one STATE:

  not_dispatched              the action's input never went out (refused, not found, covered)
  input_sent_no_change        it went out; nothing on the page moved
  state_changed_unconfirmed   the page changed; whether it did what it was for is not shown
  confirmed_success           the intended result is shown: the expected words appeared with no
                              failure beside them, the intended field reads back the text, the
                              list shows the choice
  confirmed_failed            the page or the field shows it did NOT work
  uncertain                   it may or may not have worked (cut part way, unreadable, mixed)

and says separately whether the input was DISPATCHED (True / False / "partial" / "unknown") and by which
PATH (uia_invoke, uia_value, keyboard, mouse...). Only confirmed_success is 「verified」: a sent
input is not success, and a changed page is not success.
"""

from __future__ import annotations

from typing import Any

NOT_DISPATCHED = "not_dispatched"
INPUT_SENT_NO_CHANGE = "input_sent_no_change"
STATE_CHANGED = "state_changed_unconfirmed"
CONFIRMED_SUCCESS = "confirmed_success"
CONFIRMED_FAILED = "confirmed_failed"
UNCERTAIN = "uncertain"

STATES = (NOT_DISPATCHED, INPUT_SENT_NO_CHANGE, STATE_CHANGED, CONFIRMED_SUCCESS, CONFIRMED_FAILED, UNCERTAIN)
# Worst first: a batch is as good as its worst step.
_SEVERITY = {CONFIRMED_FAILED: 0, UNCERTAIN: 1, NOT_DISPATCHED: 2, INPUT_SENT_NO_CHANGE: 3,
             STATE_CHANGED: 4, CONFIRMED_SUCCESS: 5}


def make(state: str, *, dispatched, why: str = "", path: str = "", **extra) -> dict[str, Any]:
    if state not in STATES:
        raise ValueError(state)
    out = {"state": state, "dispatched": dispatched, "confirmed": state == CONFIRMED_SUCCESS}
    if why:
        out["why"] = str(why)[:80]
    if path:
        out["path"] = str(path)
    # A count that is unknown stays in as None (never guessed, never left out); other empty
    # details are left out.
    out.update({k: v for k, v in extra.items() if v not in (None, "") or k in _KEPT_WHEN_UNKNOWN})
    return out


_KEPT_WHEN_UNKNOWN = frozenset({"chars_sent"})


def is_success(outcome: dict | None) -> bool:
    return bool(outcome) and outcome.get("state") == CONFIRMED_SUCCESS


def of(runtime_result: dict, *, kind: str = "", verified_means: str = "confirmed") -> dict[str, Any]:
    """The outcome a result carries, or the one its fields imply.

    `verified_means` says what the result's own `verified` stands for: "confirmed" where it is
    the intended result read back (a field holding the text, a list showing the choice, the
    address reached), "changed" where it only means something on the page moved (a click or
    a key judged by the page) - which is never success. A result that does not say it was
    confirmed is never confirmed; one that says nothing of its input was not known to send any."""
    r = runtime_result or {}
    given = r.get("outcome")
    if isinstance(given, dict) and given.get("state") in STATES:
        return given
    path = str(r.get("path") or r.get("pressed_by") or "")
    if not r.get("success"):
        if r.get("needs_confirmation"):
            return make(NOT_DISPATCHED, dispatched=False, why="waiting_for_confirmation")
        partial = bool(r.get("partial") or r.get("stopped_part_way"))
        sent = r.get("executed") is True or int(r.get("chars") or 0) > 0 or partial
        why = str(r.get("error_type") or r.get("error") or "")
        if sent:
            if why in _READ_BACK_REFUSED and not partial:
                return make(CONFIRMED_FAILED, dispatched=True, why=why, path=path)
            return make(UNCERTAIN, dispatched="partial" if partial else True,
                        why=why or "failed_after_input", path=path)
        return make(NOT_DISPATCHED, dispatched=False, why=why or "refused")
    if r.get("verified") is True:
        if verified_means == "confirmed":
            return make(CONFIRMED_SUCCESS, dispatched=True, why=f"{kind or 'action'}_read_back", path=path)
        return make(STATE_CHANGED, dispatched=True, why="changed_not_confirmed", path=path)
    if r.get("page_changed") is True:
        return make(STATE_CHANGED, dispatched=True, why="changed_not_confirmed", path=path)
    if r.get("page_changed") is False:
        return make(INPUT_SENT_NO_CHANGE, dispatched=True, why="nothing_changed", path=path)
    return make(UNCERTAIN, dispatched=True, why=f"{kind or 'action'}_effect_not_confirmed", path=path)


# The field was written and reads back something else: the field shows it did not work.
_READ_BACK_REFUSED = frozenset({"value_verification_failed", "selection_not_confirmed"})


def of_tool(result, *, kind: str = "", verified_means: str = "confirmed") -> dict[str, Any]:
    """`of` for a ToolResult."""
    data = result.data if isinstance(getattr(result, "data", None), dict) else {}
    return of({"success": result.success, "executed": result.executed, "verified": result.verified,
               "needs_confirmation": getattr(result, "needs_confirmation", False),
               "error_type": result.error_type, "outcome": data.get("outcome"),
               "page_changed": data.get("page_changed"), "chars": data.get("chars"),
               "partial": data.get("partial") or data.get("stopped_part_way"),
               "path": data.get("path") or ""},
              kind=kind, verified_means=verified_means)


def worst(outcomes: list[dict]) -> dict[str, Any]:
    """A batch's outcome: its worst step's state; dispatched if any step's input went out."""
    outs = [o for o in outcomes if isinstance(o, dict) and o.get("state") in STATES]
    if not outs:
        return make(NOT_DISPATCHED, dispatched=False, why="no_step_ran")
    w = min(outs, key=lambda o: _SEVERITY[o["state"]])
    sent = [o.get("dispatched") for o in outs]
    dispatched = True if all(s is True for s in sent) else (False if not any(sent) else "partial")
    return make(w["state"], dispatched=dispatched, why=f"worst_of_{len(outs)}_steps", path=str(w.get("path") or ""))
