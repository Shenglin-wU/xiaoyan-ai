"""A Chrome window of the test's own, and a local page server, for live tests that drive
the owner's real Chrome (XIAOYAN_LIVE_WEB=1). The owner's own windows and tabs are never
used: the window is opened for the test, and only its tabs are closed afterwards."""

from __future__ import annotations

import contextlib
import http.server
import subprocess
import threading
import time

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def _chrome_windows() -> set[str]:
    from app.desktop.drivers import windows_uia as wd

    return {str(w["window_handle"]) for w in wd.list_windows(max_windows=400)
            if "chrome" in str(w.get("process_name", "")).lower()
            and str(w.get("title", "")).endswith("Google Chrome")}


@contextlib.contextmanager
def own_window():
    """Open a new Chrome window, make it the one 小言 works in, close its tabs after."""
    from app.browser import runtime_router, tab_strip_reader

    before = _chrome_windows()
    subprocess.Popen([CHROME, "--new-window", "about:blank"])
    mine: set[str] = set()
    for _ in range(20):
        time.sleep(0.5)
        mine = _chrome_windows() - before
        if mine:
            break
    assert mine, "no test window"
    window = next(iter(mine))
    runtime_router._NORMAL_HANDLE["handle"] = window
    try:
        yield window
    finally:
        # Every tab of this window, two with one title included: a single-tab close refuses
        # an ambiguous title, and two 「Instagram」 tabs were left open (2026-11-05).
        for tab in dict.fromkeys(t.get("title", "") for t in tab_strip_reader.read_tabs(window).get("tabs") or []):
            runtime_router._close_named_tab(window, {"title": tab, "all": True})


@contextlib.contextmanager
def serve(pages: dict[str, str]):
    """Serve {path: html} from 127.0.0.1; yields the base URL."""

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = pages.get(self.path.split("?")[0], "<!doctype html><title>404</title>").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()


@contextlib.contextmanager
def real_keys():
    """The machine's real key store for a live test that asks a model (conftest forces a
    file key store in the temporary test folder, which holds no key). Put back after."""
    import os

    from app.security import keystore

    previous = os.environ.pop("XIAOYAN_FORCE_FERNET", None)
    keystore.reset_backend()
    try:
        yield
    finally:
        if previous is not None:
            os.environ["XIAOYAN_FORCE_FERNET"] = previous
        keystore.reset_backend()
