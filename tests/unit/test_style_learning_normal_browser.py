"""Profile style learning stays on the canonical normal-browser runtime."""

from __future__ import annotations

import inspect

from app.agent import progress, router


def test_profile_style_learning_does_not_force_isolated_runtime():
    source = inspect.getsource(router._resolve_style_learning)
    assert "set_mode_override" not in source
    assert "ISOLATED" not in source


def test_profile_style_learning_uses_structured_read_then_scoped_vision(monkeypatch):
    from app.agent import executor
    from app.tools import results

    calls = []

    def fake_tool(name, args, confirmed=False):
        calls.append((name, args))
        if name == "browser_open_my_profile":
            return results.ok(
                "已進到本人頁",
                {"platform": "facebook"},
                executed=True,
                verified=True,
                verification_evidence=["reached_own_profile"],
            )
        if name == "learn_style_from_screen":
            return results.ok(
                "已學習",
                {"profile": {"sample_count": 3}, "read_post_count": 3},
                executed=True,
                verified=True,
                verification_evidence=["vision_read_posts", "style_profile_saved"],
            )
        raise AssertionError(name)

    def fake_runtime(action, payload=None, timeout=30):
        calls.append((action, payload))
        return {
            "success": False,
            "error_type": "needs_richer_page_access",
            "error_message": "structure unavailable",
        }

    monkeypatch.setattr(executor, "run_tool", fake_tool)
    monkeypatch.setattr("app.browser.runtime_router.execute", fake_runtime)
    monkeypatch.setattr("app.agent.experience_memory.start_task", lambda: "exp")
    monkeypatch.setattr("app.agent.experience_memory.end_task", lambda token: None)
    monkeypatch.setattr("app.agent.experience_memory.set_pending", lambda *args: None)

    result = router._resolve_style_learning(
        "打開我的 Facebook，讀我本人最近 3 篇原創貼文，學習我的發文風格",
        "normal-style",
        {},
    )

    assert result["status"] == progress.DONE
    assert calls[0][0] == "browser_open_my_profile"
    assert calls[1][0] == "read_profile_posts"
    assert calls[2][0] == "learn_style_from_screen"
    assert calls[2][1]["max_posts"] == 3


def test_profile_style_learning_never_falls_back_after_security_checkpoint(monkeypatch):
    from app.agent import executor
    from app.tools import results

    called = []

    def fake_tool(name, args, confirmed=False):
        called.append(name)
        if name == "browser_open_my_profile":
            return results.ok(
                "已進到本人頁", {}, executed=True, verified=True,
                verification_evidence=["reached_own_profile"])
        raise AssertionError("Vision must not run after a security checkpoint")

    monkeypatch.setattr(executor, "run_tool", fake_tool)
    monkeypatch.setattr(
        "app.browser.runtime_router.execute",
        lambda *args, **kwargs: {
            "success": True,
            "checkpoint": {"checkpoint": True},
            "posts": [],
        },
    )
    monkeypatch.setattr("app.agent.experience_memory.start_task", lambda: "exp")
    monkeypatch.setattr("app.agent.experience_memory.end_task", lambda token: None)

    result = router._resolve_style_learning(
        "去 Facebook 學習我自己的發文風格",
        "checkpoint-style",
        {},
    )

    assert result["status"] == progress.FAILED
    assert called == ["browser_open_my_profile"]
    assert result["meta"]["error_type"] == "checkpoint_detected"
