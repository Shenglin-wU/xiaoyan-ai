"""Honesty: OPEN-profile must not claim arrival on 「網址變了」alone.

The real bug: after playing YouTube, the backend browser sat on a YouTube page; the
DOM open-profile clicked something, the url changed, and it FALSELY reported
verified=True 「我已經到你的個人頁」. These lock the honest arrival check + that the
router no longer reports an arrival that did not happen.
"""

from __future__ import annotations

from app.browser import profile_entry_locator as pel


# ── the honest arrival check (pure) ─────────────────────────────────────────
def test_youtube_landing_for_facebook_request_is_not_arrival():
    # the exact bug: 去FB but landed on youtube.com -> NOT arrived
    assert pel.reached_expected_profile(
        "https://www.youtube.com/@somechannel", title="Some channel - YouTube",
        text="訂閱 分享", platform="facebook") is False


def test_facebook_profile_is_arrival():
    assert pel.reached_expected_profile(
        "https://www.facebook.com/profile.php?id=100", title="我的個人檔案",
        text="編輯個人檔案 動態時報", platform="facebook") is True


def test_right_host_but_not_a_profile_is_not_arrival():
    # on facebook.com but a non-profile page (no profile marker / own affordance)
    assert pel.reached_expected_profile(
        "https://www.facebook.com/watch", title="Watch", text="影片",
        platform="facebook") is False


def test_own_affordance_text_counts_as_profile():
    assert pel.reached_expected_profile(
        "https://www.facebook.com/me", title="", text="活動紀錄 編輯個人檔案",
        platform="facebook") is True


def test_empty_or_unchanged_url_is_not_arrival():
    assert pel.reached_expected_profile("", platform="facebook") is False


def test_no_platform_still_requires_a_profile_signal():
    assert pel.reached_expected_profile(
        "https://site/profile", text="編輯個人檔案", platform="") is True
    assert pel.reached_expected_profile("https://site/home", text="一般內容", platform="") is False


def test_looks_like_own_profile_signals():
    assert pel.looks_like_own_profile(url="https://x/個人檔案") is False
    assert pel.looks_like_own_profile(text="Edit profile") is True
    assert pel.looks_like_own_profile(url="https://youtube.com/watch", text="留言 訂閱") is False


def test_friend_facebook_profile_url_is_not_own_profile_without_own_affordance():
    assert pel.reached_expected_profile(
        "https://www.facebook.com/wang.mei.ling.000001",
        title="王美玲",
        text="朋友 發送訊息",
        platform="facebook",
    ) is False


# ── router no longer claims an arrival that did not happen ───────────────────
def test_style_learning_open_failure_does_not_claim_arrival(monkeypatch):
    from app.agent import executor, router
    from app.db import database
    from app.tools.results import ToolResult
    database.init_db()

    def _fake(name, args, confirmed=False):
        if name == "browser_open_my_profile":
            return ToolResult(success=False, executed=True, verified=False,
                              error_type="profile_not_reached",
                              summary="頁面雖然有變動，但沒有可靠確認到你本人的個人檔案頁")
        raise AssertionError("read must NOT run when open did not verify arrival")

    monkeypatch.setattr(executor, "run_tool", _fake)
    env = router._resolve_style_learning("去FB學我自己的發文風格", "c_open", {})
    assert env is not None
    msg = env["friendly_message"]
    assert "我已經到你的個人頁" not in msg            # never claims the arrival that didn't happen
    assert env["meta"]["stage"] == "open"
    assert "沒辦法" in msg or "還沒讀到" in msg          # honest: didn't reach / read nothing


def test_read_failure_message_only_after_verified_open(monkeypatch):
    # When open GENUINELY verified arrival, a later read failure may say it reached the
    # page — now honest (read stage is only reachable post-verified-open).
    from app.agent import executor, router
    from app.db import database
    from app.tools import results
    from app.tools.results import ToolResult
    database.init_db()

    def _fake(name, args, confirmed=False):
        if name == "browser_open_my_profile":
            return results.ok("已進到你自己的個人檔案頁。", {"via": "avatar_menu"},
                              executed=True, verified=True,
                              verification_evidence=["reached_own_profile"])
        return ToolResult(success=False)

    def _rr(action, payload=None, timeout=30):
        # open verified; the DOM read then hit the control surface → 'read' stage
        return {"success": False, "error_type": "target_is_control_surface",
                "error_message": "讀不到貼文"}

    monkeypatch.setattr(executor, "run_tool", _fake)
    monkeypatch.setattr("app.browser.runtime_router.execute", _rr)
    env = router._resolve_style_learning("去FB學我自己的發文風格", "c_read", {})
    assert env["meta"]["stage"] == "read"
    assert "個人頁" in env["friendly_message"]          # honest now (open really verified)
