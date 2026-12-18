"""「幫我用 ChatGPT 問…」 arrived with no browser tools at all.

ai_tool_router decided positively that the user named a service, and the loop
prompt told the model to drive that site in the visible browser. The tool policy
had already classified the turn as pure conversation — because intent fell
through to chat_or_unknown and nothing else claimed it — and removed every
browser tool. The model could only search, and the honesty guard then had to
explain that it had not used ChatGPT. It was never able to.

This is the fall-through-as-decision rule from CLAUDE.md: chat_or_unknown means
nothing recognised the turn, never that the turn is chat.
"""

from __future__ import annotations

import pytest

from app.agent import task_semantics, tool_access_policy, understanding


def _policy(message: str) -> dict:
    u = understanding.understand(message, {})
    u.setdefault("original_text", message)
    return tool_access_policy.with_skill_tools(tool_access_policy.decide(u), message, u), u


@pytest.mark.parametrize("message", [
    "幫我用 ChatGPT 問一下台灣房市 2026 走勢",
    "去 Perplexity 查這個題目",
    "用 Gemini 幫我翻譯這段",
])
def test_asking_to_use_a_named_service_is_work_and_keeps_the_tools(message):
    policy, u = _policy(message)
    assert task_semantics.names_real_work(u) is True, message
    assert policy["mode"] != "conversation_only", message
    assert policy.get("allowed_tools") is None, "the turn needs the browser it was told to drive"


@pytest.mark.parametrize("message", [
    "ChatGPT 是什麼？",
    "你覺得 Gemini 和 Claude 差在哪",
    "早安",
])
def test_talking_about_a_service_is_still_conversation(message):
    policy, u = _policy(message)
    assert task_semantics.names_real_work(u) is False, message
    assert policy["mode"] == "conversation_only", message


def test_the_directive_and_the_policy_no_longer_contradict_each_other():
    """The prompt told the model to operate a site; the policy had withdrawn the
    means. Whichever is right, they may not disagree in silence."""
    from app.agent import ai_tool_router

    message = "幫我用 ChatGPT 問一下台灣房市 2026 走勢"
    policy, u = _policy(message)
    decision = ai_tool_router.route(message, u)
    assert decision.get("user_named_service") is True
    assert "瀏覽器" in ai_tool_router.directive(decision)
    assert policy.get("allowed_tools") is None


def test_our_own_search_is_withheld_when_the_user_chose_the_source():
    """It drove ChatGPT and ran a web search in the same turn, then answered from
    the search. They chose who should answer; if we cannot reach that source the
    honest outcome is saying where it stuck, not a substitute presented as theirs."""
    from app.tools import registry

    registry.ensure_loaded()
    schemas = registry.available_schemas()
    policy, _ = _policy("幫我用 GPT 問台灣房市")
    names = {s["name"] for s in tool_access_policy.filter_schemas(schemas, policy)}

    assert "web_search" not in names and "web_fetch" not in names
    assert len([n for n in names if n.startswith("browser_")]) > 10, "the browser route stays"


def test_an_ordinary_research_turn_keeps_search():
    from app.tools import registry

    registry.ensure_loaded()
    schemas = registry.available_schemas()
    policy, _ = _policy("幫我查一下台灣房市 2026 走勢")
    names = {s["name"] for s in tool_access_policy.filter_schemas(schemas, policy)}
    assert "web_search" in names
