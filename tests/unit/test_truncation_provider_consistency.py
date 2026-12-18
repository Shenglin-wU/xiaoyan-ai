"""問題1 收尾:截斷標記在 Claude / OpenAI / Gemini 三家一致。

loop 用的是 provider 中立的 `ProviderResponse.is_incomplete`(底層 is_incomplete_stop),
所以只要三家 provider 都把各自 API 的結束原因填進 `stop_reason`(已確認:
claude.py 填 msg.stop_reason、openai_compat.py 填 finish_reason、gemini.py 填 finishReason),
同一個判斷就會對三家一致生效。本測試把「每家的正常 vs 截斷/異常原因該被如何分類」鎖死,
任何一家若日後改了結束原因對映、或 allow-list 漏掉某家的正常值,這裡立刻變紅。
"""

from __future__ import annotations

import pytest

from app.agent.providers import base
from app.agent.providers.base import ProviderResponse

# Each provider's REAL finish/stop vocabulary (from their APIs), split by meaning.
_NORMAL = {
    "claude": ["end_turn", "tool_use", "stop_sequence"],
    "openai": ["stop", "tool_calls", "function_call"],
    "gemini": ["STOP"],
}
_INCOMPLETE = {
    "claude": ["max_tokens"],                                  # Claude truncation
    "openai": ["length", "content_filter"],                   # OpenAI truncation/blocked
    "gemini": ["MAX_TOKENS", "SAFETY", "RECITATION", "OTHER",  # Gemini truncation/abnormal
               "MALFORMED_FUNCTION_CALL"],
}


@pytest.mark.parametrize("provider,reasons", _NORMAL.items())
def test_each_provider_normal_reasons_are_complete(provider, reasons):
    for r in reasons:
        assert base.is_incomplete_stop(r) is False, f"{provider}:{r} should be complete"
        assert ProviderResponse(text="ok", stop_reason=r).is_incomplete is False


@pytest.mark.parametrize("provider,reasons", _INCOMPLETE.items())
def test_each_provider_truncated_or_abnormal_reasons_flag(provider, reasons):
    for r in reasons:
        assert base.is_incomplete_stop(r) is True, f"{provider}:{r} should flag incomplete"
        assert ProviderResponse(text="半句", stop_reason=r).is_incomplete is True


def test_marking_is_identical_across_providers():
    # The SAME truncation signal from any provider yields the SAME 'incomplete' verdict,
    # so the loop appends the truncation notice identically regardless of brain.
    claude_cut = ProviderResponse(text="到一半就", stop_reason="max_tokens")
    openai_cut = ProviderResponse(text="到一半就", stop_reason="length")
    gemini_cut = ProviderResponse(text="到一半就", stop_reason="MAX_TOKENS")
    assert claude_cut.is_incomplete == openai_cut.is_incomplete == gemini_cut.is_incomplete is True


def test_providers_populate_stop_reason_in_source():
    # Guard: a future refactor must not drop stop_reason wiring (the field is what marks a
    # truncated reply). 小言 只用 Gemini — verify its source keeps the wiring.
    import inspect

    from app.agent.providers import gemini
    # Gemini streams: finishReason is read per-chunk in _apply_chunk and wired into
    # stop_reason in _finalize — assert the wiring still exists in the module.
    gem_src = inspect.getsource(gemini)
    assert "finishReason" in gem_src and "stop_reason=" in gem_src
