"""The seam between intent and the tool chain: a read-only 'learn my posting style'
task is routed to browser_open_my_profile -> read posts -> learn the style, and on
ANY read failure it reports honestly — never fabricates a draft, never asks the
user to paste their posts."""

from __future__ import annotations

import threading

import pytest

from app.agent import cancellation, progress, router
from app.tools.results import ToolResult

# Different wordings of "learn the style of my own posts" — all must route to the chain.
STYLE_INPUTS = [
    "打開我的FB，學習我的文章",
    "去FB讀我的發文，記錄我的發文風格",
    "分析一下我過去的貼文，抓出我的寫作習慣",
]

_PROFILE = {"sample_count": 5, "avg_sentence_length": 14.0, "emoji_level": "high",
            "top_emoji": ["😆", "🎉"], "uses_hashtags": True, "top_hashtags": ["#房市", "#成交"],
            "uses_bullets": False, "avg_paragraphs": 1.0, "tone_tags": ["熱情", "親切"],
            "frequent_words": ["成交", "屋主"], "description": "語氣熱情、常用 emoji 與 hashtag。"}


def test_detector_routes_style_learning_not_publish():
    for msg in STYLE_INPUTS:
        assert router._looks_like_style_learning_request(msg) is True, msg
    # a genuine publish request must NOT be caught by the style-learning route
    assert router._looks_like_style_learning_request("幫我發一篇貼文到FB：今天天氣好") is False
    assert router._looks_like_style_learning_request("幫我查天氣") is False


def test_success_reads_posts_and_outputs_style_analysis(monkeypatch):
    calls = []

    def fake_run_tool(name, args, **kw):
        calls.append(name)
        if name == "browser_open_my_profile":
            return ToolResult(success=True, summary="已開啟個人頁", executed=True, verified=True)
        return ToolResult(success=False, error_type="unexpected")

    # the posts are read from the DOM via runtime_router.execute("read_profile_posts")
    def fake_rr_execute(action, payload=None, timeout=30):
        assert action == "read_profile_posts"
        return {"success": True, "own_posts": [
            {"text": "今天成交了一間漂亮的房子，屋主超開心！🎉 #房市 #成交"},
            {"text": "週末帶看了三組客戶，大家都很滿意這個物件 😆"},
            {"text": "市場回溫，最近詢問度明顯提高，把握機會 #房市"}], "scrolls": 2}

    monkeypatch.setattr("app.agent.executor.run_tool", fake_run_tool)
    monkeypatch.setattr("app.browser.runtime_router.execute", fake_rr_execute)
    env = router._resolve_style_learning(STYLE_INPUTS[0], "conv-s1", {})

    assert env is not None
    assert "browser_open_my_profile" in calls                 # opened the profile
    assert "learn_style_from_screen" not in calls             # DOM read succeeded → no vision
    assert env["meta"]["reason"] == "style_learning"
    assert env.get("content_block", {}).get("type") == "style_analysis"
    assert env["meta"].get("tool_loop") is False
    assert "草稿" not in env["friendly_message"]


def test_read_failure_is_honest_no_draft_no_paste_request(monkeypatch):
    def fake_run_tool(name, args, **kw):
        if name == "browser_open_my_profile":
            return ToolResult(success=True, summary="已開啟個人頁", executed=True, verified=True)
        if name == "learn_style_from_screen":   # vision fallback also fails → honest
            return ToolResult(success=False, summary="沒有可用的視覺模型可以讀畫面上的貼文",
                              executed=True, verified=False, error_type="needs_vision_model")
        return ToolResult(success=False)

    def fake_rr_execute(action, payload=None, timeout=30):
        return {"success": False, "error_type": "read_failed", "error_message": "頁面結構讀不到貼文"}

    monkeypatch.setattr("app.agent.executor.run_tool", fake_run_tool)
    monkeypatch.setattr("app.browser.runtime_router.execute", fake_rr_execute)
    env = router._resolve_style_learning(STYLE_INPUTS[1], "conv-s2", {})

    assert env is not None
    assert env["meta"]["reason"] == "style_learning_read_failed"
    msg = env["friendly_message"]
    # honest about where it got stuck
    assert "卡在" in msg
    # NO fabricated draft, and NO content card
    assert "content_block" not in env or not env.get("content_block")
    assert "草稿" not in msg or "沒有" in msg  # only says it did NOT make a draft
    # does NOT ask the user to paste their own posts
    for phrase in ("貼上", "提供你", "提供 3", "提供3", "給我你的", "你自己貼"):
        assert phrase not in msg, phrase


def test_open_failure_is_honest_no_read_no_draft(monkeypatch):
    def fake_run_tool(name, args, **kw):
        # Open failed → honest 'open' stop, never reads posts (DOM or vision).
        if name == "browser_open_my_profile":
            return ToolResult(success=False, summary="找不到個人檔案入口", executed=True,
                              verified=False, error_type="profile_entry_not_found")
        if name == "learn_style_from_screen":
            raise AssertionError("must not vision-read when the profile didn't open")
        return ToolResult(success=False)

    def _no_read(action, payload=None, timeout=30):
        raise AssertionError("must not read posts when the profile didn't open")
    monkeypatch.setattr("app.browser.runtime_router.execute", _no_read)

    monkeypatch.setattr("app.agent.executor.run_tool", fake_run_tool)
    env = router._resolve_style_learning(STYLE_INPUTS[0], "conv-s3", {})
    assert env["meta"]["reason"] == "style_learning_read_failed"
    assert env["meta"]["stage"] == "open"
    assert "草稿" not in env["friendly_message"] or "沒有" in env["friendly_message"]


def test_dom_unsupported_in_uia_falls_back_to_vision(monkeypatch):
    """existing_uia without CDP can't DOM-read (needs_richer_page_access / unsupported_in_uia_mode)
    → fall back to the screen-vision read, which then succeeds."""
    for read_err in ("needs_richer_page_access", "unsupported_in_uia_mode"):
        calls = []

        def fake_run_tool(name, args, **kw):
            calls.append(name)
            if name == "browser_open_my_profile":
                return ToolResult(success=True, summary="已開啟個人頁", executed=True, verified=True)
            if name == "learn_style_from_screen":
                return ToolResult(success=True, summary="學到風格", executed=True, verified=True,
                                  data={"profile": _PROFILE, "read_post_count": 5, "source": "vision"})
            return ToolResult(success=False)

        monkeypatch.setattr("app.agent.executor.run_tool", fake_run_tool)
        monkeypatch.setattr("app.browser.runtime_router.execute",
                            lambda a, p=None, timeout=30, _e=read_err: {"success": False, "error_type": _e})
        env = router._resolve_style_learning(STYLE_INPUTS[0], f"conv-fb-{read_err}", {})
        assert env is not None and env["meta"]["reason"] == "style_learning", read_err
        assert "learn_style_from_screen" in calls, read_err     # vision fallback ran


def test_non_style_request_falls_through():
    # not a style-learning request -> handler returns None (normal flow continues)
    assert router._resolve_style_learning("幫我查天氣", "conv-s4", {}) is None


def test_direct_style_route_registers_and_observes_interrupt(monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    observed = {}

    def fake_resolve(_message, conversation_id, _ts):
        observed["running"] = cancellation.status(conversation_id)["state"]
        observed["active"] = cancellation.active()
        entered.set()
        assert release.wait(2)
        observed["cancelled"] = cancellation.active_cancelled()
        return {"status": "cancelled", "friendly_message": "已停止"}

    monkeypatch.setattr(router, "_resolve_style_learning", fake_resolve)
    out = {}
    thread = threading.Thread(
        target=lambda: out.setdefault(
            "env",
            router._run_style_learning_cancellable("學習我的貼文", "style-cancel", {}),
        )
    )
    thread.start()
    assert entered.wait(2)
    cancellation.request_cancel("style-cancel")
    release.set()
    thread.join(2)

    assert not thread.is_alive()
    assert observed == {
        "running": cancellation.RUNNING,
        "active": "style-cancel",
        "cancelled": True,
    }
    assert cancellation.status("style-cancel")["state"] == cancellation.CANCELLED
    assert cancellation.active() is None


def test_cancel_after_read_prevents_style_save(monkeypatch):
    from app.tools import results

    cid = "style-cancel-before-save"

    def fake_tool(name, _args, **_kwargs):
        assert name == "browser_open_my_profile"
        return results.ok(
            "已進入本人頁",
            executed=True,
            verified=True,
            verification_evidence=["own_profile_verified"],
        )

    def fake_read(_action, _payload=None, timeout=30):
        cancellation.request_cancel(cid)
        return {
            "success": True,
            "own_posts": [{"text": "我的文章一"}, {"text": "我的文章二"}],
        }

    monkeypatch.setattr("app.agent.executor.run_tool", fake_tool)
    monkeypatch.setattr("app.browser.runtime_router.execute", fake_read)
    monkeypatch.setattr(
        "app.tools.style._assemble_from_read",
        lambda _read: pytest.fail("cancelled result must never be saved"),
    )
    cancellation.start(cid)
    cancellation.set_active(cid)
    try:
        env = router._resolve_style_learning("去 FB 學習我的貼文風格", cid, {})
    finally:
        cancellation.finish(cid)
        cancellation.set_active(None)

    assert env["status"] == progress.CANCELLED
    assert env["meta"]["error_type"] == "cancelled"
