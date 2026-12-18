"""通用 Web Agent §二: real-price parse + agent. The agent uses the generic Query Form
Agent (not free LLM operation); once the site is open, failures are specific, never
'official site/API abnormal'."""

from __future__ import annotations

from app.agent import real_price_query as rpq
from app.browser import real_price_agent


def test_parse_location_and_type():
    p = rpq.parse("幫我查實價登錄 桃園市楊梅區中正路附近大樓的實價")
    assert p["city"] == "桃園市" and p["district"] == "楊梅區"
    assert p["keyword"] == "中正路" and p["building_type"] == "大樓"
    assert p["transaction_type"] == "買賣"


def test_field_spec_order_and_optionality():
    spec = rpq.field_spec(rpq.parse("桃園市楊梅區中正路大樓"))
    names = [f["name"] for f in spec]
    assert names[0] == "city" and names[-1] == "search"
    bt = next(f for f in spec if f["name"] == "building_type")
    assert bt["required"] is False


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
        return {"present": self._table, "rows": [{"label": "成交 1500萬"}] * 4}


_ELS = [
    {"role": "combobox", "label": "縣市", "clickable_point": [1, 1]},
    {"role": "combobox", "label": "鄉鎮市區", "clickable_point": [2, 1]},
    {"role": "textbox", "label": "關鍵字", "clickable_point": [3, 1]},
    {"role": "button", "label": "查詢", "clickable_point": [4, 1]},
]


def test_agent_success_summarises():
    parsed = rpq.parse("桃園市楊梅區中正路大樓")
    r = real_price_agent.run(parsed, ops=Ops(_ELS, table=True))
    assert r["result"] == "success" and r["summary"]


def test_agent_partial_when_no_results_is_specific():
    parsed = rpq.parse("桃園市楊梅區中正路大樓")
    r = real_price_agent.run(parsed, ops=Ops(_ELS, table=False))
    assert r["result"] == "partial"
    assert r["why_stopped"] == "result_table_not_found"   # specific step, not "abnormal"
