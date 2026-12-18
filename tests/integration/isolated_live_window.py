"""A browser window of a live test's OWN, for the tests that need one on screen (2026-12-02, P0f).

Two live tests used to take whatever browser window the owner had open: one picked the first
Chrome window in the list and brought it forward with desktop_bring_to_front, the other opened
its page in the owner's default browser with desktop_open_path, found it by its title and, at
the end, closed every tab of every Chrome window whose name held a tag. After P0f the desktop
tools no longer bring a browser forward at all - and none of that should have touched the
owner's windows in the first place.

Here:

* the window is started by tests/integration/isolated_browser.open_window: a fresh profile inside
  this run's folder, the approved Chrome program, a page of a local server on 127.0.0.1, and the
  window counts as the test's only when its process is proven to be the very process that
  launch started. Never by title, never by the difference of two window lists;
* the owner's browser windows present at the start are passed as `owners`: never the test's;
* it is brought forward through the BROWSER route (runtime_router "bring_to_front" on the
  pinned job window), never through a desktop tool;
* at the end it is closed only after its ownership is proven again (same process and start
  time, still this launch's profile): a WM_CLOSE to that one window, as its own close button
  does. A window that cannot be proven is left alone and reported.

These tests run only with XIAOYAN_LIVE_WEB=1 - which a person sets on purpose, after the owner
agreed to a live run. Nothing here reads a page or touches a window before that.
"""

from __future__ import annotations

import ctypes
import os
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Iterator, Optional

ROOT = Path(__file__).resolve().parents[2]
LIVE_FLAG = "XIAOYAN_LIVE_WEB"
# A page shown to a vision model is sent to an outside AI service: a second, separate flag.
VISION_FLAG = "XIAOYAN_LIVE_VISION"
WM_CLOSE = 0x0010


def live_allowed() -> bool:
    return os.environ.get(LIVE_FLAG) == "1"


def vision_allowed() -> bool:
    return live_allowed() and os.environ.get(VISION_FLAG) == "1"


@dataclass
class LocalPage:
    """One page served from 127.0.0.1 on a port of its own, for as long as the test runs."""

    html: str
    path: str = "/page.html"
    server: Optional[ThreadingHTTPServer] = None
    hits: list = field(default_factory=list)

    @property
    def url(self) -> str:
        assert self.server is not None
        return f"http://127.0.0.1:{self.server.server_address[1]}{self.path}"

    def start(self) -> "LocalPage":
        page = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):          # noqa: N802 - the server's own name
                page.hits.append(self.path)
                if self.path != page.path:
                    self.send_response(404)
                    self.end_headers()
                    return
                body = page.html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, name="local-test-page", daemon=True).start()
        return self

    def stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


@dataclass
class OwnWindow:
    handle: str
    pid: int
    proof: dict
    profile: str


class Launcher:
    """What reaches Windows, replaceable in the offline tests."""

    def owners(self) -> set[str]:
        from tests.integration import live_session_guard as guard

        return set(guard.owners_browser_windows())

    def open_window(self, profile: str, *, url: str, run_dir: str, owners) -> dict:
        from tests.integration import isolated_browser as iso

        return iso.open_window(profile, url=url, run_dir=run_dir, owners=owners)

    def next_profile(self, root: str) -> str:
        from tests.integration import isolated_browser as iso

        return iso.next_profile(root)

    def identity(self, handle: str) -> dict:
        from tests.integration import live_session_guard as guard

        return guard.window_identity(handle)

    def still_ours(self, proof: dict, ident: dict) -> tuple[bool, str]:
        from tests.integration import isolated_browser as iso

        return iso.still_ours(proof, ident)

    def post_close(self, handle: str) -> bool:
        from ctypes import wintypes

        u = ctypes.WinDLL("user32")
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.PostMessageW.restype = wintypes.BOOL
        return bool(u.PostMessageW(int(handle), WM_CLOSE, 0, 0))

    def unpin(self, handle: str) -> None:
        from app.browser import runtime_router

        runtime_router.unpin_window(handle)
        with runtime_router._LOCK:                                                     # noqa: SLF001
            if str(runtime_router._NORMAL_HANDLE.get("handle") or "") == str(handle):   # noqa: SLF001
                runtime_router._NORMAL_HANDLE["handle"] = None                         # noqa: SLF001

    def bring_forward(self) -> dict:
        from app.browser import runtime_router

        return runtime_router.execute("bring_to_front", {}, timeout=15)


def run_folder(name: str) -> Path:
    """A fresh folder of this run, inside the project's runtime folder (never a relative path)."""
    folder = (ROOT / "runtime" / "isolated_live" / f"{name}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}")
    folder.mkdir(parents=True, exist_ok=False)
    return folder.resolve()


@contextmanager
def isolated_window(page: LocalPage, *, name: str, launcher: Optional[Launcher] = None,
                    folder: Optional[Path] = None) -> Iterator[OwnWindow]:
    """An isolated browser window showing `page`, the job window while the block runs; closed
    after it only when it is still provably the test's own."""
    launcher = launcher or Launcher()
    run_dir = Path(folder) if folder is not None else run_folder(name)
    owners = launcher.owners()
    profile = launcher.next_profile(str(run_dir / "profiles"))
    opened = launcher.open_window(profile, url=page.url, run_dir=str(run_dir), owners=owners)
    if not opened.get("ok"):
        # Nothing of the owner's was touched; the launch's own windows (if any were proven) are
        # closed by the same proof below.
        for h in opened.get("own_windows") or []:
            _close_if_ours(launcher, str(h), None)
        raise RuntimeError(f"isolated window not opened: {opened.get('reason')}")
    window = OwnWindow(handle=str(opened["handle"]), pid=int(opened.get("pid") or 0), proof=dict(opened["proof"]),
                       profile=str(opened["profile"]))
    try:
        yield window
    finally:
        try:
            launcher.unpin(window.handle)
        finally:
            closed = _close_if_ours(launcher, window.handle, window.proof)
            if closed != "closed":
                raise RuntimeError(f"the test window was not closed: {closed}")


def _close_if_ours(launcher: Launcher, handle: str, proof: Optional[dict]) -> str:
    """closed | not_ours:<why> | already_gone | close_refused - and nothing else is ever touched."""
    ident = launcher.identity(handle)
    if not ident.get("exists"):
        return "already_gone"
    if proof is None:
        return "not_ours:no_proof"
    ok, why = launcher.still_ours(proof, ident)
    if not ok:
        return f"not_ours:{why}"
    return "closed" if launcher.post_close(handle) else "close_refused"


def bring_forward(launcher: Optional[Launcher] = None) -> dict:
    """The job window to the front through the browser route - never a desktop tool."""
    return (launcher or Launcher()).bring_forward()


def wait_for(check: Callable[[], bool], seconds: float, every: float = 0.25) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(every)
    return check()
