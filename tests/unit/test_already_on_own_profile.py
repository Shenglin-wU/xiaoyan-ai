"""Already-at-destination: if 小言 is ALREADY on the user's OWN profile, it must skip
the whole entry flow (no avatar click, no /me navigation) and go straight to reading —
and must NOT mistake a stranger's profile for 'arrived'."""

from __future__ import annotations

from app.browser import profile_entry_locator as pel
from app.browser import site_profiles

PROFILE_HINTS = list(site_profiles.FACEBOOK.profile_link_hints)
MENU_HINTS = list(site_profiles.FACEBOOK.account_menu_hints)


def _own(extra=None):
    r = {"page_type": "profile", "clickable_targets": [{"label": "編輯個人檔案"}]}
    if extra:
        r.update(extra)
    return r


def _stranger():
    # a profile page, but someone ELSE's — only stranger affordances, no own signal
    return {"page_type": "profile",
            "clickable_targets": [{"label": "加朋友"}, {"label": "追蹤"}, {"label": "發送訊息"}]}


# ── is_own_profile_page: strict own detection ───────────────────────────────
def test_own_detection_signals():
    assert pel.is_own_profile_page(_own()) is True                       # edit-profile affordance
    assert pel.is_own_profile_page({"page_type": "own_profile"}) is True  # explicit own page_type
    assert pel.is_own_profile_page({"page_type": "profile", "own_profile": True}) is True
    assert pel.is_own_profile_page(
        {"page_type": "profile", "posts": [{"authored_by_user": True, "text": "我的貼文"}]}) is True
    assert pel.is_own_profile_page(_stranger()) is False                 # someone else's profile
    assert pel.is_own_profile_page({"page_type": "feed"}) is False       # not a profile at all


# ── (a) already on OWN profile -> skip flow entirely, no click/nav ──────────
def test_a_already_on_own_profile_skips_entry_flow():
    clicks, navs = [], []
    res = pel.open_my_profile(
        observe=lambda: _own(),
        click_center=lambda t: clicks.append(t),
        profile_hints=PROFILE_HINTS, menu_hints=MENU_HINTS,
        navigate_self=lambda: (navs.append(1) or True))
    assert res["ok"] is True and res["via"] == "already_on_own_profile"
    assert clicks == [] and navs == []      # NO avatar click, NO /me navigation — just read


# ── (b) a stranger's profile is NOT mistaken for 'arrived' ──────────────────
def test_b_stranger_profile_is_not_treated_as_arrived():
    state = {"navigated": False}

    def observe():
        # currently on a STRANGER's profile; after /me we land on our OWN
        if state["navigated"]:
            return _own()
        return _stranger()

    clicks = []
    res = pel.open_my_profile(
        observe=observe, click_center=lambda t: clicks.append(t),
        profile_hints=PROFILE_HINTS, menu_hints=MENU_HINTS,
        navigate_self=lambda: (state.update(navigated=True), True)[-1])
    # must NOT short-circuit on the stranger page (would read their posts); instead it
    # navigates to our own via /me and only then succeeds.
    assert res["via"] != "already_on_own_profile"
    assert res["ok"] is True and res["via"] == "session_self_nav"


# ── (c) not a profile -> normal entry flow runs ─────────────────────────────
def test_c_non_profile_runs_entry_flow():
    state = {"clicked": False}

    def observe():
        if state["clicked"]:
            return _own()                    # after clicking the avatar we reach our page
        return {"page_type": "feed", "clickable_targets": [
            {"label": "你的個人檔案", "bounds": [1, 2, 3, 4], "confidence": 0.9}]}

    def click(t):
        state["clicked"] = True

    res = pel.open_my_profile(
        observe=observe, click_center=click,
        profile_hints=PROFILE_HINTS, menu_hints=MENU_HINTS, navigate_self=None)
    assert res["ok"] is True and res["via"] == "vision_click"   # ran the flow, didn't skip
