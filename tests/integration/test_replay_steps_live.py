"""browser_steps by name in the owner's Chrome: a local form builder, no page read given
to the steps at all. The title is found by its name, 「新增問題」 adds a question (the
page moves), the new question takes the typing at the cursor, and a later step finds
the FIRST of the two 「問題」 fields on a fresh read and replaces what it holds.

Live: drives the owner's Chrome, so it runs only with XIAOYAN_LIVE_WEB=1."""

from __future__ import annotations

import os
import time

import pytest

from tests.integration.own_chrome import own_window, serve

PAGE = """<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><title>表單測試</title>
<style>input{font-size:20px;margin:8px;width:360px}button{font-size:20px;margin:8px}</style></head>
<body><h1>表單測試</h1>
<input aria-label="表單標題"><div id="qs"></div>
<button type="button" id="add">新增問題</button>
<script>
document.getElementById('add').onclick = () => {
  const box = document.createElement('div');
  box.innerHTML = '<input aria-label="問題">';
  document.getElementById('qs').appendChild(box);
  box.querySelector('input').focus();
};
</script></body></html>"""


@pytest.mark.skipif(os.environ.get("XIAOYAN_LIVE_WEB") != "1", reason="drives the owner's Chrome")
def test_a_form_is_filled_by_names_alone(monkeypatch):
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    from app.browser import windows_uia_bridge as bridge
    from app.tools.registry import dispatch, ensure_loaded

    ensure_loaded()
    with own_window() as window, serve({"/form": PAGE}) as base:
        assert dispatch("browser_open_new_tab", {"url": base + "/form"}).success
        time.sleep(2.0)
        r = dispatch("browser_steps", {"steps": [
            {"do": "type", "target_name": "表單標題", "text": "烤肉報名"},
            {"do": "click", "target_name": "新增問題"},
            {"do": "type", "text": "姓名"},
            {"do": "click", "target_name": "新增問題"},
            {"do": "type", "text": "電話"},
            {"do": "type", "target_name": "問題", "which": "first", "text": "參加者姓名"}]})
        assert r.success, (r.summary, r.error_message, r.data.get("steps"))
        time.sleep(0.8)
        edits = [e for e in bridge.page_elements_for_window(window).get("elements") or []
                 if e.get("role") == "edit"]
        values = {(e.get("name"), e.get("value")) for e in edits}
        assert ("表單標題", "烤肉報名") in values, values
        questions = [e.get("value") for e in edits if e.get("name") == "問題"]
        assert questions == ["參加者姓名", "電話"], questions
        replay = [s.get("replay") for s in r.data["steps"]]
        assert replay[5] == {"do": "type", "target_name": "問題", "role": "edit", "which": "first"}
