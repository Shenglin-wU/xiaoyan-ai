"""Watching a demonstration in the owner's Chrome (2026-11-07): a local sign-up page is
opened, a field is clicked into and filled, a named button is pressed and Enter is
pressed in a second field - and the watcher names each of them, by accessibility.

The clicks here are injected by the test (SendInput), which the real watcher ignores on
purpose (小言's own clicks are not the owner's demonstration); the test turns that off.

Live: drives the mouse and keyboard, so it runs only with XIAOYAN_LIVE_WEB=1.
"""
from __future__ import annotations

import os
import time

import pytest

from tests.integration.own_chrome import own_window, serve

PAGE = """<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><title>報名測試</title>
<style>input{font-size:22px;margin:10px;width:380px}button{font-size:22px;margin:10px}</style></head>
<body><h1>報名測試</h1>
<input aria-label="姓名"><br>
<button type="button" id="next" onclick="document.getElementById('done').textContent='好'">下一步</button><br>
<input aria-label="備註"><div id="done"></div>
</body></html>"""


def _center(window, name, role):
    from app.browser import windows_uia_bridge as bridge

    for e in bridge.page_elements_for_window(window).get("elements") or []:
        if e.get("name") == name and e.get("role") == role and e.get("bounds"):
            left, top, right, bottom = e["bounds"]
            return (left + right) // 2, (top + bottom) // 2
    raise AssertionError(f"{name} not on the page")


@pytest.mark.skipif(os.environ.get("XIAOYAN_LIVE_WEB") != "1", reason="drives the mouse and keyboard")
def test_the_watcher_names_what_was_done_on_a_page(monkeypatch):
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    from app.desktop import demonstration, demonstration_watch, input_controller
    from app.tools.registry import dispatch, ensure_loaded

    ensure_loaded()
    with own_window() as window, serve({"/signup": PAGE}) as base:
        assert dispatch("browser_open_new_tab", {"url": base + "/signup"}).success
        time.sleep(2.0)
        rec = demonstration.Recorder(now=time.monotonic, look=lambda: None)
        rec.start()
        watcher = demonstration_watch.Watcher(rec.act, include_injected=True)
        assert watcher.start()
        try:
            time.sleep(2.0)                                 # the address is read first
            x, y = _center(window, "姓名", "edit")
            input_controller.click_screen(x, y)
            time.sleep(0.4)
            input_controller.type_text("王大明")
            time.sleep(0.6)
            x, y = _center(window, "下一步", "button")
            input_controller.click_screen(x, y)
            time.sleep(0.6)
            x, y = _center(window, "備註", "edit")
            input_controller.click_screen(x, y)
            time.sleep(0.4)
            input_controller.type_text("素食")
            time.sleep(0.5)
            input_controller.press("enter")
            time.sleep(0.8)
        finally:
            watcher.stop()
        steps = rec.summary()
        actions = [a for s in steps for a in s.get("actions") or []]
        assert {"do": "type", "target_name": "姓名", "role": "edit", "example": "王大明"} in actions, actions
        assert {"do": "click", "target_name": "下一步", "role": "button"} in actions, actions
        assert {"do": "type", "target_name": "備註", "role": "edit", "example": "素食"} in actions, actions
        assert {"do": "key", "key": "Enter"} in actions, actions
        assert any(a["do"] == "open" and a["url"].endswith("/signup") for a in actions), actions
        text = demonstration.as_instruction(steps)
        assert "點「下一步」" in text and "browser_steps" in text
