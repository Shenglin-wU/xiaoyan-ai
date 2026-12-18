"""問題1:回應截斷不再被靜默顯示成半句。

鎖住的不變式:
  (1) is_incomplete_stop 把 MAX_TOKENS / length / SAFETY… 判為「非正常結束」,
      把 STOP / end_turn / tool_use / 空字串 判為「正常」。
  (2) loop 終端文字:模型回半句又是非正常結束時,**保留半句 + 明確標記被截斷**,
      絕不把半句當完整答案;連半句都沒有時誠實說被截斷,不說「完成了。」。
  (3) 正常結束的回覆原封不動,不會被加標記。
  (4) Gemini provider 送出 generationConfig:明確 maxOutputTokens + 受限 thinkingBudget,
      不支援 thinking 的模型走 fallback(去掉 thinkingConfig、保留 maxOutputTokens)。
"""

from __future__ import annotations

from app.agent import loop
from app.agent.providers import base
from app.agent.providers.base import ProviderResponse
from app.agent.providers.gemini import GeminiAgentProvider
from app.agent.providers.scripted import ScriptedProvider


# ── (1) classification ──────────────────────────────────────────────────────
def test_is_incomplete_stop_classification():
    for normal in ("", "STOP", "stop", "end_turn", "tool_use", "tool_calls",
                   "stop_sequence", "function_call"):
        assert base.is_incomplete_stop(normal) is False
    for bad in ("MAX_TOKENS", "max_tokens", "length", "SAFETY", "RECITATION",
                "OTHER", "MALFORMED_FUNCTION_CALL"):
        assert base.is_incomplete_stop(bad) is True
    assert ProviderResponse(text="x", stop_reason="MAX_TOKENS").is_incomplete is True
    assert ProviderResponse(text="x", stop_reason="STOP").is_incomplete is False


# ── (2) truncated reply is kept + marked, never shown silently ──────────────
def test_truncated_reply_is_marked_not_shown_silently():
    half = "今天這幾件事聽起來都蠻重要的。需要"
    provider = ScriptedProvider([ProviderResponse(text=half, stop_reason="MAX_TOKENS")])
    res = loop.run_tool_loop(provider, "你覺得我今天該先做什麼？")
    msg = res["friendly_message"]
    assert half in msg            # the partial answer is preserved (not lost)
    assert "截斷" in msg           # but clearly flagged as truncated
    assert msg != half            # never the bare half-sentence


def test_truncated_with_no_visible_text_is_honest_not_done():
    # thinking ate the whole budget -> empty visible text + MAX_TOKENS.
    provider = ScriptedProvider([ProviderResponse(text="", stop_reason="MAX_TOKENS")])
    res = loop.run_tool_loop(provider, "說個長故事")
    msg = res["friendly_message"]
    assert "截斷" in msg and "完成了。" not in msg


# ── (3) a normal completion is untouched ────────────────────────────────────
def test_normal_stop_reply_unchanged():
    provider = ScriptedProvider([ProviderResponse(text="好，我幫你看看。", stop_reason="STOP")])
    res = loop.run_tool_loop(provider, "嗨")
    assert res["friendly_message"] == "好，我幫你看看。"   # no notice appended


def test_an_empty_reply_never_says_done():
    """「完成了。」 was the default for an empty reply: a meeting recording that was
    never found came back 「完成了。」. The words now come from what happened."""
    provider = ScriptedProvider([ProviderResponse(text="", stop_reason="STOP")])
    res = loop.run_tool_loop(provider, "嗨")
    assert "完成" not in res["friendly_message"] and "沒有做任何動作" in res["friendly_message"]
    failed = loop._reply_from_steps([{"tool": "file_search", "success": False,
                                      "error_message": "搜尋的起始資料夾不存在"}])
    assert failed.startswith("這次沒有做成") and "起始資料夾不存在" in failed
    some = loop._reply_from_steps([{"tool": "file_search", "success": True, "summary": "找到 0 個符合的項目。"}])
    assert "沒有整理出結論" in some and "完成" not in some


# ── (4) Gemini generationConfig caps output + thinking, with fallback ───────
def test_gemini_generation_config_caps_output_and_thinking():
    prov = GeminiAgentProvider("fake-key", "gemini-3.1-pro-preview")   # a thinking model
    cfg = prov._generation_config(with_thinking=True)
    assert cfg["maxOutputTokens"] == GeminiAgentProvider.MAX_OUTPUT_TOKENS
    assert cfg["thinkingConfig"]["thinkingBudget"] == GeminiAgentProvider.THINKING_BUDGET
    # fallback (model without thinking support): drop thinkingConfig, keep the cap
    cfg2 = prov._generation_config(with_thinking=False)
    assert "thinkingConfig" not in cfg2
    assert cfg2["maxOutputTokens"] == GeminiAgentProvider.MAX_OUTPUT_TOKENS


def test_gemini_body_carries_generation_config():
    prov = GeminiAgentProvider("fake-key")
    body = prov._build_body([{"role": "user", "parts": [{"text": "hi"}]}], [],
                            with_thinking=True)
    assert body["generationConfig"]["maxOutputTokens"] == GeminiAgentProvider.MAX_OUTPUT_TOKENS
    assert "thinkingConfig" in body["generationConfig"]


def test_a_flash_brain_keeps_thinking_off():
    """The reasoning tier is a Flash model now; its speed comes from no thinking pass."""
    prov = GeminiAgentProvider("fake-key", "gemini-3.8-flash")
    assert prov._generation_config(with_thinking=True)["thinkingConfig"]["thinkingBudget"] == 0

