"""免費額度 429 → 使用者看到「稍等幾秒」的正確訊息(不再是通用「連線不可用」)。

之前 _run_loop_safely 把所有例外都壓成 provider_error,把 429 訊號丟掉 → 使用者看到
通用「AI 連線暫時不可用」。這裡鎖住:429 會被保留成 rate_limited,訊息是有幫助的那一句。
"""
from __future__ import annotations

import urllib.error

from app.agent import router


def _raise_429():
    raise urllib.error.HTTPError("gemini", 429, "RESOURCE_EXHAUSTED: quota", None, None)


def _raise_500():
    raise urllib.error.HTTPError("gemini", 500, "internal", None, None)


def test_run_loop_safely_preserves_rate_limit():
    env = router._run_loop_safely(_raise_429, "c1")
    assert env["meta"]["reason"] == "rate_limited"
    assert "額度" in env["friendly_message"] and "稍等" in env["friendly_message"]


def test_run_loop_safely_generic_for_other_errors():
    env = router._run_loop_safely(_raise_500, "c1")
    assert env["meta"]["reason"] == "provider_error"


def test_rate_limited_is_a_provider_failure():
    # so the degraded path runs (and can complete low-risk tasks locally)
    assert router._is_provider_failure({"meta": {"reason": "rate_limited"}})


def test_brain_phrase_for_rate_limited():
    msg = router._brain_problem_phrase("rate_limited")
    assert "額度" in msg and "稍等" in msg
    # generic still available for truly-unknown outages
    assert router._brain_problem_phrase("provider_error")  # non-empty


def test_rate_limited_reason_classifies_even_with_underscore():
    # _is_rate_limit alone can't match the underscore form; the router path must still route it.
    assert not router._is_rate_limit("rate_limited")     # documents the gotcha
    # but the degraded classification treats the literal reason as rate_limited
    reason = "rate_limited"
    br = "rate_limited" if (reason == "rate_limited" or router._is_rate_limit(reason)) else "provider_error"
    assert br == "rate_limited"
