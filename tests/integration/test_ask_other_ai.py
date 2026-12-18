"""ask_other_ai on the real, normal browser.

A local chat page stands in for ChatGPT / Gemini: its box takes the focus, Enter shows
the question as the owner's bubble and the answer arrives a few words at a time. The
tool must type the question, send it, wait until the answer stops growing and bring
back the answer only - not the page's furniture, not the question. Skipped where there
is no desktop browser with a readable page.
"""

from __future__ import annotations

import os
import time
import uuid

import pytest

from app import paths
from app.agent import executor
from app.tools import manifest


def _ready() -> bool:
    try:
        from app.browser import existing_browser_executor as executor_
        from app.browser import windows_uia_bridge as bridge

        return bridge.full_tree_available() and bool(executor_.find_normal_browser_window())
    except Exception:  # noqa: BLE001
        return False


# Opens a window in the owner's own Chrome and types into it (own_chrome.own_window): only with
# an explicit XIAOYAN_LIVE_WEB=1, never merely because a browser happens to be open (2026-11-30
# audit). The opt-in is checked first, so nothing is looked at without it.
pytestmark = pytest.mark.skipif(os.environ.get("XIAOYAN_LIVE_WEB") != "1" or not _ready(),
                                reason="drives the owner's Chrome: only with XIAOYAN_LIVE_WEB=1 and a normal browser")

_PAGE = """<!doctype html><meta charset=utf-8><title>{title}</title>
<style>body{{font:16px sans-serif}} textarea{{width:600px;height:60px}}</style>
<h1>測試聊天 AI</h1><p>測試 AI 可能會出錯。</p>
<div id=log></div>
<textarea id=box aria-label="問問測試AI" autofocus placeholder="問問測試AI"></textarea>
<script>
const box = document.getElementById('box'), log = document.getElementById('log');
box.focus();
box.addEventListener('keydown', e => {{
  if (e.key !== 'Enter' || e.shiftKey) return;
  e.preventDefault();
  const q = box.value.trim(); if (!q) return;
  box.value = '';
  const u = document.createElement('p'); u.textContent = q; log.appendChild(u);
  const a = document.createElement('p'); log.appendChild(a);
  const words = ['測試AI回答：', '最高的山', '是玉山，', '海拔', '3952', '公尺。'];
  let i = 0;
  setTimeout(function tick() {{
    a.textContent += words[i++];
    if (i < words.length) setTimeout(tick, 600);
  }}, 1500);
}});
</script>"""


def test_a_question_goes_to_a_chat_page_and_only_the_answer_comes_back(monkeypatch):
    from app.browser import runtime_router

    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    title = f"小言問AI測試{uuid.uuid4().hex[:4]}"
    folder = paths.UPLOADS_PATH / "ask_ai_test"
    folder.mkdir(parents=True, exist_ok=True)
    page = folder / f"{title}.html"
    page.write_text(_PAGE.format(title=title), encoding="utf-8")
    from tests.integration import own_chrome

    # In a Chrome window of the test's own: in the owner's window the new tab's typing
    # went wherever the owner was working (a release check failed 2 of 3 runs while the
    # owner used the PC, 2026-11-04), and the test drove the owner's tabs.
    try:
        with own_chrome.own_window():
            r = executor.run_tool("ask_other_ai", {"url": page.as_uri(),
                                                   "question": "台灣最高的山是哪座？",
                                                   "wait_seconds": 60})
        assert r.success and r.verified, r.summary
        answer = r.data["answer"]
        assert "玉山" in answer and "3952" in answer and "公尺" in answer, answer
        assert "台灣最高的山是哪座" not in answer and "可能會出錯" not in answer, answer
        assert r.data["complete"] is True
        manifest.record([{"tool_name": "ask_other_ai",
                          "test_name": "test_a_question_goes_to_a_chat_page_and_only_the_answer_comes_back",
                          "passed": True}])
    finally:
        deadline = time.time() + 10
        while time.time() < deadline:
            titles = [t.get("title", "") for t in runtime_router.execute("list_tabs", {}).get("tabs", [])]
            if not any(title in t for t in titles):
                break
            runtime_router.execute("close_named_tab", {"title": title, "all": True})
            time.sleep(0.5)
