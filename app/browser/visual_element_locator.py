"""Visual element locator (開發指令 §三/§四/§九).

Given the structured clickable_targets a vision/UIA observer produced, pick the
best target for the goal, excluding ads / shorts / dead / already-rejected ones,
and cycle to the NEXT candidate when one fails — so 小言 never re-clicks a dead
result and never gives up after one bad video. Pure + offline-testable; no
hard-coded coordinates and no per-site flow.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable, Optional

# Roles we treat as undesirable for a "play media" goal.
_AD_ROLES = {"ad", "advertisement", "promoted", "sponsored"}
_SHORTS_ROLES = {"short", "shorts", "shorts_result"}
MIN_CONFIDENCE = 0.5


def _is_excluded(t: dict[str, Any], rejected: set, *, exclude_shorts: bool) -> bool:
    if t.get("id") in rejected:
        return True
    if t.get("is_ad") or (t.get("role") or "").lower() in _AD_ROLES:
        return True
    if t.get("is_dead") or t.get("unplayable"):
        return True
    if not t.get("visible", True):
        return True
    if t.get("confidence", 1.0) < MIN_CONFIDENCE:
        return True
    if exclude_shorts and (t.get("role") or "").lower() in _SHORTS_ROLES:
        return True
    return False


def rank(targets: Iterable[dict[str, Any]], *, prefer_roles: Optional[tuple] = None,
         rejected_ids: Optional[set] = None, exclude_shorts: bool = True,
         experience: Optional[Callable[[dict[str, Any]], float]] = None) -> list[dict[str, Any]]:
    """Filtered + ranked candidates (best first).

    `experience(target) -> float` in [-1, 1] is an OPTIONAL learned bias from past runs:
    a kind of target that drifted/failed before sinks; one that worked rises. When None
    (the default), ranking is exactly as before — so this stays a pure, opt-in hook, not
    a behaviour change for callers that don't pass it."""
    rejected = set(rejected_ids or ())
    prefer = tuple((prefer_roles or ()))
    cands = [t for t in (targets or []) if not _is_excluded(t, rejected, exclude_shorts=exclude_shorts)]

    def key(t: dict[str, Any]):
        role = (t.get("role") or "").lower()
        role_pref = 0
        if prefer:
            role_pref = -(len(prefer) - prefer.index(role)) if role in prefer else 1
        exp = float(experience(t)) if experience else 0.0
        # learned bias folds into the confidence term so a previously-failing target
        # (exp<0) drops below an equally-confident never-failed one.
        return (role_pref, -(float(t.get("confidence", 0.0)) + exp))

    return sorted(cands, key=key)


def select_target(targets: Iterable[dict[str, Any]], *, prefer_roles: Optional[tuple] = None,
                  rejected_ids: Optional[set] = None, exclude_shorts: bool = True,
                  experience: Optional[Callable[[dict[str, Any]], float]] = None
                  ) -> Optional[dict[str, Any]]:
    ranked = rank(targets, prefer_roles=prefer_roles, rejected_ids=rejected_ids,
                  exclude_shorts=exclude_shorts, experience=experience)
    return ranked[0] if ranked else None


def click_point(target: dict[str, Any]) -> Optional[tuple]:
    """Center (x, y) of a target's bounds [x1, y1, x2, y2]."""
    b = target.get("bounds")
    if not b or len(b) != 4:
        c = target.get("center")
        return tuple(c) if c and len(c) == 2 else None
    x1, y1, x2, y2 = b
    return (int((x1 + x2) / 2), int((y1 + y2) / 2))


class RejectedTargets:
    """Tracks targets that failed (dead video / no effect) so they are not retried
    (§九.1-2). Per task."""

    def __init__(self) -> None:
        self._ids: set = set()

    def reject(self, target_id: str) -> None:
        if target_id:
            self._ids.add(target_id)

    @property
    def ids(self) -> set:
        return set(self._ids)
