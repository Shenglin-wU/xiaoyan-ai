"""Central execution-mode policy for the single Agent Core.

This module is the local, deterministic boundary between "read data" tasks and
"operate the user's visible computer" tasks. It is intentionally small: the LLM
may plan within the chosen mode, but the router/strategy layer should not guess
that every web-related request means opening a browser first.
"""

from __future__ import annotations

from typing import Any

from app.agent import fallthrough, task_semantics

DATA_SOURCE_FIRST = "data_source_first"
HUMAN_OPERATION = "human_operation"
LOCAL_OPERATION = "local_operation"
PURE_CHAT = "pure_chat"


_HUMAN_ACTION_STAGES = {"fill_editor_only", "publish_request"}
_HUMAN_TASK_TYPES = {
    "real_price_query",
    "form_fill",
    "social_post",
    "compose_email",
    "send_message",
    "maps_query",
    "browser_operation",
}
_DATA_TASK_TYPES = {"web_query", "research", "lookup", "compare", "general"}
def decide(resolution: dict[str, Any] | None, understanding: dict[str, Any] | None = None,
           *, connector_available: bool = False, connector_authorized: bool = False,
           result_verifiable: bool = False) -> dict[str, Any]:
    """Return the formal mode for this turn.

    Rules:
    - Use a connector/API path only when it is real, authorized, and verifiable.
    - Use Human Operation Mode only when the task must manipulate a visible app/site.
    - Otherwise keep research/query tasks data-source-first so the browser is not
      opened just because a website exists.
    """
    r = resolution or {}
    u = understanding or {}
    target_type = r.get("target_type", "")
    task_type = r.get("task_type", "")
    action_stage = r.get("action_stage", "")
    intent = (u.get("intent") or "").lower()

    # The resolver reports `pure_chat` when it found no site, app or publish target
    # — that is 「nothing matched」, not 「the user is chatting」. The mode stays the
    # same (there is nothing to open, so web_first is correctly False), but the
    # reason now says which it is, and downstream must not read it as conversation.
    if fallthrough.stage_unresolved(r):
        return _out(PURE_CHAT, False, "no_site_or_app_recognised")
    if target_type == "local_app" or action_stage == "local":
        return _out(LOCAL_OPERATION, False, "local_application")

    if connector_available and connector_authorized and result_verifiable:
        return _out(DATA_SOURCE_FIRST, False, "authorized_verifiable_connector")

    if action_stage == "draft_preview_only":
        return _out(DATA_SOURCE_FIRST, False, "draft_preview_no_open")

    # The target resolver may recognise a platform mentioned as context (for
    # example: 「FB 已經做了，還有哪些推廣管道？」). A platform noun alone is
    # not an instruction to operate that site. Read-only reasoning wins unless
    # the user also requested a real fill/publish/send action stage.
    if task_semantics.is_read_only_reasoning(u):
        return _out(DATA_SOURCE_FIRST, False, "read_only_reasoning_before_operation")

    if action_stage in _HUMAN_ACTION_STAGES or task_type in _HUMAN_TASK_TYPES:
        return _out(HUMAN_OPERATION, True, "visible_site_or_app_operation")

    if task_type in _DATA_TASK_TYPES or "research" in intent or "lookup" in intent:
        return _out(DATA_SOURCE_FIRST, False, "data_query_before_browser_operation")

    if target_type == "web_app":
        return _out(DATA_SOURCE_FIRST, False, "web_query_data_source_first")

    return _out(PURE_CHAT, False, "no_external_operation_required")


def _out(mode: str, open_target_first: bool, reason: str) -> dict[str, Any]:
    return {"mode": mode, "open_target_first": open_target_first, "reason": reason}
