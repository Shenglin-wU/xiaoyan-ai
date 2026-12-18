"""通用 Agent 核心 §三: the DOM/CDP eye — profile manager builds the right launch args,
the connector is honest without a debuggable Chrome, dom_reader normalises the skeleton
from a mocked CDP page, and dom_action_executor addresses elements generically."""

from __future__ import annotations

from app.browser import chrome_profile_manager as cpm
from app.browser import cdp_connector, dom_action_executor, dom_reader


def test_launch_args_use_dedicated_profile_and_port():
    args = cpm.launch_args(port=9333, profile="C:/x/prof")
    assert "--remote-debugging-port=9333" in args
    assert "--user-data-dir=C:/x/prof" in args
    assert "--no-first-run" in args
    assert "--start-maximized" in args


def test_connector_honest_without_cdp(monkeypatch):
    monkeypatch.setattr(cdp_connector, "endpoint", lambda port=9222: None)
    cdp_connector.set_auto_launch(False)
    monkeypatch.setattr("app.db.database.get_setting", lambda k, d=None: False)
    r = cdp_connector.with_page(lambda p: "x")
    assert r["available"] is False
    assert r["reason"] in ("no_cdp", "playwright_unavailable")


def test_dom_reader_normalises_skeleton(monkeypatch):
    fake = {"available": True, "result": {
        "url": "https://lvr.land.moi.gov.tw/", "title": "實價登錄",
        "selected_text_length": 0,
        "elements": [
            {"ref": "dom:0", "tag": "select", "role": "combobox", "type": "",
             "label": "縣市", "contenteditable": False, "bounds": [10, 10, 110, 40]},
            {"ref": "dom:1", "tag": "button", "role": "button", "type": "submit",
             "label": "查詢", "contenteditable": False, "bounds": [10, 60, 80, 90]}]}}
    monkeypatch.setattr(cdp_connector, "with_page", lambda fn, **k: fake)
    obs = dom_reader.read("H")
    assert obs["available"] is True and obs["source"] == "dom"
    assert obs["url"].startswith("https://lvr")
    assert obs["elements"][0]["label"] == "縣市"
    assert obs["elements"][0]["clickable_point"] is None
    assert obs["elements"][0]["coordinate_space"] == "viewport"


def test_dom_reader_no_cdp_is_honest(monkeypatch):
    monkeypatch.setattr(cdp_connector, "with_page",
                        lambda fn, **k: {"available": False, "result": None, "reason": "no_cdp"})
    obs = dom_reader.read("H")
    assert obs["available"] is False and obs["reason"] == "no_cdp" and obs["elements"] == []


def test_dom_action_executor_addresses_by_token(monkeypatch):
    seen = {}

    class P:  # a fake page+frame (frame-aware addressing)
        @property
        def frames(self):
            return [self]
        @property
        def main_frame(self):
            return self
        def click(self, sel, **kw):
            seen["click"] = sel
        def fill(self, sel, text, **kw):
            seen["fill"] = (sel, text)

    monkeypatch.setattr(cdp_connector, "with_page",
                        lambda fn, **k: {"available": True, "result": fn(P())})
    # frame-qualified token: dom:<frame>:<i>
    assert dom_action_executor.click("dom:1:5")["success"] is True
    assert seen["click"] == '[data-xiaoyan-dom="5"]'
    dom_action_executor.fill("dom:1:2", "民生街")
    assert seen["fill"] == ('[data-xiaoyan-dom="2"]', "民生街")
