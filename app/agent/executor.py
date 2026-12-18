"""Tool executor — applies the local safety policy, then dispatches to the
registry. Safety is decided here (locally), never by the LLM.
"""

from __future__ import annotations

from app.agent import safety
from app.agent.cancel_token import NULL as NULL_TOKEN, CancelToken
from app.files import undo_journal
from app.tools import registry, results
from app.tools.results import ToolResult
from app.logging_setup import get_logger

_logger = get_logger("app.agent.executor")


# Moving files one call at a time slipped under the bulk rule, which only counts the
# paths in a single call: 「把資料夾裡的檔案依類型分好」 could move a hundred of the
# user's files without a question. Moves and renames are counted per task instead;
# past BULK_THRESHOLD the task pauses once to ask, and a yes covers the rest of it.
# file_move_many counts every move in its list: three calls of ten moved thirty files
# with no pause because only single-file tools were counted.
_REORGANIZING = {"file_move", "file_rename", "file_move_many"}
_MOVES_BY_TASK: dict[str, int] = {}
_BULK_APPROVED: set[str] = set()


def forget_task(task_id: str) -> None:
    """A new request starts its own count and needs its own yes (see loop)."""
    if task_id:
        _MOVES_BY_TASK.pop(task_id, None)
        _BULK_APPROVED.discard(task_id)


def _moves_in_call(name: str, arguments: dict) -> int:
    """How many files this call is about to move or rename."""
    if name == "file_move_many":
        return sum(1 for m in (arguments or {}).get("moves") or [] if isinstance(m, dict))
    return 1


def _moves_done(name: str, result: ToolResult) -> int:
    """How many files the finished call actually moved."""
    if name == "file_move_many":
        data = result.data or {}
        moved = data.get("moved")
        if isinstance(moved, int):
            return moved
        return len(data.get("moves") or [])
    return 1


def _bulk_moves_pause(name: str, task_id: str, confirmed: bool,
                      arguments: dict | None = None) -> ToolResult | None:
    if name not in _REORGANIZING or not task_id or task_id in _BULK_APPROVED:
        return None
    done = _MOVES_BY_TASK.get(task_id, 0)
    if done + _moves_in_call(name, arguments or {}) <= safety.BULK_THRESHOLD:
        return None
    if confirmed:
        _BULK_APPROVED.add(task_id)
        return None
    if len(_MOVES_BY_TASK) > 500:
        _MOVES_BY_TASK.clear()
    return results.needs_confirm(
        summary=(f"這次已經搬動或改名了 {done} 個檔案，還要繼續處理剩下的嗎？"
                 "（做完之後說「復原」可以全部放回原位）"),
        risk="medium",
        data={"tool": name, "moved_so_far": done},
    )


def run_tool(name: str, arguments: dict, **how) -> ToolResult:
    """Run one tool (see `_run_tool`). A call the loop did not make - a fixed route's -
    leaves its own line in the log: which tool, whether it worked, why not; never the
    arguments. The installed log of 2026-11-14 held nothing of 「換一首」's page open or
    of where it went, because only the loop wrote such lines."""
    import time

    started = time.perf_counter()
    result = _run_tool(name, arguments, **how)
    try:
        from app.agent import progress_bus

        if not progress_bus.inside_loop_call():
            took = (time.perf_counter() - started) * 1000
            if getattr(result, "success", False):
                _logger.info("tool %s ok verified=%s %.0fms (direct)", name,
                             bool(getattr(result, "verified", False)), took)
            elif not getattr(result, "needs_confirmation", False):
                why = " ".join(str(getattr(result, "error_message", "") or "").split())[:200]
                _logger.info("tool %s FAILED %s: %s (direct)", name,
                             getattr(result, "error_type", "") or "", why)
    except Exception:  # noqa: BLE001 - logging never costs the call
        pass
    return result


def _run_tool(name: str, arguments: dict, *, confirmed: bool = False,
              allowed_roots: list[str] | None = None,
              cancel_token: CancelToken | None = None,
              task_type: str | None = None,
              publish_authorized: bool = False,
              upload_task: dict | None = None,
              task_id: str = "", step_id: str = "") -> ToolResult:
    token = cancel_token or NULL_TOKEN
    # §3: a cancel must stop the NEXT tool call — never start a new operation
    # (click/submit/publish/file write) once the task is being cancelled.
    if token.is_cancelled():
        r = results.fail("cancelled", "任務已被使用者中止，未執行這個動作。")
        r.executed = False
        return r

    from app.agent import step_idempotency

    tool_signature = step_idempotency.signature(name, arguments)
    # Task isolation (通用 Agent 核心 §三): a tool whose capability is forbidden for this
    # task type is blocked — a social-post task can't play media, a media task can't
    # publish, etc. Never executes a cross-task tool (checked before dispatch).
    if task_type:
        from app.agent import tool_permission_matrix as tpm
        if not tpm.is_allowed(task_type, name):
            r = results.fail(tpm.forbidden_reason(task_type, name),
                             "這個動作不屬於目前的任務，我不會用它。")
            r.executed = False
            return r

    spec = registry.get(name)
    if spec is None:
        return results.fail("unknown_tool", f"No such tool: {name}")

    verdict = safety.evaluate(
        name, arguments, declared_risk=spec.risk_level, allowed_roots=allowed_roots,
        publish_authorized=publish_authorized, upload_task=upload_task
    )
    if not verdict["allow"]:
        # The reason travelled as a bare code, so a blocked read ended the turn with
        # 「我停在『查資料』這一步」 and the owner never learned that the folder itself
        # was out of bounds. Say it, and say what would work instead.
        from app.agent import safety_reasons

        why = verdict.get("explanation") or safety_reasons.explain(verdict["reason"], name, arguments)
        if verdict.get("step"):
            why = f"第 {verdict['step']} 步：{why}"
        r = results.fail("blocked_by_safety", why,
                         data={"reason": verdict["reason"], "tool": name,
                               **({"step": verdict["step"]} if verdict.get("step") else {})})
        r.risk = verdict["risk"]
        return r
    if verdict["requires_confirmation"] and not confirmed:
        r = results.needs_confirm(
            summary=f"動作「{name}」需要你的確認後才會執行。",
            risk=verdict["risk"],
            data={"tool": name},
        )
        return r
    if verdict["requires_confirmation"] and confirmed:
        # A yes to changing a document covers its next changes for a while.
        safety.note_edit_approved(name, arguments)
    if verdict.get("authorize_folders"):
        # The owner said yes to letting 小言 organize these folders: they are workspaces
        # from now on (the file tools check the database), then the call goes on.
        from app.files import workspace_policy

        workspace_policy.authorize(verdict["authorize_folders"])
    bulk = _bulk_moves_pause(name, task_id, confirmed, arguments)
    if bulk is not None:
        return bulk

    # Claim only after safety/confirmation passes, immediately before dispatch.
    # The durable primary-key insert closes the concurrent lookup-then-dispatch
    # race across SSE retries and multiple backend workers.
    prior = step_idempotency.reserve(task_id, step_id, tool_signature)
    if prior is not None:
        return prior
    if token.is_cancelled():
        r = results.fail("cancelled", "任務已取消，工具沒有執行。")
        r.executed = False
        step_idempotency.record(task_id, step_id, tool_signature, r)
        return r

    # An outward action of a scheduled run is written down BEFORE it happens, so a crash
    # right after can never be taken for 「nothing was sent」 (app/runtime/run_ledger).
    from app.runtime import run_ledger

    run_ledger.note_outward(name)
    result = registry.dispatch(name, arguments)
    result.risk = verdict["risk"]
    # The Page workflow counts what really reached the screen (the post typed, 「繼續」
    # pressed once) - never what was only judged: a call is judged twice (loop + here).
    from app.social import composer_workflow

    composer_workflow.note_ran(name, arguments, result)
    if isinstance(result.data, dict) and "replaced_backup" in result.data:
        # Where the undo store keeps the overwritten file is bookkeeping, not for the model.
        result.private_keys = list(dict.fromkeys(list(result.private_keys or []) + ["replaced_backup"]))
    if name in _REORGANIZING and task_id and result.success:
        _MOVES_BY_TASK[task_id] = _MOVES_BY_TASK.get(task_id, 0) + _moves_done(name, result)
    undo_journal.note_tool_result(name, result, group=task_id or "")
    step_idempotency.record(task_id, step_id, tool_signature, result)
    return result
