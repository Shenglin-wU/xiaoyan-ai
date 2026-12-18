"""通用 Agent 核心 §七: when the official page is open but UIA/Vision read no operable
elements, the real-price agent reports form_fields_not_detected (with candidate count),
never 'site abnormal' and never asks the user to do it manually first."""

from __future__ import annotations

from app.agent import real_price_query as rpq
from app.browser import real_price_agent


class EmptyOps:
    def observe(self):
        return {"elements": []}

    def fill_text(self, el, v):
        pass

    def select_option(self, el, v, opts):
        pass

    def click(self, el):
        pass

    def extract_table(self):
        return {"present": False, "rows": []}


def test_no_fields_reports_specific_reason():
    parsed = rpq.parse("幫我查實價登錄 桃園市楊梅區中正路附近大樓的實價")
    r = real_price_agent.run(parsed, ops=EmptyOps())
    assert r["result"] == "partial"
    assert r["why_stopped"] == "form_fields_not_detected"
    assert r["candidate_count"] == 0
    assert "異常" not in r["why_stopped"]
