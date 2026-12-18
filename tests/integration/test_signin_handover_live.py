"""browser_wait_for_signin in the owner's Chrome: a local page shows a sign-in form and,
a few seconds later, the page behind it (standing in for the owner signing in). The
tool must notice the wall, wait without touching it, and come back once it is gone.

Live: drives the owner's Chrome, so it runs only with XIAOYAN_LIVE_WEB=1."""

from __future__ import annotations

import os
import time

import pytest

from tests.integration.own_chrome import own_window, serve

LOGIN = """<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><title>登入 測試網站</title></head>
<body><main id="m"><h1>登入</h1>
<label>電子郵件或手機號碼 <input id="u" type="text"></label>
<label>密碼 <input id="p" type="password"></label>
<button id="go" type="button">登入</button><a href="#">忘記密碼？</a><a href="#">建立新帳號</a>
</main><script>
setTimeout(() => { document.title = '我的工作台'; document.getElementById('m').innerHTML =
  '<h1>我的工作台</h1><p>今日待辦 3 件</p><button type="button">新增項目</button>'; }, 9000);
</script></body></html>"""


@pytest.mark.skipif(os.environ.get("XIAOYAN_LIVE_WEB") != "1", reason="drives the owner's Chrome")
def test_the_owner_signs_in_and_the_job_goes_on(monkeypatch):
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    from app.tools import manifest
    from app.tools.registry import dispatch, ensure_loaded

    ensure_loaded()
    with own_window(), serve({"/login": LOGIN}) as base:
        opened = dispatch("browser_open_new_tab", {"url": base + "/login"})
        assert opened.success, opened.summary
        time.sleep(1.5)
        snap = dispatch("browser_snapshot", {})
        assert (snap.data.get("obstruction") or {}).get("reason") == "login_required", snap.data.get("obstruction")
        assert snap.data["obstruction"]["next"] == "browser_wait_for_signin"
        t0 = time.monotonic()
        r = dispatch("browser_wait_for_signin", {"site": "測試網站", "timeout_s": 60})
        assert r.success and r.verified, (r.summary, r.error_message)
        assert r.data["wall"] == "login_required" and 4 < r.data["waited_s"] < 30
        assert time.monotonic() - t0 < 40
        again = dispatch("browser_wait_for_signin", {"timeout_s": 30})     # nothing to wait for now
        assert again.success and again.data["waited_s"] == 0
        manifest.record([{"tool_name": "browser_wait_for_signin",
                          "test_name": "test_the_owner_signs_in_and_the_job_goes_on", "passed": True}])
