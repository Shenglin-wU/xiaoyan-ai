"""Operation Gateway (通用 Agent 核心 §三 收斂) — the ONE chokepoint every browser
operation must pass through, so the brain actually controls the eyes/hands:

  - binds each op to the active task_id;
  - REFUSES if that task was cancelled (a late tool call after 停 never opens a tab);
  - REFUSES a cross-task op via the tool permission matrix;
  - dispatches through the single runtime_router;
  - records a structured trace (task_id / op / status / why_failed / before / after).

The deterministic agents (tab_manager / web_task_entry / real_price_agent /
web_composer_agent) call this instead of runtime_router/open_url directly, so the new
core (isolation + permission + cancellation + trace) can no longer be bypassed.
"""

from __future__ import annotations

from typing import Any, Optional

SUCCESS = "success"
PARTIAL_FAILED = "partial_failed"
BLOCKED = "blocked"
CANCELLED = "cancelled"
FAILED = "failed"


def _cancelled(task_id: str) -> bool:
    if not task_id:
        return False
    try:
        from app.agent import cancellation
        return cancellation.is_cancelled(task_id) or (
            cancellation.active() == task_id and cancellation.active_cancelled())
    except Exception:  # noqa: BLE001
        return False


def execute(op: str, payload: Optional[dict] = None, *, task_id: str = "",
            task_type: str = "", before: Optional[dict] = None) -> dict[str, Any]:
    """Run a browser op through the gateway. Returns the runtime result plus a
    `gateway_trace`. A cancelled task or a forbidden capability never reaches the
    browser."""
    payload = payload or {}
    trace: dict[str, Any] = {"task_id": task_id, "op": op, "status": "", "why_failed": None,
                             "before": before or {}, "after": {}}

    if _is_forbidden_close_op(op):
        trace["status"] = BLOCKED
        trace["why_failed"] = "close_page_operation_forbidden"
        return {"success": False, "status": BLOCKED, "gateway_trace": trace,
                "error_type": "close_page_operation_forbidden"}

    if op == "press_key":
        norm = "+".join(part.strip().lower() for part in
                        str(payload.get("key", "")).replace("-", "+").split("+") if part.strip())
        if norm in {"ctrl+w", "control+w", "ctrl+shift+w", "control+shift+w",
                    "alt+f4", "cmd+w", "meta+w"}:
            trace["status"] = BLOCKED
            trace["why_failed"] = "close_page_shortcut_forbidden"
            return {"success": False, "status": BLOCKED, "gateway_trace": trace,
                    "error_type": "close_page_shortcut_forbidden"}

    if _cancelled(task_id):
        trace["status"] = CANCELLED
        trace["why_failed"] = "task_cancelled"
        return {"success": False, "status": CANCELLED, "gateway_trace": trace,
                "error_type": "task_cancelled"}

    if task_type:
        from app.agent import tool_permission_matrix as tpm
        if not tpm.is_allowed(task_type, op):
            trace["status"] = BLOCKED
            trace["why_failed"] = tpm.forbidden_reason(task_type, op)
            return {"success": False, "status": BLOCKED, "gateway_trace": trace,
                    "error_type": trace["why_failed"]}

    from app.browser import runtime_router
    r = runtime_router.execute(op, payload)
    if not isinstance(r, dict):
        r = {"success": bool(r)}
    trace["status"] = SUCCESS if r.get("success") else PARTIAL_FAILED
    trace["why_failed"] = None if r.get("success") else (r.get("error_type") or "op_failed")
    trace["after"] = {"action": r.get("action"), "url": r.get("url"),
                      "active_backend": r.get("active_backend")}
    r["gateway_trace"] = trace
    return r


def _is_forbidden_close_op(op: str) -> bool:
    norm = (op or "").strip().lower().replace("-", "_")
    return norm in {
        "close", "close_page", "close_tab", "close_window", "browser_close",
        "window_close", "tab_close", "discard_tab", "quit_browser",
    }
