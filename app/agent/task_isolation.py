"""Task isolation (通用 Agent 核心 §三) — a NEW task must not inherit the previous
task's volatile execution state (active tab/url, media tab, pending tool action, draft).
This is the fix for the #1 real-machine bug: a Facebook draft turn reusing the prior
YouTube task's active_media_tab / browser url and "playing music" instead.

Pure dict operations + the cancellation registry. A follow-up of the SAME task family
keeps its state; a different family is reset. A pending action can only be resumed by a
task of the same family ("OK" resumes a social_post, never a media task).
"""

from __future__ import annotations

from typing import Any

from app.agent import tool_permission_matrix as tpm

# Volatile fields that must NOT cross task families.
_VOLATILE = ("active_browser_url", "active_media_tab", "current_media_platform",
             "current_media_query", "media_playback_status", "page_context_ready",
             "pending_action", "current_stage", "pending_after_approval_action",
             "draft_body", "draft_id", "draft_content_hash", "publish_after_approval",
             "last_candidates", "last_snapshot_revision", "current_form")

# Task families — cross-family = full isolation.
_FAMILY = {
    tpm.MEDIA_PLAY: "media", tpm.SOCIAL_POST: "social", tpm.REAL_PRICE_QUERY: "query",
    tpm.WEB_QUERY: "query", tpm.FILE_TASK: "file", tpm.GENERAL: "general",
}


def family(task_type: str) -> str:
    return _FAMILY.get(tpm.normalize_task_type(task_type), "general")


def is_cross_task(prior_task_type: str, new_task_type: str) -> bool:
    """True when the new task is a different family than the prior one (so its volatile
    state must be cleared). An empty/unknown prior is treated as no prior."""
    if not prior_task_type:
        return False
    return family(prior_task_type) != family(new_task_type)


def clear_volatile(state: dict) -> dict:
    """Return a copy with volatile cross-task fields removed/blanked."""
    s = dict(state or {})
    for k in _VOLATILE:
        s.pop(k, None)
    # also force a NEW task id so registries (tab/media) don't reuse the prior task's.
    s.pop("task_id", None)
    return s


def prepare_prior(prior_state: dict, new_task_type: str) -> dict:
    """Before building the new turn's state, isolate the prior state if the task family
    changed. Returns the (possibly cleaned) prior state to feed task_state.build."""
    prior = prior_state or {}
    prior_tt = prior.get("task_type", "")
    if is_cross_task(prior_tt, new_task_type):
        return clear_volatile(prior)
    return prior


def can_resume_pending(pending_task_type: str, new_task_type: str) -> bool:
    """A pending action (e.g. social_post_publish) may be resumed only by a same-family
    task. An "OK" in a media context never resumes a social publish, and vice-versa."""
    if not pending_task_type:
        return True
    return family(pending_task_type) == family(new_task_type)


def cancel(conversation_id: str) -> dict[str, Any]:
    """Cancel the active task's pending tools (used on a 停 / stop)."""
    from app.agent import cancellation
    res = cancellation.request_cancel(conversation_id)
    cancellation.set_active(conversation_id)
    return res
