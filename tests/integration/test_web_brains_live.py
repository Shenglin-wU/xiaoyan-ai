"""Code and pictures from a web chat, on the real Chrome (XIAOYAN_LIVE_WEB=1).

Local pages stand in for the Claude and ChatGPT web pages, in a Chrome window of the
test's own (the owner's AI accounts are never used by a test):

- a chat that answers with a program in a code block and offers a 「複製」 button: the
  answer must come back as the page copies it (a program's indentation kept), and the
  owner's clipboard must be what it was before;
- a chat that draws: 「正在建立圖片」, then a picture with a 「下載」 button; the picture
  must arrive in Downloads (and is removed again by the test).
"""

from __future__ import annotations

import base64
import io
import os
import time
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("XIAOYAN_LIVE_WEB") != "1",
                                reason="drives the real Chrome and keyboard (XIAOYAN_LIVE_WEB=1)")

_CODE_PAGE = """<!doctype html><meta charset=utf-8><title>{title}</title>
<style>body{{font:16px sans-serif}} textarea{{width:600px;height:60px}}</style>
<h1>測試寫程式 AI</h1>
<div id=log></div>
<textarea id=box aria-label="問問測試AI" autofocus placeholder="問問測試AI"></textarea>
<script>
const box = document.getElementById('box'), log = document.getElementById('log');
const md = "好的，這樣寫：\\n\\n```python\\nfor i in range(3):\\n    if i % 2 == 0:\\n        print(i)\\n```\\n\\n只印出偶數。";
box.focus();
box.addEventListener('keydown', e => {{
  if (e.key !== 'Enter' || e.shiftKey) return;
  e.preventDefault();
  const q = box.value.trim(); if (!q) return;
  box.value = '';
  const u = document.createElement('p'); u.textContent = q; log.appendChild(u);
  setTimeout(() => {{
    const a = document.createElement('div');
    a.innerHTML = '<p>好的，這樣寫：</p><pre><code>for i in range(3):\\n    if i % 2 == 0:\\n        print(i)</code></pre>'
                + '<p>只印出偶數。</p>';
    const b = document.createElement('button'); b.textContent = '複製'; b.setAttribute('aria-label', '複製');
    b.onclick = async () => {{
      try {{ await navigator.clipboard.writeText(md); }}
      catch (err) {{
        const t = document.createElement('textarea'); t.value = md; document.body.appendChild(t);
        t.select(); document.execCommand('copy'); t.remove();
      }}
    }};
    log.appendChild(a); log.appendChild(b);
  }}, 1500);
}});
</script>"""

_DRAW_PAGE = """<!doctype html><meta charset=utf-8><title>{title}</title>
<style>body{{font:16px sans-serif}} textarea{{width:600px;height:60px}}</style>
<h1>測試畫圖 AI</h1>
<div id=log></div>
<textarea id=box aria-label="問問測試AI" autofocus placeholder="問問測試AI"></textarea>
<script>
const box = document.getElementById('box'), log = document.getElementById('log');
const png = "data:image/png;base64,{png}";
box.focus();
box.addEventListener('keydown', e => {{
  if (e.key !== 'Enter' || e.shiftKey) return;
  e.preventDefault();
  const q = box.value.trim(); if (!q) return;
  box.value = '';
  const u = document.createElement('p'); u.textContent = q; log.appendChild(u);
  const a = document.createElement('p'); a.textContent = '好的，我來畫。'; log.appendChild(a);
  const busy = document.createElement('p'); busy.textContent = '正在建立圖片'; log.appendChild(busy);
  setTimeout(() => {{
    busy.textContent = '圖片已建立';
    const img = document.createElement('img'); img.src = png; img.alt = '已產生的圖片';
    img.width = 320; img.height = 320; log.appendChild(img);
    const b = document.createElement('button'); b.textContent = '下載'; b.setAttribute('aria-label', '下載');
    b.onclick = () => {{ const l = document.createElement('a'); l.href = png; l.download = '{file}';
                         document.body.appendChild(l); l.click(); l.remove(); }};
    log.appendChild(b);
  }}, 8000);
}});
</script>"""


def _picture() -> str:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (320, 320), (230, 140, 40)).save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode()


def test_code_comes_back_as_the_page_copies_it_and_the_clipboard_is_put_back(monkeypatch):
    from app.browser import ask_ai
    from app.system import clipboard
    from tests.integration import own_chrome

    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    ask_ai._ASKED.clear()
    title = f"小言寫程式測試{uuid.uuid4().hex[:4]}"
    marker = f"主人剪貼簿原本的內容 {uuid.uuid4().hex[:6]}"
    assert clipboard.write_text(marker).ok
    with own_chrome.serve({"/chat": _CODE_PAGE.format(title=title)}) as base, own_chrome.own_window():
        r = ask_ai.ask("", "寫一個 Python 程式印出 0 到 2 的偶數", url=f"{base}/chat", wait_s=60,
                       copy=ask_ai.copy_by_page_button)
    assert r["success"] and r["complete"], r
    assert r.get("copied"), r["answer"]
    assert "```python" in r["answer"] and "        print(i)" in r["answer"], r["answer"]
    assert clipboard.read_text().text == marker                   # the owner's clipboard is back


def test_a_drawn_picture_is_downloaded(monkeypatch):
    from app.browser import ask_ai, web_create
    from app.files import service
    from tests.integration import own_chrome

    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    ask_ai._ASKED.clear()
    tag = uuid.uuid4().hex[:6]
    title, file = f"小言畫圖測試{tag}", f"xiaoyan_web_draw_test_{tag}.png"
    page = _DRAW_PAGE.format(title=title, png=_picture(), file=file)
    got = {}
    try:
        with own_chrome.serve({"/draw": page}) as base, own_chrome.own_window():
            started = time.time()
            got = web_create.create("image", "請直接畫一張圖：一顆橘色的方塊", ai="", url=f"{base}/draw",
                                    wait_s=90)
            took = time.time() - started
        assert got.get("success"), got
        path = Path(got["file"])
        assert path.name.startswith("xiaoyan_web_draw_test_") and path.stat().st_size > 100
        assert took < 80, took
    finally:
        if got.get("file") and Path(got["file"]).exists():
            service.move_to_recycle_bin(got["file"])


def test_a_drawn_picture_with_only_a_copy_button_is_taken_by_copying(monkeypatch):
    """ChatGPT's way: 「複製圖像」 beside the picture and no download button (measured on
    the owner's ChatGPT, 2026-11-09). The picture comes back whole; the clipboard is put back."""
    from PIL import Image

    from app.browser import ask_ai, web_create
    from app.system import clipboard
    from tests.integration import own_chrome

    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    ask_ai._ASKED.clear()
    tag = uuid.uuid4().hex[:6]
    page = _DRAW_PAGE.format(title=f"小言複製圖測試{tag}", png=_picture(), file="unused.png").replace(
        "b.textContent = '下載'; b.setAttribute('aria-label', '下載');",
        "b.textContent = '複製圖像'; b.setAttribute('aria-label', '複製圖像');").replace(
        "b.onclick = () => {",
        "b.onclick = async () => { const blob = await (await fetch(png)).blob();"
        " await navigator.clipboard.write([new ClipboardItem({'image/png': blob})]); return;")
    marker = f"主人剪貼簿原本的內容 {tag}"
    owner = clipboard.snapshot()
    try:
        assert clipboard.write_text(marker).ok
        with own_chrome.serve({"/draw": page}) as base, own_chrome.own_window():
            got = web_create.create("image", "請直接畫一張圖：一顆橘色的方塊", ai="", url=f"{base}/draw",
                                    wait_s=90)
        assert got.get("success") and got.get("png"), got
        assert Image.open(io.BytesIO(got["png"])).size == (320, 320)
        assert clipboard.read_text().text == marker
    finally:
        clipboard.restore(owner)
