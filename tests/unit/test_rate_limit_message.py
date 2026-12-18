"""免費額度(429/RESOURCE_EXHAUSTED)撞限時,要給明確『稍等再試』訊息,
而不是含糊的『AI 連線暫時不可用』。"""

from app.agent.router import _brain_problem_phrase, _is_rate_limit


def test_is_rate_limit_detects_common_signals():
    assert _is_rate_limit("HTTP Error 429: RESOURCE_EXHAUSTED")
    assert _is_rate_limit("Quota exceeded for quota metric")
    assert _is_rate_limit("rate limit reached")
    assert _is_rate_limit("Too Many Requests")


def test_is_rate_limit_ignores_other_errors():
    assert not _is_rate_limit("TLS handshake failed")
    assert not _is_rate_limit("HTTP Error 401: invalid api key")
    assert not _is_rate_limit(None)
    assert not _is_rate_limit("")


def test_rate_limited_message_is_specific_and_actionable():
    msg = _brain_problem_phrase("rate_limited")
    assert "免費額度" in msg and "稍等" in msg
    assert msg != "AI 連線暫時不可用。"  # not the generic fallback
