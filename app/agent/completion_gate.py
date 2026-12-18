"""External Action Completion Gate (開發指令 §3).

A task is NOT complete because a button was clicked or content was filled in.
For a publish task, completion requires real evidence the publication exists in
the outside world. This gate checks the requested actions against collected
evidence and returns goal_completed + the next_action to take — so the agent
keeps going to the final result instead of stopping one step early.

Pure + offline-testable. No per-site logic.
"""

from __future__ import annotations

from typing import Any


def _cond(name: str, satisfied: bool, evidence: list | None = None) -> dict:
    c = {"name": name, "satisfied": bool(satisfied)}
    if evidence:
        c["evidence"] = evidence
    return c


def evaluate(requested_actions: list[str], evidence: dict[str, Any]) -> dict[str, Any]:
    """requested_actions: from understanding (research/compose/fill_editor/publish/
    verify_publication/preview/schedule/...). evidence: observed booleans +
    publication_evidence list. Returns {goal_completed, conditions, next_action}."""
    actions = set(requested_actions or [])
    ev = evidence or {}
    conditions: list[dict] = []

    def need(a: str) -> bool:
        return a in actions

    # Build the condition list for whatever this task actually requires.
    if need("research"):
        conditions.append(_cond("research_done", ev.get("research_done", False)))
    if need("compose"):
        conditions.append(_cond("content_composed",
                                ev.get("content_composed", ev.get("draft_composed", False))))
    if need("fill_editor"):
        conditions.append(_cond("correct_editor_target", ev.get("correct_editor_target", False)))
        conditions.append(_cond("content_in_editor", ev.get("content_in_editor", False)))
    if need("upload_file"):
        conditions.append(_cond("file_uploaded", ev.get("file_uploaded", False)))
    if need("preview"):
        conditions.append(_cond("preview_shown", ev.get("preview_shown", False)))
    # A draft-for-review task (§十八) COMPLETES by showing the draft to the user —
    # NOT by publishing. The article must actually be rendered + visible.
    if need("show_preview"):
        conditions.append(_cond("draft_composed", ev.get("draft_composed", ev.get("content_composed", False))))
        conditions.append(_cond("draft_preview_rendered", ev.get("draft_preview_rendered", False)))
        conditions.append(_cond("draft_visible_to_user", ev.get("draft_visible_to_user", False)))
    publishing = need("publish") or need("schedule")
    if publishing:
        conditions.append(_cond("publish_authorized", ev.get("publish_authorized", False)))
        conditions.append(_cond("publish_action_executed", ev.get("publish_action_executed", False)))
        conditions.append(_cond("publication_verified", ev.get("publication_verified", False),
                                ev.get("publication_evidence")))

    goal_completed = bool(conditions) and all(c["satisfied"] for c in conditions)

    # Decide the single next action when not complete.
    next_action = "done"
    if not goal_completed:
        if need("research") and not ev.get("research_done"):
            next_action = "research"
        elif need("compose") and not ev.get("content_composed", ev.get("draft_composed")):
            next_action = "compose"
        elif need("fill_editor") and not (ev.get("correct_editor_target") and ev.get("content_in_editor")):
            next_action = "fill_editor"
        elif need("upload_file") and not ev.get("file_uploaded"):
            next_action = "upload_file"
        elif need("preview") and not ev.get("preview_shown"):
            next_action = "preview"
        elif need("show_preview") and not ev.get("draft_composed", ev.get("content_composed")):
            next_action = "compose"
        elif need("show_preview") and not (ev.get("draft_preview_rendered") and ev.get("draft_visible_to_user")):
            next_action = "render_draft_preview"
        elif publishing and not ev.get("publish_authorized"):
            next_action = "request_confirmation"
        elif publishing and not ev.get("publish_action_executed"):
            next_action = "publish"
        elif publishing and not ev.get("publication_verified"):
            next_action = "verify_or_recover"
        else:
            next_action = "continue"

    return {"goal_completed": goal_completed, "conditions": conditions,
            "next_action": next_action}
