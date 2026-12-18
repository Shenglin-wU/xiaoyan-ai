"""Generic Query Form Agent (通用 Web Agent §二/§八) — fill a web search/query form and
submit it, then verify a result region appeared. Site-agnostic: fields are detected by
label / placeholder / aria-label / role / option text / nearby text — never a fixed DOM
selector or coordinate. The same agent serves 實價登錄, a gov form, or any back-office
search. On failure it returns a SPECIFIC why_stopped (never "site/API abnormal").

Browser ops are injected (observe / fill_text / select_option / click / extract_table)
so the field mapping + flow are fully offline-testable.
"""

from __future__ import annotations

from typing import Any, Optional

# Generic field synonyms (DATA, not per-site selectors).
_SYNONYMS = {
    "city": ("縣市", "城市", "縣 / 市", "city", "county"),
    "district": ("鄉鎮市區", "行政區", "區域", "鄉鎮", "district", "township"),
    "keyword": ("關鍵字", "路名", "門牌", "地址", "社區", "街道", "路段", "keyword",
                "address", "road", "street"),
    "building_type": ("建物型態", "建物類型", "建物", "型態", "類型", "building type",
                      "property type"),
    "transaction_type": ("交易類型", "交易種類", "買賣", "租賃", "transaction"),
    "search": ("查詢", "搜尋", "送出", "查 詢", "search", "submit", "go", "查找"),
}
_SELECT_ROLES = ("combobox", "listbox", "select", "menu", "menuitem", "dropdown")
_TEXT_ROLES = ("textbox", "edit", "searchbox", "")
_BUTTON_ROLES = ("button", "link", "menuitem", "")


def _text_of(e: dict) -> str:
    return " ".join(str(e.get(k, "")) for k in ("label", "name", "placeholder",
                                                "aria_label", "aria", "text", "nearby"))


def _matches(e: dict, name: str) -> bool:
    blob = _text_of(e)
    low = blob.lower()
    return any((s in blob) or (s.lower() in low) for s in _SYNONYMS.get(name, ()))


def _role_ok(e: dict, kind: str) -> bool:
    role = (e.get("role") or "").lower()
    if kind == "select":
        return role in _SELECT_ROLES or bool(e.get("options"))
    if kind == "text":
        return role in _TEXT_ROLES or bool(e.get("contenteditable"))
    if kind == "button":
        return role in _BUTTON_ROLES
    return True


def detect_field(elements: list[dict], name: str, kind: str) -> Optional[dict]:
    # prefer an element matching BOTH the synonym and the expected role.
    typed = [e for e in elements if _matches(e, name) and _role_ok(e, kind)]
    if typed:
        return typed[0]
    loose = [e for e in elements if _matches(e, name)]
    return loose[0] if loose else None


def detected_field_names(elements: list[dict], spec: list[dict]) -> list[str]:
    return [f["name"] for f in spec
            if detect_field(elements, f["name"], f.get("kind", "text")) is not None]


def run(spec: list[dict], *, ops: Any) -> dict[str, Any]:
    """Fill the form per spec and submit. Returns {query_attempted, result_found,
    fields_detected, filled_fields, why_stopped, result_table}."""
    rec: dict[str, Any] = {"query_attempted": False, "result_found": False,
                           "fields_detected": [], "filled_fields": [],
                           "why_stopped": "", "result_table": None, "candidate_count": 0}
    cancelled = getattr(ops, "cancelled", lambda: False)
    if cancelled():
        rec["why_stopped"] = "task_cancelled"
        return rec
    obs = ops.observe() or {}
    els = obs.get("elements", []) or []
    rec["candidate_count"] = len(els)
    # per-layer perception counts for the trace (§5.5): which layer saw the form.
    rec["dom_candidates_count"] = obs.get("dom_candidates_count", 0)
    rec["uia_candidates_count"] = obs.get("uia_candidates_count", 0)
    rec["vision_candidates_count"] = obs.get("vision_candidates_count", 0)
    rec["fields_detected"] = detected_field_names(els, spec)
    if not els:
        rec["why_stopped"] = "form_fields_not_detected"
        return rec

    for f in spec:
        if cancelled():
            rec["why_stopped"] = "task_cancelled"
            return rec
        name, kind, value = f["name"], f.get("kind", "text"), f.get("value", "")
        el = detect_field(els, name, kind)
        if el is None:
            if f.get("required"):
                rec["why_stopped"] = f"{name}_field_not_found"
                return rec
            continue  # relax optional fields (e.g. building_type) — don't fail
        if kind == "text":
            ops.fill_text(el, value)
            rec["filled_fields"].append(name)
        elif kind == "select":
            ops.select_option(el, value, f.get("options") or [value])
            rec["filled_fields"].append(name)
        elif kind == "button":
            rec["query_attempted"] = True
            ops.click(el)

    # verify a result region appeared.
    if cancelled():
        rec["why_stopped"] = "task_cancelled"
        return rec
    after = ops.observe() or {}
    if cancelled():
        rec["why_stopped"] = "task_cancelled"
        return rec
    table = ops.extract_table() if hasattr(ops, "extract_table") else {"present": False}
    rec["result_table"] = table
    if table and table.get("present"):
        rec["result_found"] = True
    else:
        rec["why_stopped"] = rec["why_stopped"] or "result_table_not_found"
    return rec
