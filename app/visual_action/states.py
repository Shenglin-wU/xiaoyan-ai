"""What is known about an operation, kept as separate facts (owner 2026-11-24).

Observing the screen, sending an input, and the application confirming the result are
different things and are never merged: recognising that a mail is still in the outbox is
an observation, and it can never become 「sent」.

    observed            the screen was read (always true once anything was read)
    attempted           an input was sent to the window (a click, a key)
    confirmed_success   the application itself says the operation succeeded, read on the
                        screen AFTER the input (evidence that was there before does not count)
    confirmed_failure   the application itself says it failed
    pending_or_uncertain
                        the application says it is still working / queued / waiting, or
                        says nothing clear either way, or something unexpected appeared

`state` is one summary of those facts; `completed` is True only for confirmed_success.
"""

from __future__ import annotations

from typing import Optional

NOT_ATTEMPTED = "not_attempted"          # nothing was sent to the window
OBSERVED = "observed"                    # a question was answered from the screen (no input)
ATTEMPTED = "attempted"                  # input sent, the result not read yet
CONFIRMED_SUCCESS = "confirmed_success"
CONFIRMED_FAILURE = "confirmed_failure"
PENDING = "pending_or_uncertain"
STATES = (NOT_ATTEMPTED, OBSERVED, ATTEMPTED, CONFIRMED_SUCCESS, CONFIRMED_FAILURE, PENDING)


def split_against(against: list[str]) -> tuple[list[str], list[str]]:
    """screen_rules.outcome puts failures and unfinished work in one list; keep them apart."""
    failed = [a for a in against if a.startswith("failed:")]
    return failed, [a for a in against if not a.startswith("failed:")]


def result_from(evidence: list[str], against: list[str], *, other_reasons: Optional[list[str]] = None) -> str:
    """The application's verdict from what it shows. Failure beats everything; anything
    unfinished or unexpected keeps it pending; success needs evidence and nothing against."""
    failed, unfinished = split_against(list(against or []))
    if failed:
        return CONFIRMED_FAILURE
    if unfinished or other_reasons:
        return PENDING
    if evidence:
        return CONFIRMED_SUCCESS
    return PENDING


def record(*, observed: bool = True, attempted: bool = False, result: str = "", answered: bool = False,
           evidence: Optional[list[str]] = None, against: Optional[list[str]] = None) -> dict:
    """One state record. `result` is one of the confirmed / pending states, or "" when no
    result was read. A question answered from the screen is OBSERVED; an action that was
    not carried out is NOT_ATTEMPTED (its screen was still observed: `observed`)."""
    if attempted and not result:
        state = ATTEMPTED
    elif attempted:
        state = result
    else:
        state = OBSERVED if (observed and answered) else NOT_ATTEMPTED
    return {"observed": bool(observed), "attempted": bool(attempted), "state": state,
            "app_confirmed_success": state == CONFIRMED_SUCCESS,
            "app_confirmed_failure": state == CONFIRMED_FAILURE,
            "completed": state == CONFIRMED_SUCCESS,
            "evidence": list(evidence or [])[:6], "against": list(against or [])[:6]}
