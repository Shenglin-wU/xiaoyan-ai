"""Task State (§5) — one persistent structured state per conversation so each
round reads goal / done / latest-state instead of re-deriving meaning and
re-sending everything.

Pure functions over dicts (DB I/O lives in app.db.database); easy to unit test.
build() merges a fresh understanding with the prior state, carrying the goal and
entities across elliptical follow-ups (so "第二個 / 換一個" don't lose the task).
update_after_turn() records progress from the loop result. compact_context()
renders a short hint for the LLM (not the whole history / 200 elements).
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

_CARRYABLE = ("goal", "entities", "constraints", "success_conditions")
# Durable external-action fields that must survive across turns so a later "OK"
# resolves against the queued publish (任務-FB §二). Carried forward on follow-ups.
_DURABLE_PUBLISH = ("publish_after_approval", "target_platform", "current_stage",
                    "pending_action", "draft_id", "draft_content_hash", "draft_body",
                    "requires_research")


def _is_followup(understanding: dict) -> bool:
    ic = understanding.get("implicit_context") or {}
    return bool(ic.get("resolved")) and ic.get("reference_type") in (
        "ordinal", "demonstrative", "next", "negation", "retry", "related")


def build(prior: Optional[dict], understanding: dict, conversation_id: str) -> dict:
    """Merge a new understanding into the prior task state.

    A fresh, self-contained instruction starts a new task; an elliptical
    follow-up keeps the prior goal/entities and just refines them.
    """
    prior = prior or {}
    followup = _is_followup(understanding) and bool(prior.get("goal"))

    state: dict[str, Any] = {
        "task_id": prior.get("task_id") if followup else uuid.uuid4().hex,
        "conversation_id": conversation_id,
        "goal": understanding.get("goal") or "",
        "intent": understanding.get("intent", ""),
        "entities": dict(understanding.get("entities") or {}),
        "constraints": dict(understanding.get("constraints") or {}),
        "assumptions": list(understanding.get("assumptions") or []),
        "success_conditions": list(understanding.get("success_conditions") or []),
        "current_plan_summary": prior.get("current_plan_summary", "") if followup else "",
        "completed_subgoals": list(prior.get("completed_subgoals", [])) if followup else [],
        "remaining_subgoals": list(prior.get("remaining_subgoals", [])) if followup else [],
        "active_channel": prior.get("active_channel", ""),
        "active_app": prior.get("active_app", ""),
        "active_browser_url": prior.get("active_browser_url", ""),
        "current_form": prior.get("current_form", {}),
        "last_snapshot_revision": prior.get("last_snapshot_revision"),
        "last_candidates": prior.get("last_candidates", []),
        "last_tool_result": prior.get("last_tool_result", {}),
        "pending_confirmation": None,
        "final_response_context": {},
        # Durable external-action / publish state (任務-FB §二). A fresh task seeds
        # these from understanding; a follow-up carries the queued publish forward.
        "publish_after_approval": bool(understanding.get("publish_after_approval")),
        "target_platform": understanding.get("target_platform", "") or "",
        "current_stage": prior.get("current_stage", "") if followup else "",
        "pending_action": prior.get("pending_action") if followup else None,
        "draft_id": prior.get("draft_id", "") if followup else "",
        "draft_content_hash": prior.get("draft_content_hash", "") if followup else "",
        "draft_body": prior.get("draft_body", "") if followup else "",
        "requires_research": bool(understanding.get("constraints", {}).get("must_include_sources")),
        # The owner's 「不要發布」 (router decides it for this turn from the words and the
        # prior hold): kept until an explicit publish. Never inferred here.
        "publish_hold": bool(understanding.get("publish_hold")),
        # The Facebook Page composer workflow of this turn (router: from the words, or carried
        # to a follow-up within its time); None ends it.
        "composer_workflow": understanding.get("composer_workflow") or None,
    }
    # The page a post was asked to go out as (「粉專「X」」) belongs to the conversation:
    # 「發布」 two turns later names no page, and the press was checked against the
    # personal account. Replaced only when another page is named.
    page = understanding.get("requested_page") or prior.get("requested_page")
    if isinstance(page, dict) and page.get("name"):
        state["requested_page"] = {"platform": str(page.get("platform") or ""),
                                   "name": str(page["name"])}
    # The files the last turns made and read belong to the conversation, not to one task:
    # 「再加一列」 and 「把那張圖的資料放進去」 are new tasks to the classifier. Kept two hours.
    if _files_recent(prior):
        for k in ("last_made_files", "last_read_files", "files_at"):
            if prior.get(k):
                state[k] = prior[k]
    if followup:
        # carry forward anything the follow-up didn't restate
        for k in _CARRYABLE:
            if not state.get(k) and prior.get(k):
                state[k] = prior[k]
        # carry forward the queued publish (unless the new utterance set it)
        for k in _DURABLE_PUBLISH:
            if not state.get(k) and prior.get(k):
                state[k] = prior[k]
        # merge entities (new wins on conflict)
        merged = dict(prior.get("entities") or {})
        merged.update(state["entities"])
        state["entities"] = merged
    return state


FILES_KEPT_S = 2 * 3600


def _files_recent(prior: dict) -> bool:
    import time as _time

    try:
        return _time.time() - float((prior or {}).get("files_at") or 0) < FILES_KEPT_S
    except (TypeError, ValueError):
        return False


def update_after_turn(state: dict, result: dict) -> dict:
    """Record progress from a loop result envelope into the task state."""
    state = dict(state or {})
    cu = result.get("context_update") or {}
    if cu.get("active_browser_url"):
        state["active_browser_url"] = cu["active_browser_url"]
    if cu.get("snapshot_revision") is not None:
        state["last_snapshot_revision"] = cu["snapshot_revision"]
    if cu.get("last_candidates"):
        state["last_candidates"] = cu["last_candidates"]
    steps = result.get("steps") or []
    done = [s.get("summary") for s in steps if s.get("success") and s.get("summary")]
    if done:
        existing = state.get("completed_subgoals", [])
        state["completed_subgoals"] = (existing + done)[-12:]
    if steps:
        last = steps[-1]
        state["last_tool_result"] = {"tool": last.get("tool"), "success": last.get("success"),
                                     "summary": last.get("summary")}
    # The file this turn made: 「再加一列：蛋糕 120」 right after 「幫我做一份 Excel」 searched the
    # disk for it (5.8 s) and then made a second copy instead of changing the first, while
    # the reply said the first was updated (accuracy benchmark, 2026-11-07).
    made = [str(f) for f in (cu.get("_made_files") or []) if f]
    if made:
        state["last_made_files"] = made[-3:]
    read = [str(f) for f in (cu.get("_read_files") or []) if f]
    if read:
        state["last_read_files"] = read[-6:]
    if made or read:
        import time as _time

        state["files_at"] = _time.time()
    conf = result.get("confirmation")
    state["pending_confirmation"] = conf if result.get("status") == "等待確認" else None
    fm = result.get("friendly_message", "")
    if fm:
        state["final_response_context"] = {"last_summary": fm[:200]}
    return state


def record_draft_pending(state: dict, *, draft_body: str, target_platform: str = "",
                         publish_after_approval: bool = True,
                         now=None) -> dict:
    """After a draft-for-review turn, queue the publish durably (任務-FB §二) so the
    next turn's contextual "OK" resolves against THIS draft. A draft-only task
    (publish_after_approval=False) still records the awaiting-approval stage but the
    resolver will only confirm content, never publish."""
    from app.agent import pending_action

    state = dict(state or {})
    pa = pending_action.make_publish_pending(
        draft_id=state.get("draft_id") or "", content=draft_body,
        target_platform=target_platform or state.get("target_platform", ""), now=now)
    state["pending_action"] = pa
    state["draft_id"] = pa["draft_id"]
    state["draft_body"] = draft_body or ""
    state["draft_content_hash"] = pa["content_hash"]
    state["current_stage"] = "awaiting_draft_approval"
    state["publish_after_approval"] = bool(publish_after_approval)
    if target_platform:
        state["target_platform"] = target_platform
    return state


def clear_pending(state: dict, *, stage: str = "") -> dict:
    """Consume/clear the queued publish (after authorizing, publishing, or a
    revoke). Never leaves a stale authorization that could re-publish (§六)."""
    state = dict(state or {})
    pa = state.get("pending_action")
    if isinstance(pa, dict):
        pa = dict(pa)
        pa["consumed"] = True
        state["pending_action"] = pa
    if stage:
        state["current_stage"] = stage
    return state


def compact_context(state: dict) -> str:
    """A short, token-light task summary for the LLM (not the full history)."""
    if not state:
        return ""
    bits = []
    if state.get("goal"):
        bits.append(f"目前任務目標：{state['goal']}")
    ents = state.get("entities") or {}
    if ents:
        kv = "、".join(f"{k}={v}" for k, v in ents.items() if k != "location_text")
        if kv:
            bits.append(f"已知重點：{kv}")
    done = state.get("completed_subgoals") or []
    if done:
        bits.append("已完成：" + "；".join(done[-3:]))
    if state.get("active_browser_url"):
        bits.append(f"目前頁面：{state['active_browser_url']}")
    made = state.get("last_made_files") or []
    if made:
        bits.append("剛剛做好的檔案：" + "、".join(made) + "。要再改它（加一列、改幾個字…），就直接改這個檔案"
                    "（spreadsheet_edit / document_edit），不要另做一份、也不用再找。")
    read = state.get("last_read_files") or []
    if read:
        bits.append("剛剛讀過的檔案：" + "、".join(read) + "。說到「那張圖、那份文件、剛剛那些資料」就是它們："
                    "直接用這些路徑，不要再搜尋或列資料夾去找。")
    sc = state.get("success_conditions") or []
    if sc:
        bits.append("完成條件：" + "、".join(sc))
    return "\n".join(bits)
