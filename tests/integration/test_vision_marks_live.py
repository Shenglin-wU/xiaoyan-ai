"""Numbered marks in the owner's Chrome: a local page whose buttons are drawn icons with
no accessible names, so accessibility sees four nameless buttons and the perception hub
needs a look. The look goes out with numbered boxes; the model names the heart by its
number, and the point used is inside the heart button's own box - clicking it presses it.

Live: drives the owner's Chrome and asks the vision model, so it runs only with
XIAOYAN_LIVE_WEB=1."""

from __future__ import annotations

import os
import time

import pytest

from tests.integration.own_chrome import own_window, real_keys, serve

_SVG = '<svg width="60" height="60" viewBox="0 0 60 60">{}</svg>'
PAGE = ("""<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><title>圖示按鈕測試</title>
<style>button{width:96px;height:96px;margin:30px;background:#fff;border:2px solid #999}</style></head><body>
<h1>圖示按鈕測試</h1>"""
        + '<button onclick="document.title=\'按了搜尋\'">' + _SVG.format(
            '<circle cx="25" cy="25" r="14" stroke="#333" stroke-width="5" fill="none"/>'
            '<line x1="35" y1="35" x2="52" y2="52" stroke="#333" stroke-width="6"/>') + "</button>"
        + '<button onclick="document.title=\'按了愛心\'">' + _SVG.format(
            '<path d="M30 52 L8 28 A12 12 0 0 1 30 14 A12 12 0 0 1 52 28 Z" fill="#e0245e"/>') + "</button>"
        + '<button onclick="document.title=\'按了垃圾桶\'">' + _SVG.format(
            '<rect x="16" y="18" width="28" height="34" fill="#555"/><rect x="10" y="10" width="40" height="6" '
            'fill="#555"/>') + "</button>"
        + '<button onclick="document.title=\'按了星星\'">' + _SVG.format(
            '<polygon points="30,6 37,24 56,24 41,36 46,54 30,43 14,54 19,36 4,24 23,24" fill="#f5b301"/>')
        + "</button></body></html>")


@pytest.mark.skipif(os.environ.get("XIAOYAN_LIVE_WEB") != "1", reason="drives the owner's Chrome")
def test_the_heart_is_named_by_its_number_and_pressed(monkeypatch):
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    from app.browser import perception_hub, runtime_router
    from app.browser import windows_uia_bridge as bridge
    from app.desktop import input_controller
    from app.tools.registry import dispatch, ensure_loaded

    ensure_loaded()
    with real_keys(), own_window() as window, serve({"/icons": PAGE}) as base:
        assert dispatch("browser_open_new_tab", {"url": base + "/icons"}).success
        time.sleep(2.0)
        buttons = [e for e in bridge.page_elements_for_window(window).get("elements") or []
                   if e.get("role") == "button"]
        assert len(buttons) == 4 and not any(e.get("name") for e in buttons), buttons
        heart_box = buttons[1]["bounds"]
        obs = perception_hub.observe(window, goal="按愛心按鈕")
        assert obs.get("vision_used"), obs.get("vision_reason")
        seen = [e for e in obs.get("elements") or [] if e.get("source") == "vision"]
        heart = next((e for e in seen if "心" in str(e.get("label") or e.get("name") or "")), None)
        assert heart, [(e.get("label"), e.get("bounds")) for e in seen]
        x, y = heart.get("clickable_point") or heart.get("point")
        assert heart_box[0] <= x <= heart_box[2] and heart_box[1] <= y <= heart_box[3], (heart, heart_box)
        assert input_controller.click_screen(int(x), int(y), expect_window=window).get("success")
        time.sleep(1.0)
        title = runtime_router.execute("get_current_url", {}, timeout=10).get("title") or ""
        assert "按了愛心" in title, title
