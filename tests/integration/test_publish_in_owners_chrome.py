"""The publish button found, pressed and checked in the owner's own Chrome, on a local
page that behaves like a social composer (nothing leaves the machine: the page is
served from 127.0.0.1 and its 「發佈」 only moves the text into its own feed).

Live: drives the owner's Chrome, so it runs only with XIAOYAN_LIVE_WEB=1."""

from __future__ import annotations

import http.server
import os
import threading
import time

import pytest

PAGE = """<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<title>小言發文測試頁</title></head><body>
<main>
<h1>小言發文測試頁</h1>
<div id="feed" role="feed" aria-label="動態"></div>
<div id="composer" role="dialog" aria-label="建立貼文">
  <textarea id="box" aria-label="在想些什麼？" rows="6" cols="60"></textarea>
  <button id="cancel" type="button">取消</button>
  <button id="post" type="button">發佈</button>
</div>
<div id="toast" role="status" aria-live="polite"></div>
</main>
<script>
document.getElementById('post').addEventListener('click', () => {
  const text = document.getElementById('box').value.trim();
  if (!text) return;
  setTimeout(() => {
    const p = document.createElement('p');
    p.textContent = text;
    document.getElementById('feed').appendChild(p);
    document.getElementById('composer').remove();
    document.getElementById('toast').textContent = '貼文已分享';
  }, 1200);
});
</script></body></html>"""


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = PAGE.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.mark.skipif(os.environ.get("XIAOYAN_LIVE_WEB") != "1", reason="drives the owner's Chrome")
def test_a_post_is_pressed_and_seen_in_the_feed_in_the_owners_chrome(monkeypatch):
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    from app.browser import runtime_router
    from app.tools import manifest
    from app.tools.registry import dispatch, ensure_loaded

    ensure_loaded()
    # Its own Chrome window: the owner's tabs are never in the window the test works in.
    import subprocess

    from app.browser import tab_strip_reader
    from app.desktop.drivers import windows_uia as wd

    def chrome_windows():
        return {str(w["window_handle"]) for w in wd.list_windows(max_windows=400)
                if "chrome" in str(w.get("process_name", "")).lower()
                and str(w.get("title", "")).endswith("Google Chrome")}

    before = chrome_windows()
    subprocess.Popen([r"C:\Program Files\Google\Chrome\Application\chrome.exe", "--new-window", "about:blank"])
    mine = set()
    for _ in range(20):
        time.sleep(0.5)
        mine = chrome_windows() - before
        if mine:
            break
    assert mine, "no test window"
    window = next(iter(mine))
    runtime_router._NORMAL_HANDLE["handle"] = window
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/compose"
    post = "小言發文測試：週末看房重點整理，交通、生活圈、社區管理都要看。"
    try:
        opened = dispatch("browser_open_new_tab", {"url": url})
        assert opened.success, opened.summary
        time.sleep(1.5)
        snap = dispatch("browser_snapshot", {"goal": "發文框 發佈"})
        assert snap.success, snap.summary
        box = next(e for items in (snap.data.get("groups") or {}).values() for e in items
                   if e.get("role") == "edit" and "在想" in str(e.get("name") or ""))
        typed = dispatch("browser_type", {"target_ref": box["ref"], "text": post,
                                          "revision": snap.data.get("revision")})
        assert typed.success, typed.summary

        found = dispatch("browser_find_primary_commit_action", {"action_type": "publish"})
        assert found.success and found.data["primary"]["name"] == "發佈", found.data
        assert all(c["name"] != "取消" for c in found.data["candidates"])

        done = dispatch("browser_commit_action", {"target_ref": found.data["primary"]["ref"],
                                                  "action_type": "publish"})
        assert done.success and done.verified, (done.summary, done.data)
        assert "feed_has_content" in done.verification_evidence or "success_toast" in done.verification_evidence
        manifest.record([{"tool_name": n, "test_name": "test_a_post_is_pressed_and_seen_in_the_feed_in_the_owners_chrome",
                          "passed": True} for n in ("browser_find_primary_commit_action", "browser_commit_action")])
    finally:
        for tab in [t.get("title", "") for t in tab_strip_reader.read_tabs(window).get("tabs") or []]:
            runtime_router._close_named_tab(window, {"title": tab})
        server.shutdown()
