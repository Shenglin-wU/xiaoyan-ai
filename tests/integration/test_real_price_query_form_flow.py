"""通用 Web Agent §二/§八 (整合層): real-price flow — once the site is open, the Query
Form Agent fills city/district/keyword and searches; failures are SPECIFIC and never
'official site/API abnormal'. Driven through the real real_price_agent + query_form_agent
with injected page observations (no live site).
"""

from __future__ import annotations

from app.agent import real_price_query as rpq
from app.browser import real_price_agent


class Ops:
    def __init__(self, els, table):
        self._els, self._table = els, table
        self.clicks = []

    def observe(self):
        return {"elements": self._els}

    def fill_text(self, el, v):
        pass

    def select_option(self, el, v, opts):
        pass

    def click(self, el):
        self.clicks.append(el.get("label"))

    def extract_table(self):
        return {"present": self._table, "rows": [{"label": "2024/05 中正路 大樓 1200萬"}] * 5}


_FORM = [
    {"role": "combobox", "label": "縣市", "clickable_point": [1, 1]},
    {"role": "combobox", "label": "鄉鎮市區", "clickable_point": [2, 1]},
    {"role": "textbox", "label": "關鍵字", "clickable_point": [3, 1]},
    {"role": "button", "label": "查詢", "clickable_point": [4, 1]},
]


def test_full_flow_searches_and_succeeds():
    parsed = rpq.parse("幫我查實價登錄 桃園市楊梅區中正路附近大樓的實價")
    r = real_price_agent.run(parsed, ops=Ops(_FORM, table=True))
    assert r["result"] == "success"
    assert "city" in r["fields_detected"]


def test_city_field_missing_is_specific_not_site_abnormal():
    parsed = rpq.parse("幫我查實價登錄 桃園市楊梅區中正路附近大樓的實價")
    els = [e for e in _FORM if e["label"] != "縣市"]
    r = real_price_agent.run(parsed, ops=Ops(els, table=True))
    assert r["result"] == "partial"
    assert r["why_stopped"] == "city_field_not_found"
    assert "abnormal" not in r["why_stopped"] and "異常" not in r["why_stopped"]
