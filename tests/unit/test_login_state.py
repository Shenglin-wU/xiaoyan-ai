"""Characterization: the four-state login-state classifier (S2-2).

`login_state.classify_login_state` separates the OPEN-profile outcome into four
honest states so 「沒到平台」never hides inside 「存疑」:

  logged_in     — reached the current login's OWN profile (real arrival).
  login_required — ON the requested platform, but the page is an auth gate
                   (no own-profile signal) → very likely not logged in.
  unknown        — ON the platform, but neither a confirmed own-profile NOR an
                   auth gate (genuinely doubtful — never faked as success).
  off_platform   — the landing url does NOT belong to the requested platform
                   (on_platform is false) → 「連平台都沒到」, the original
                   profile_not_reached semantics.

These are pure (site_profiles / session_readiness are pure lookups), so no real
browser or network is needed.
"""

from __future__ import annotations

from app.browser import login_state as ls


def test_logged_in_when_reached_own_profile():
    r = ls.classify_login_state(
        url="https://www.facebook.com/me", title="我的個人檔案",
        text="編輯個人檔案 活動紀錄 動態時報", platform="facebook")
    assert r["state"] == ls.LOGGED_IN
    assert r["on_platform"] is True
    assert r["reached_profile"] is True


def test_login_required_when_on_platform_but_auth_gate():
    # On facebook.com, but the page is a login gate and shows no own-profile signal.
    r = ls.classify_login_state(
        url="https://www.facebook.com/login", title="登入 Facebook",
        text="請先登入以繼續使用 輸入你的密碼", platform="facebook")
    assert r["state"] == ls.LOGIN_REQUIRED
    assert r["on_platform"] is True
    assert r["reached_profile"] is False
    assert r["login_gate"] is True


def test_unknown_when_on_platform_but_no_profile_and_no_gate():
    # On facebook.com, a non-profile page with no auth gate → genuinely doubtful.
    r = ls.classify_login_state(
        url="https://www.facebook.com/watch", title="Watch",
        text="影片 推薦 觀看次數", platform="facebook")
    assert r["state"] == ls.UNKNOWN
    assert r["on_platform"] is True
    assert r["reached_profile"] is False
    assert r["login_gate"] is False


def test_off_platform_when_url_not_on_requested_platform():
    # 去FB but landed on youtube.com → on_platform is false → off_platform
    # (the original profile_not_reached 「連平台都沒到」 semantics).
    r = ls.classify_login_state(
        url="https://www.youtube.com/@somechannel", title="Some channel - YouTube",
        text="訂閱 分享", platform="facebook")
    assert r["state"] == ls.OFF_PLATFORM
    assert r["on_platform"] is False
    assert r["reached_profile"] is False


def test_off_platform_takes_precedence_over_auth_words_off_platform():
    # Even if some login-looking words appear, a wrong host is off_platform, NOT
    # login_required — we never imply 「在 FB 沒登入」when we aren't on FB at all.
    r = ls.classify_login_state(
        url="https://www.youtube.com/account", title="登入",
        text="請先登入", platform="facebook")
    assert r["state"] == ls.OFF_PLATFORM
    assert r["on_platform"] is False


def test_all_four_states_are_distinct_constants():
    assert len({ls.LOGGED_IN, ls.LOGIN_REQUIRED, ls.UNKNOWN, ls.OFF_PLATFORM}) == 4
