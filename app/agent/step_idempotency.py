"""Durable idempotency for task graph steps.

The key is task_id + step_id + canonical tool signature.  It is deliberately
below the provider loop so SSE retries and provider re-plans cannot repeat an
already attempted side effect.
"""

from __future__ import annotations

from dataclasses import asdict
import hashlib
import json

from app.db import database
from app.tools.results import ToolResult


def signature(name: str, arguments: dict) -> str:
    payload = json.dumps(arguments or {}, ensure_ascii=False, sort_keys=True, default=str)
    return f"{name}:{hashlib.sha256(payload.encode('utf-8')).hexdigest()}"


def execution_key(task_id: str, step_id: str, tool_signature: str) -> str:
    raw = f"{task_id}:{step_id}:{tool_signature}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def lookup(task_id: str, step_id: str, tool_signature: str) -> ToolResult | None:
    if not task_id or not step_id:
        return None
    row = database.get_step_execution(execution_key(task_id, step_id, tool_signature))
    if not row:
        return None
    data = row.get("result") or {}
    if row.get("status") == "in_progress":
        return ToolResult(
            success=False,
            summary="相同操作仍在執行中，未重複送出。",
            data={"deduplicated": True,
                  "idempotency_scope": "task_step_tool_signature"},
            error_type="operation_in_progress",
            executed=False,
            verified=False,
        )
    if not isinstance(data, dict):
        return None
    if row.get("status") == "failed":
        from app.agent import recovery_policy

        return ToolResult(
            success=False,
            summary="相同操作先前已失敗，這次不會原地重做。",
            data={
                "deduplicated": True,
                "idempotency_scope": "task_step_tool_signature",
                "recovery": recovery_policy.next_action(0),
                "recovery_ladder": list(recovery_policy.LADDER),
            },
            error_type="strategy_repeat_blocked",
            executed=False,
            verified=False,
        )
    result = ToolResult(**{k: v for k, v in data.items() if k in ToolResult.__dataclass_fields__})
    result.data = dict(result.data or {})
    result.data["deduplicated"] = True
    result.data["idempotency_scope"] = "task_step_tool_signature"
    result.executed = False
    return result


def reserve(task_id: str, step_id: str, tool_signature: str) -> ToolResult | None:
    """Reserve execution, returning a replay/block result when already owned."""
    if not task_id or not step_id:
        return None
    key = execution_key(task_id, step_id, tool_signature)
    if database.claim_step_execution(
        execution_key=key,
        task_id=task_id,
        step_id=step_id,
        tool_signature=tool_signature,
    ):
        return None
    return lookup(task_id, step_id, tool_signature)


def record(task_id: str, step_id: str, tool_signature: str, result: ToolResult) -> None:
    if not task_id or not step_id or result.needs_confirmation:
        return
    database.save_step_execution(
        execution_key=execution_key(task_id, step_id, tool_signature),
        task_id=task_id,
        step_id=step_id,
        tool_signature=tool_signature,
        status="completed" if result.success and result.verified else "failed",
        result=asdict(result),
    )
