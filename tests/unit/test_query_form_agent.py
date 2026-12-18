"""通用 Web Agent §二/§八: the generic Query Form Agent maps fields by label/role and
fills+searches; on a missing required field it returns a SPECIFIC why_stopped (never
'site abnormal'). Site-agnostic; ops injected."""

from __future__ import annotations

from app.agent import real_price_query
from app.browser import query_form_agent as qfa


def _full_form():
    return [
        {"role": "combobox", "label": "縣市", "clickable_point": [10, 10]},
        {"role": "combobox", "label": "鄉鎮市區", "clickable_point": [20, 10]},
        {"role": "textbox", "label": "關鍵字（路名/社區）", "clickable_point": [30, 10]},
        {"role": "combobox", "label": "建物型態", "clickable_point": [40, 10]},
        {"role": "button", "label": "查詢", "clickable_point": [50, 10]},
    ]


class Ops:
    def __init__(self, elements, table_present):
        self._els = elements
        self._table = table_present
        self.fills, self.selects, self.clicks = [], [], []

    def observe(self):
        return {"elements": self._els}

    def fill_text(self, el, v):
        self.fills.append((el.get("label"), v))

    def select_option(self, el, v, opts):
        self.selects.append((el.get("label"), v))

    def click(self, el):
        self.clicks.append(el.get("label"))

    def extract_table(self):
        rows = [{"label": "成交 1200萬"}] * 5 if self._table else []
        return {"present": self._table, "rows": rows}


_SPEC = real_price_query.field_spec(
    real_price_query.parse("幫我查實價登錄 桃園市楊梅區中正路附近大樓的實價"))


def test_full_form_fills_and_searches():
    ops = Ops(_full_form(), table_present=True)
    r = qfa.run(_SPEC, ops=ops)
    assert r["result_found"] is True and r["why_stopped"] == ""
    assert "city" in r["fields_detected"] and "district" in r["fields_detected"]
    assert ("縣市", "桃園市") in ops.selects
    assert ops.clicks == ["查詢"]                  # pressed search


def test_missing_city_gives_specific_why_stopped():
    els = [e for e in _full_form() if e["label"] != "縣市"]
    r = qfa.run(_SPEC, ops=Ops(els, table_present=True))
    assert r["result_found"] is False
    assert r["why_stopped"] == "city_field_not_found"   # specific, not "site abnormal"


def test_optional_building_type_relaxed():
    els = [e for e in _full_form() if e["label"] != "建物型態"]
    r = qfa.run(_SPEC, ops=Ops(els, table_present=True))
    assert r["result_found"] is True                # building_type optional → not a failure


def test_no_result_table_reports_step():
    r = qfa.run(_SPEC, ops=Ops(_full_form(), table_present=False))
    assert r["result_found"] is False and r["why_stopped"] == "result_table_not_found"
    assert r["query_attempted"] is True             # we did press search
