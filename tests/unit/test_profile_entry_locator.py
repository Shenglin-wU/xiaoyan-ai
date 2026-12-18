"""Visual location of the CURRENT logged-in user's OWN profile entry:
  a) vision locates the avatar -> click -> verified profile page,
  b) vision can't reach it -> session self-alias fallback enters the profile,
  c) both fail -> honest not-located (caller reports FAILED, no fabrication),
  d) security: the flow has NO remembered-URL / external-URL path."""

from __future__ import annotations

import inspect

from app.browser import profile_entry_locator as pel
from app.browser import site_profiles

PROFILE_HINTS = list(site_profiles.FACEBOOK.profile_link_hints)
MENU_HINTS = list(site_profiles.FACEBOOK.account_menu_hints)


def _avatar_target():
    return {"label": "你的個人檔案", "bounds": [1850, 20, 1900, 70], "confidence": 0.9}


# ── a) vision locates + clicks + verifies ───────────────────────────────────
def test_a_vision_click_enters_profile():
    clicks = []
    seq = iter([
        {"clickable_targets": [_avatar_target()], "page_type": "feed"},   # before
        {"clickable_targets": [{"label": "編輯個人檔案"}],
         "page_type": "profile"},                                           # own profile
    ])

    res = pel.open_my_profile(
        observe=lambda: next(seq),
        click_center=lambda t: clicks.append(t),
        profile_hints=PROFILE_HINTS, menu_hints=MENU_HINTS, navigate_self=None)

    assert res["ok"] is True and res["via"] == "vision_click"
    assert clicks and clicks[0]["bounds"] == [1850, 20, 1900, 70]  # actually clicked the avatar


def test_a_menu_then_profile_item():
    observations = iter([
        {"clickable_targets": [{"label": "帳號", "bounds": [1, 2, 3, 4], "confidence": 0.8}],
         "page_type": "feed"},
        {"clickable_targets": [{"label": "查看你的個人檔案", "bounds": [5, 6, 7, 8], "confidence": 0.9}],
         "page_type": "feed"},                 # menu opened
        {"clickable_targets": [{"label": "管理貼文"}],
         "page_type": "profile"},   # after clicking the item -> own profile
    ])
    res = pel.open_my_profile(observe=lambda: next(observations),
                              click_center=lambda t: None,
                              profile_hints=PROFILE_HINTS, menu_hints=MENU_HINTS)
    assert res["ok"] and res["via"] == "vision_menu_click"


def test_a_visual_click_fails_then_auto_self_nav_same_call():
    # The avatar IS clicked, but the page never becomes a profile; the SAME call must
    # automatically continue to the /me session fallback — never stop to ask the user.
    # The self-nav then lands on a real profile page, so the success is verified.
    clicks, navs, state = [], [], {"navigated": False}

    def observe():
        if state["navigated"]:
            return {"clickable_targets": [{"label": "編輯個人檔案"}],
                    "page_type": "profile"}     # verified own page after nav
        return {"clickable_targets": [_avatar_target()], "page_type": "feed"}  # never profile yet

    res = pel.open_my_profile(
        observe=observe, click_center=lambda t: clicks.append(t),
        profile_hints=PROFILE_HINTS, menu_hints=MENU_HINTS,
        navigate_self=lambda: (navs.append(1), state.update(navigated=True), True)[-1])
    assert clicks, "should have actually tried clicking the avatar"
    assert navs, "should have auto-continued to /me self-nav in the same call"
    assert res["ok"] is True and res["via"] == "session_self_nav"


# ── b) vision can't reach it, session self-alias fallback works (then verifies) ─
def test_b_session_self_nav_fallback():
    navigated, state = {"n": 0}, {"navigated": False}

    def navigate_self():
        navigated["n"] += 1
        state["navigated"] = True
        return True  # the self-alias resolved to the current login

    def observe():
        # vision never locates the entry; AFTER the self-nav the page is a real profile
        return ({"clickable_targets": [{"label": "活動紀錄"}],
                 "page_type": "profile"} if state["navigated"]
                else {"clickable_targets": [], "page_type": "feed"})

    res = pel.open_my_profile(
        observe=observe, click_center=lambda t: None,
        profile_hints=PROFILE_HINTS, menu_hints=MENU_HINTS, navigate_self=navigate_self)

    assert res["ok"] is True and res["via"] == "session_self_nav"
    assert navigated["n"] == 1


def test_b_self_nav_signal_without_profile_is_not_success():
    # §4: navigate_self returns True but the page never becomes a profile -> NOT a
    # success (no false "已到個人頁"); honest unverified reason.
    res = pel.open_my_profile(
        observe=lambda: {"clickable_targets": [], "page_type": "feed"},  # never a profile
        click_center=lambda t: None,
        profile_hints=PROFILE_HINTS, menu_hints=MENU_HINTS,
        navigate_self=lambda: True)
    assert res["ok"] is False and res["reason"] == "profile_nav_unverified"


def test_delayed_self_nav_waits_for_own_profile_render():
    observations = iter([
        {"clickable_targets": [], "page_type": "feed"},
        {"clickable_targets": [], "page_type": "loading"},
        {"clickable_targets": [{"label": "編輯個人檔案"}],
         "page_type": "profile", "own_profile": True},
    ])
    waits = []

    res = pel.open_my_profile(
        observe=lambda: next(observations),
        click_center=lambda _t: None,
        profile_hints=PROFILE_HINTS,
        menu_hints=MENU_HINTS,
        navigate_self=lambda: True,
        wait_before_observe=lambda: waits.append(1),
        verification_attempts=3,
    )

    assert res["ok"] is True and res["via"] == "session_self_nav"
    assert len(waits) == 2


def test_delayed_self_nav_never_accepts_friend_profile():
    res = pel.open_my_profile(
        observe=lambda: {
            "clickable_targets": [{"label": "朋友"}, {"label": "發送訊息"}],
            "page_type": "profile",
            "own_profile": False,
        },
        click_center=lambda _t: None,
        profile_hints=PROFILE_HINTS,
        menu_hints=MENU_HINTS,
        navigate_self=lambda: True,
        verification_attempts=3,
    )

    assert res["ok"] is False and res["reason"] == "profile_nav_unverified"


def test_cancel_during_profile_render_wait_stops_immediately():
    cancelled = {"value": False}
    observations = iter([
        {"clickable_targets": [], "page_type": "feed"},
        {"clickable_targets": [], "page_type": "loading"},
    ])

    def wait():
        cancelled["value"] = True

    res = pel.open_my_profile(
        observe=lambda: next(observations),
        click_center=lambda _t: None,
        profile_hints=PROFILE_HINTS,
        menu_hints=MENU_HINTS,
        navigate_self=lambda: True,
        wait_before_observe=wait,
        is_cancelled=lambda: cancelled["value"],
        verification_attempts=3,
    )

    assert res["ok"] is False and res["reason"] == "cancelled"


def test_friend_profile_after_click_is_not_verified_as_my_profile():
    observations = {"count": 0}

    def observe():
        observations["count"] += 1
        if observations["count"] == 1:
            return {"clickable_targets": [_avatar_target()], "page_type": "feed"}
        return {"clickable_targets": [{"label": "朋友"}, {"label": "發送訊息"}],
                "page_type": "profile"}

    res = pel.open_my_profile(
        observe=observe,
        click_center=lambda _t: None,
        profile_hints=PROFILE_HINTS,
        menu_hints=MENU_HINTS,
    )
    assert res["ok"] is False


# ── c) both fail -> honest not located ──────────────────────────────────────
def test_c_all_fail_honest():
    res = pel.open_my_profile(
        observe=lambda: {"clickable_targets": [{"label": "首頁", "bounds": [0, 0, 1, 1]}],
                         "page_type": "feed"},
        click_center=lambda t: None,
        profile_hints=PROFILE_HINTS, menu_hints=MENU_HINTS,
        navigate_self=lambda: False)  # self-nav also fails
    assert res["ok"] is False and res["reason"] == "profile_entry_not_located"


# ── d) security: no remembered / external URL anywhere in the flow ───────────
def test_d_no_external_url_path():
    # the locator takes no url/profile_url parameter (no external URL can enter)
    sig = inspect.signature(pel.open_my_profile)
    assert "profile_url" not in sig.parameters and "url" not in sig.parameters
    assert "profile_url" not in inspect.getsource(pel)
    # the runtime path + the worker path also accept no external URL
    from app.browser import runtime_router, worker
    assert "profile_url" not in inspect.getsource(runtime_router._open_my_profile_uia)
    assert "profile_url" not in inspect.getsource(runtime_router._visual_open_my_profile)
    assert "profile_url" not in inspect.getsource(worker.BrowserWorker._do_open_my_profile)
    # the self-alias used for fallback is a session alias, never a stored/account URL
    assert site_profiles.FACEBOOK.self_profile_alias.endswith("/me")  # current-login alias


def test_d_tool_schema_has_no_url():
    from app.tools import registry
    registry.ensure_loaded()
    spec = registry.get("browser_open_my_profile")
    props = spec.parameters_schema.get("properties", {})
    assert "profile_url" not in props and "url" not in props
