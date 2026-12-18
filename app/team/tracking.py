"""Passive work-order tracking around the existing single router."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.agent import progress
from app.team import service


def _public_work_order(work_order: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in work_order.items()
        if not key.startswith("_request_")
    }


def reused_result(work_order: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return a durable replay/block result without executing the task again."""
    if not work_order or not work_order.get("_request_reused"):
        return None
    public_order = _public_work_order(work_order)
    if work_order.get("_request_conflict"):
        return {
            "status": progress.FAILED,
            "friendly_message": "這次請求的識別碼已用於另一項指令，已停止執行以避免操作錯誤。",
            "meta": {
                "reason": "persistent_request_id_conflict",
                "deduplicated": True,
            },
            "work_order": public_order,
        }

    status = str(work_order.get("status") or "")
    if status in service.ACTIVE:
        return {
            "status": progress.PARTIAL,
            "friendly_message": "相同任務已在處理中，本次未重複送出。",
            "meta": {
                "reason": "duplicate_request_in_progress",
                "deduplicated": True,
            },
            "work_order": public_order,
        }

    status_map = {
        "completed": progress.DONE,
        "partial": progress.PARTIAL,
        "failed": progress.FAILED,
        "cancelled": progress.CANCELLED,
    }
    summary = str(work_order.get("result_summary") or "").strip()
    if not summary:
        summary = "這項任務先前已處理，本次未重複執行。"
    return {
        "status": status_map.get(status, progress.PARTIAL),
        "friendly_message": summary,
        "meta": {
            "reason": "durable_request_replay",
            "deduplicated": True,
        },
        "work_order": public_order,
    }


def start(message: str, conversation_id: str, *, source: str = "local",
          request_id: str = "") -> dict[str, Any] | None:
    """Best-effort tracking must never block or replace task execution."""
    try:
        return service.start(
            message,
            conversation_id,
            source=source,
            request_id=request_id,
        )
    except Exception:  # noqa: BLE001 - telemetry is intentionally non-blocking
        return None


def finish(work_order: dict[str, Any] | None, result: dict[str, Any]) -> None:
    if not work_order or work_order.get("_request_reused"):
        return
    try:
        completed = service.finish(str(work_order.get("id") or ""), result)
        if completed:
            result["work_order"] = completed
    except Exception:  # noqa: BLE001 - telemetry is intentionally non-blocking
        return


def run(message: str, conversation_id: str, *, source: str,
        request_id: str = "", operation: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    work_order = start(
        message,
        conversation_id,
        source=source,
        request_id=request_id,
    )
    replay = reused_result(work_order)
    if replay is not None:
        return replay
    try:
        result = operation()
    except BaseException:
        finish(work_order, {
            "status": "failed",
            "friendly_message": "任務執行期間發生未處理錯誤。",
            "meta": {"reason": "unhandled_exception"},
        })
        raise
    finish(work_order, result)
    return result
