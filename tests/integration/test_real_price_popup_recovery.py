"""通用 Web Agent §四 (整合層): 實價登錄 as a GENERIC acceptance scenario — when the
site shows an announcement / cookie popup, the web agent safely clears it and continues
the query rather than getting stuck. Driven through the real web_task_entry +
obstruction_detector code paths with injected page observations (no hard-coded site).

NOTE: a fully live 實價登錄 run needs the user's machine + network + the page actually
rendering popups; this exercises the deterministic recovery loop end-to-end offline.
"""

from __future__ import annotations

from app.browser import web_task_entry as wte
from app.agent import target_resolver as tr
from app.agent import execution_strategy as es


class _Ops:
    def __init__(self, observations):
        self.observations = list(observations)
        self.opened = []
        self.clicks = []

    def open_or_switch(self, url):
        self.opened.append(url)
        return {"success": True}

    def observe(self):
        obs = (self.observations.pop(0)
               if len(self.observations) > 1 else self.observations[0])
        # The production browser contract requires a positively observed target
        # domain before any page action.  Keep the fake honest about its page.
        return {"url": "https://lvr.land.moi.gov.tw/", **obs}

    def click(self, point):
        self.clicks.append(point)


def test_real_price_resolves_web_first():
    r = tr.resolve("幫我查實價登錄 桃園市楊梅區中正路附近大樓的實價")
    d = es.decide(r)
    assert r["target_site"] == "real_price" and d["web_first"] is True


def test_announcement_popup_then_query_continues():
    announce = {"elements": [{"label": "內政部實價登錄系統公告", "role": "text"},
                             {"label": "我知道了", "role": "button", "clickable_point": [12, 8]}]}
    ready = {"elements": [{"label": "縣市", "role": "combobox"},
                          {"label": "查詢", "role": "button"}]}
    ops = _Ops([announce, ready])
    res = wte.run(target_url="https://lvr.land.moi.gov.tw/", ops=ops, is_cancelled=lambda: False)
    assert res["result"] == wte.OBSERVED              # not stuck
    assert ops.opened == ["https://lvr.land.moi.gov.tw/"]
    assert ops.clicks == [[12, 8]]                    # safely closed the announcement
    assert "announcement" in res["obstructions_handled"]


def test_captcha_stops_with_needs_user_attention():
    captcha = {"elements": [{"label": "請完成安全驗證 我不是機器人"}]}
    ops = _Ops([captcha])
    res = wte.run(target_url="https://lvr.land.moi.gov.tw/", ops=ops, is_cancelled=lambda: False)
    assert res["result"] == wte.NEEDS_USER_ATTENTION and res["reason"] == "captcha_detected"


def test_browser_notification_prompt_auto_blocked_then_resumes():
    # §3.5: Chrome 「顯示通知／允許／封鎖」 → auto-block, resume the query task.
    prompt = {"elements": [
        {"label": "lvr.land.moi.gov.tw 要求下列權限", "role": "text"},
        {"label": "顯示通知", "role": "text"},
        {"label": "允許", "role": "button", "clickable_point": [80, 12]},
        {"label": "封鎖", "role": "button", "clickable_point": [120, 12]}]}
    ready = {"elements": [{"label": "縣市", "role": "combobox"},
                          {"label": "查詢", "role": "button"}]}
    ops = _Ops([prompt, ready])
    res = wte.run(target_url="https://lvr.land.moi.gov.tw/", ops=ops, is_cancelled=lambda: False)
    assert res["result"] == wte.OBSERVED                       # not stuck
    assert res["browser_permission_prompt_detected"] is True
    assert res["permission_action"] == "block"
    assert res["resumed_original_task"] is True
    assert ops.clicks == [[120, 12]]                           # clicked 封鎖, not 允許
