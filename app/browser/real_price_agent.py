"""Real-price query agent (通用 Web Agent §二/§八) — after the site is open (and any
browser permission prompt handled), DETERMINISTICALLY drive the generic Query Form Agent
to fill city/district/keyword/building-type and search, then summarise the result table.
NOT a single-site script: it composes real_price_query (parse) + query_form_agent
(generic fill) + data_analyze (local compute). On failure it returns a SPECIFIC
why_stopped — never "official site / API abnormal" once the site has opened.

Browser ops are injected so the flow is offline-testable; default ops drive the real
normal browser via the accessibility reader + input controller.
"""

from __future__ import annotations

from typing import Any, Optional

from app.agent import real_price_query
from app.browser import query_form_agent


class _RealOps:
    def __init__(self, handle: Optional[str], *, task_id: str = "",
                 task_type: str = "real_price_query"):
        self.handle = handle
        self.task_id = task_id
        self.task_type = task_type
        self.blocked_reason = ""

    def _authorize(self, op: str) -> bool:
        try:
            from app.agent import cancellation
            from app.agent import tool_permission_matrix as tpm
            if self.task_id and cancellation.is_cancelled(self.task_id):
                self.blocked_reason = "task_cancelled"
                return False
            if self.task_type and not tpm.is_allowed(self.task_type, op):
                self.blocked_reason = tpm.forbidden_reason(self.task_type, op)
                return False
        except Exception as e:  # noqa: BLE001
            self.blocked_reason = f"operation_policy_error:{type(e).__name__}"
            return False
        return True

    def cancelled(self) -> bool:
        if not self.task_id:
            return False
        try:
            from app.agent import cancellation
            return cancellation.is_cancelled(self.task_id)
        except Exception:  # noqa: BLE001
            return False

    def observe(self) -> dict:
        # DOM → UIA → Vision via the Perception Hub; carries per-layer counts (§5.5).
        # DOM/CDP reads the active page and needs no window handle, so we ALWAYS observe.
        from app.browser import perception_hub
        return perception_hub.observe(self.handle or "",
                                      goal="實價登錄 查詢 縣市 鄉鎮市區 路名")

    def _dom_ref(self, el):
        """A DOM-addressable ref if this element was read via DOM/CDP, else ''."""
        return el.get("ref", "") if el.get("source") == "dom" else ""

    def fill_text(self, el, value):
        if not self._authorize("query_form_fill"):
            return
        # DOM hands first (real fill), then UIA/coordinate fallback (§三).
        ref = self._dom_ref(el)
        if ref:
            from app.browser import dom_action_executor as dae
            if dae.fill(ref, value).get("success"):
                return
        from app.desktop import input_controller
        pt = el.get("clickable_point")
        if not pt or not self._still_there(el):
            return
        input_controller.click_screen(int(pt[0]), int(pt[1]), expect_window=self.handle)
        from app.browser import existing_browser_executor as _ebx

        _sent, why = _ebx.type_into_focused_field(value, self.handle)
        if why:
            self.blocked_reason = f"focus_moved:{why}"

    def _still_there(self, el) -> bool:
        """The field / button read at the start is still what lies at its point: the form's
        page may have changed after an earlier field was filled (UIA identity fix,
        2026-11-28). Nothing is clicked or typed otherwise."""
        from app.browser import point_check

        if point_check.still_there(self.handle, el).get("ok"):
            return True
        self.blocked_reason = "target_not_confirmed"
        return False

    def select_option(self, el, value, options):
        if not self._authorize("query_form_fill"):
            return
        ref = self._dom_ref(el)
        if ref:
            from app.browser import dom_action_executor as dae
            if dae.select_option(ref, value).get("success"):
                return
        from app.desktop import input_controller
        from app.desktop.drivers import keyboard
        pt = el.get("clickable_point")
        if not pt or not self._still_there(el):
            return
        input_controller.click_screen(int(pt[0]), int(pt[1]), expect_window=self.handle)
        keyboard.send_text(value)
        keyboard.press_key("Enter")

    def click(self, el):
        if not self._authorize("query_form_submit"):
            return
        ref = self._dom_ref(el)
        if ref:
            from app.browser import dom_action_executor as dae
            if dae.click(ref).get("success"):
                return
        from app.desktop import input_controller
        pt = el.get("clickable_point")
        if pt and self._still_there(el):
            input_controller.click_screen(int(pt[0]), int(pt[1]), expect_window=self.handle)

    def extract_table(self) -> dict:
        # results load async after search — wait briefly then re-observe (DOM/CDP).
        import time
        rows = []
        for _ in range(4):
            if self.cancelled():
                self.blocked_reason = "task_cancelled"
                break
            time.sleep(1.5)
            if self.cancelled():
                self.blocked_reason = "task_cancelled"
                break
            els = self.observe().get("elements", [])
            rows = [e for e in els if (e.get("role") in ("row", "listitem", "cell", "gridcell"))
                    or any(k in (e.get("label") or "") for k in
                           ("成交", "萬", "每坪", "單價", "建物", "交易"))]
            if len(rows) >= 3:
                break
        return {"present": len(rows) >= 3, "rows": rows[:50]}


def run(parsed: dict, *, handle: Optional[str] = None, ops: Any = None,
        task_id: str = "", task_type: str = "real_price_query") -> dict[str, Any]:
    """Fill + search + summarise. Returns {result, summary, why_stopped, fields_detected,
    filled_fields, query_attempted, parsed}."""
    ops = ops or _RealOps(handle, task_id=task_id, task_type=task_type)
    spec = real_price_query.field_spec(parsed)
    q = query_form_agent.run(spec, ops=ops)
    rec: dict[str, Any] = {
        "parsed": parsed, "fields_detected": q["fields_detected"],
        "filled_fields": q["filled_fields"], "query_attempted": q["query_attempted"],
        "why_stopped": q["why_stopped"], "candidate_count": q.get("candidate_count", 0),
        "dom_candidates_count": q.get("dom_candidates_count", 0),
        "uia_candidates_count": q.get("uia_candidates_count", 0),
        "vision_candidates_count": q.get("vision_candidates_count", 0),
        "operation_policy_checked": True,
        "operation_blocked_reason": getattr(ops, "blocked_reason", ""),
        "result": "partial", "summary": "",
    }
    if rec["operation_blocked_reason"]:
        rec["why_stopped"] = rec["operation_blocked_reason"]
        return rec
    if not q["result_found"]:
        rec["result"] = "partial"
        return rec
    rec["result"] = "success"
    rec["summary"] = _summarise(q.get("result_table") or {})
    return rec


def _summarise(table: dict) -> str:
    rows = table.get("rows") or []
    if not rows:
        return "查到結果，但沒有可解析的成交明細。"
    # local compute of unit prices when present (data_analyze); honest if not parseable.
    try:
        from app.agent import data_analysis
        labels = [r.get("label", "") for r in rows]
        prices = data_analysis.parse_numbers(" ".join(labels)) if hasattr(
            data_analysis, "parse_numbers") else []
        if prices:
            stats = data_analysis.summarize(prices) if hasattr(data_analysis, "summarize") else {}
            return (f"查到約 {len(rows)} 筆成交資料"
                    + (f"，平均單價約 {stats.get('mean')}（{stats.get('count')} 筆）" if stats else "")
                    + "。")
    except Exception:  # noqa: BLE001
        pass
    return f"查到約 {len(rows)} 筆成交資料（明細已在頁面上）。"
