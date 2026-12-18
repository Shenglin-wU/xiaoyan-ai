"""通用 Agent 核心 §八 (整合層): once the official real-price site is open, the task runs
the deterministic Query Form Agent and stays on the main task — it never jumps to other
sources or reports 'site/API abnormal'. A missing field gives a specific why_stopped.
"""

from __future__ import annotations

from app.agent import real_price_query as rpq
from app.browser import real_price_agent


class Ops:
    def __init__(self, els, table):
        self._els, self._table = els, table

    def observe(self):
        return {"elements": self._els}

    def fill_text(self, el, v):
        pass

    def select_option(self, el, v, opts):
        pass

    def click(self, el):
        pass

    def extract_table(self):
        return {"present": self._table, "rows": [{"label": "2024/06 中正路 大樓 1300萬"}] * 4}


_FORM = [
    {"role": "combobox", "label": "縣市", "clickable_point": [1, 1]},
    {"role": "combobox", "label": "鄉鎮市區", "clickable_point": [2, 1]},
    {"role": "textbox", "label": "關鍵字", "clickable_point": [3, 1]},
    {"role": "button", "label": "查詢", "clickable_point": [4, 1]},
]


def test_stays_on_main_task_and_succeeds():
    parsed = rpq.parse("幫我查實價登錄 桃園市楊梅區中正路附近大樓的實價")
    r = real_price_agent.run(parsed, ops=Ops(_FORM, table=True))
    assert r["result"] == "success"


def test_field_missing_is_specific_never_abnormal():
    parsed = rpq.parse("幫我查實價登錄 桃園市楊梅區中正路附近大樓的實價")
    els = [e for e in _FORM if e["label"] != "鄉鎮市區"]
    r = real_price_agent.run(parsed, ops=Ops(els, table=True))
    assert r["result"] == "partial"
    assert r["why_stopped"] == "district_field_not_found"
    assert "異常" not in r["why_stopped"] and "abnormal" not in r["why_stopped"]
