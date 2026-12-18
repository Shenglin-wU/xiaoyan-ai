"""Self-interface isolation: every vision operation is scoped to the TARGET browser
window only — 小言 never screenshots/clicks/types on its own control surface; the
vision-chosen point is mapped from window-image space to absolute screen coords; and
"已到某頁" is only claimed after the page is actually verified.

(a) control surface in front -> refuse, don't capture/click it.
(b) target browser window -> capture is that window; vision point maps inside it.
(c) vision keeps deciding WHERE (different screen -> different point), not fixed coords.
(d) not actually on the profile -> never claim success.
"""

from __future__ import annotations

from app.browser import scoped_capture
from app.desktop import screen_coordinate_mapper as mapper


# ── (a) control surface is refused ───────────────────────────────────────────
def test_a_control_surface_window_is_refused(monkeypatch):
    # (The target is the calling task's own window - P0d W6 - never 「the first browser window」.)
    monkeypatch.setattr("app.browser.runtime_router._window_we_work_in",
                        lambda: {"window_handle": "h", "window_title": "小言 AI · 你的電腦工作助理",
                                 "browser": "chrome"})
    captured = []
    monkeypatch.setattr("app.desktop.window_capture.capture_window",
                        lambda h: captured.append(h) or {"ok": True, "path": "x.png",
                                                         "origin": (0, 0), "size": (1, 1),
                                                         "image_size": (1, 1)})
    r = scoped_capture.capture_target_window()
    assert r["ok"] is False and r["reason"] == "target_is_control_surface"
    assert captured == []          # never even screenshotted 小言's own surface


def test_a_localhost_title_is_control_surface():
    assert scoped_capture.is_control_surface("127.0.0.1:8800/ 小言") is True
    assert scoped_capture.is_control_surface("Facebook – Google Chrome") is False


def test_a_no_browser_is_refused(monkeypatch):
    monkeypatch.setattr("app.browser.existing_browser_executor.find_normal_browser_window",
                        lambda: None)
    r = scoped_capture.capture_target_window()
    assert r["ok"] is False and r["reason"] == "no_target_browser"


# ── (b) a real target window is captured as ITS region, and points map inside ─
def test_a_task_with_no_window_of_its_own_captures_no_other_window(monkeypatch):
    """Stricter (P0d W6): a browser window is open, but it is not this task's - nothing is
    captured, where the first browser window used to be."""
    monkeypatch.setattr("app.browser.existing_browser_executor.find_normal_browser_window",
                        lambda: {"window_handle": "h", "window_title": "Facebook — Chrome", "browser": "chrome"})
    monkeypatch.setattr("app.browser.runtime_router._window_we_work_in", lambda: None)
    captured = []
    monkeypatch.setattr("app.desktop.window_capture.capture_window", lambda h: captured.append(h) or {"ok": True})
    r = scoped_capture.capture_target_window()
    assert r["ok"] is False and r["reason"] == "no_target_browser" and captured == []


def test_b_captures_target_window_region(monkeypatch):
    monkeypatch.setattr("app.browser.runtime_router._window_we_work_in",
                        lambda: {"window_handle": "h", "window_title": "Facebook — Chrome",
                                 "browser": "chrome"})
    monkeypatch.setattr("app.browser.existing_browser_executor.focus", lambda h: {"foreground": True})
    monkeypatch.setattr("app.desktop.window_capture.capture_window",
                        lambda h: {"ok": True, "path": "win.png", "origin": (300, 200),
                                   "size": (1000, 800), "image_size": (1000, 800)})
    r = scoped_capture.capture_target_window()
    assert r["ok"] and r["origin"] == (300, 200) and r["handle"] == "h"
    # a vision point at window-image (50,60) maps to absolute screen (350,260)
    assert mapper.map_point(50, 60, capture_origin=r["origin"],
                            capture_size=r["size"], image_size=r["image_size"]) == (350, 260)


# ── (c) vision still decides WHERE — different target -> different screen point ─
def test_c_point_is_vision_driven_not_fixed():
    cap = {"origin": (100, 100), "size": (800, 600), "image_size": (800, 600)}
    p1 = mapper.target_to_screen({"bounds": [10, 10, 30, 30]}, capture_origin=cap["origin"],
                                 capture_size=cap["size"], image_size=cap["image_size"])
    p2 = mapper.target_to_screen({"bounds": [400, 300, 420, 320]}, capture_origin=cap["origin"],
                                 capture_size=cap["size"], image_size=cap["image_size"])
    assert p1 != p2 and p1 == (120, 120) and p2 == (510, 410)  # follows the chosen bounds


# ── style path: scoped capture + window-relative click mapping ───────────────
def test_style_capture_sets_geometry_and_maps_click(monkeypatch):
    from app.tools import style

    monkeypatch.setattr("app.browser.scoped_capture.capture_target_window",
                        lambda **k: {"ok": True, "path": "w.png", "origin": (500, 400),
                                     "size": (1200, 900), "image_size": (1200, 900)})
    assert style._capture_screen() == "w.png"
    assert style._LAST_CAPTURE["origin"] == (500, 400)
    # a vision expand point inside the window maps to absolute coords for the click
    assert style._to_screen_point([20, 30]) == (520, 430)


def test_style_capture_refuses_control_surface(monkeypatch):
    from app.tools import style

    monkeypatch.setattr("app.browser.scoped_capture.capture_target_window",
                        lambda **k: {"ok": False, "reason": "target_is_control_surface"})
    assert style._capture_screen() == ""                       # no path -> won't operate
    assert style._LAST_CAPTURE_REASON["reason"] == "target_is_control_surface"
