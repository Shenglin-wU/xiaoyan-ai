"""Open-in-a-clean-new-tab navigation, and the /me self-nav fallback using it so a
stuck/expired/off-target current tab can't block entering the user's own profile.
Generic (any URL; no FB-specific markers)."""

from __future__ import annotations

import pytest

from app.browser import existing_browser_executor as uia
from app.browser import runtime_router as rr


@pytest.fixture(autouse=True)
def _normal_window(monkeypatch):
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "h"})
    rr._NORMAL_HANDLE["handle"] = "h"
    yield


# ── the new-tab action is generic (reusable for ANY url) ─────────────────────
def test_open_url_new_tab_action_is_generic(monkeypatch):
    calls = []
    monkeypatch.setattr(uia, "new_tab",
                        lambda handle, url="": calls.append((handle, url)) or {"success": True})
    r = rr._uia_direct("open_url_new_tab", {"url": "https://example.com/anything"})
    assert r["success"] is True
    assert calls == [("h", "https://example.com/anything")]  # any URL, not FB-specific


# ── current tab bad + visual fail -> new-tab /me, VERIFIED as a profile page ──
def test_self_nav_uses_new_tab_when_visual_fails(monkeypatch):
    # visual entry fails (current tab is off-target / vision can't locate the avatar);
    # after the new-tab /me nav the page actually BECOMES a profile -> verified success.
    newtabs, state = [], {"navigated": False}

    def observe(goal=""):
        if state["navigated"]:
            return {"success": True, "page_type": "profile",
                    "clickable_targets": [{"label": "編輯個人檔案"}]}
        return {"success": False, "error_type": "vision_unavailable", "clickable_targets": []}

    monkeypatch.setattr(rr, "_vision_observe", observe)
    monkeypatch.setattr(uia, "new_tab", lambda handle, url="":
                        (newtabs.append(url), state.update(navigated=True), {"success": True})[-1])

    res = rr._visual_open_my_profile("facebook")
    assert res["success"] is True and res["via"] == "session_self_nav"
    assert newtabs and newtabs[0].endswith("/me")   # navigated the self-alias in a CLEAN new tab


def test_preferred_self_nav_does_not_click_a_friend_profile(monkeypatch):
    state = {"navigated": False}
    clicked = []

    def observe(goal=""):
        if state["navigated"]:
            return {"success": True, "page_type": "profile",
                    "clickable_targets": [{"label": "編輯個人檔案"}]}
        return {"success": True, "page_type": "profile",
                "clickable_targets": [
                    {"label": "朋友 陳先生", "bounds": [1, 2, 3, 4], "confidence": 0.99},
                    {"label": "查看個人檔案", "bounds": [5, 6, 7, 8], "confidence": 0.8},
                ]}

    monkeypatch.setattr(rr, "_vision_observe", observe)
    monkeypatch.setattr(uia, "click_at", lambda x, y: clicked.append((x, y)))
    monkeypatch.setattr(
        uia,
        "new_tab",
        lambda handle, url="": (state.update(navigated=True) or {"success": True}),
    )

    res = rr._visual_open_my_profile("facebook")

    assert res["success"] is True and res["via"] == "session_self_nav"
    assert clicked == []


def test_self_nav_new_tab_even_when_avatar_clicks_fail(monkeypatch):
    # avatar candidates exist + we click them but the page never becomes a profile;
    # auto-continue to the new-tab /me fallback, which then verifies as a profile.
    state = {"navigated": False}

    def observe(goal=""):
        if state["navigated"]:
            return {"success": True, "page_type": "profile",
                    "clickable_targets": [{"label": "管理貼文"}]}
        return {"success": True, "page_type": "feed",
                "clickable_targets": [{"label": "你的個人檔案", "bounds": [1, 2, 3, 4], "confidence": 0.9}]}

    monkeypatch.setattr(rr, "_vision_observe", observe)
    monkeypatch.setattr(uia, "click_at", lambda x, y: {"success": True})
    newtabs = []
    monkeypatch.setattr(uia, "new_tab", lambda handle, url="":
                        (newtabs.append(url), state.update(navigated=True), {"success": True})[-1])

    res = rr._visual_open_my_profile("facebook")
    assert res["success"] is True and res["via"] == "session_self_nav"
    assert newtabs  # fell through visual clicks to the clean-new-tab fallback


def test_self_nav_not_claimed_without_profile_confirmation(monkeypatch):
    # §4: new_tab SIGNAL succeeds but the page never becomes a profile -> must NOT
    # claim "已到個人頁" (this was the false-success bug).
    monkeypatch.setattr(rr, "_vision_observe",
                        lambda goal="": {"success": True, "page_type": "feed", "clickable_targets": []})
    monkeypatch.setattr(uia, "new_tab", lambda handle, url="": {"success": True})

    res = rr._visual_open_my_profile("facebook")
    assert res["success"] is False   # navigated-but-unverified is NOT a success


def test_self_nav_refreshes_window_and_waits_when_title_verification_is_late(monkeypatch):
    observations = iter([
        {"success": True, "page_type": "feed", "clickable_targets": []},
        {"success": True, "page_type": "loading", "clickable_targets": []},
        {"success": True, "page_type": "profile", "own_profile": True,
         "clickable_targets": [{"label": "編輯個人檔案"}]},
    ])
    ensured, opened = [], []
    monkeypatch.setattr(rr, "_ensure_normal_window",
                        lambda: (ensured.append(1) or {"ok": True, "handle": "fresh"}))
    rr._NORMAL_HANDLE["handle"] = "stale"
    monkeypatch.setattr(rr, "_vision_observe", lambda goal="": next(observations))
    monkeypatch.setattr(
        uia,
        "new_tab",
        lambda handle, url="": (
            opened.append((handle, url))
            or {"success": False, "error": "navigation_not_verified"}
        ),
    )
    monkeypatch.setattr("time.sleep", lambda _seconds: None)

    res = rr._visual_open_my_profile("facebook")

    assert res["success"] is True and res["verified"] is True
    assert ensured and opened == [("fresh", "https://www.facebook.com/me")]


# ── both fail -> honest not_located ──────────────────────────────────────────
def test_both_fail_honest_not_located(monkeypatch):
    monkeypatch.setattr(rr, "_vision_observe",
                        lambda goal="": {"success": True, "page_type": "feed", "clickable_targets": []})
    monkeypatch.setattr(uia, "new_tab", lambda handle, url="": {"success": False})  # new-tab nav fails too

    res = rr._visual_open_my_profile("facebook")
    assert res["success"] is False and res["error_type"] == "profile_entry_not_located"
