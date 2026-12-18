"""A fast route may not claim a turn whose second half it will not do.

「幫我查今天的房地產新聞，挑三則重點，整理成一份 Word 檔」 has two parts. The news
route recognised the first, answered it, and dropped the file — reporting success for
half a job. Every multi-step case in the benchmark failed this way: zero tools, zero
artifacts, an answer in under two seconds.

This is not a new heuristic. `task_complexity` already classifies such a turn as
`bounded_deliverable` and hands it to the agent loop; the deterministic routes simply
never asked. So the rule is: a route that cannot produce a file must decline a turn
that asked for one, and the loop — which can do both halves — owns it.
"""

from __future__ import annotations

from app.agent import task_complexity


def wants_a_deliverable(message: str) -> bool:
    """True when the turn asks for a file the deterministic routes cannot produce.

    Deliberately delegated rather than pattern-matched here: a second definition of
    「did they ask for a document」 would drift from the one the loop already uses.
    """
    if not (message or "").strip():
        return False
    return task_complexity.classify(message).reason == "bounded_deliverable"


def allows_fast_route(message: str) -> bool:
    """Whether a non-producing deterministic route may claim this turn."""
    return not wants_a_deliverable(message)
