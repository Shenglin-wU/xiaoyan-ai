"""When the user names the AI to use, that is the routing decision.

「幫我用 ChatGPT 問一下這題」 classified as ordinary chat, so 小言 answered from its
own model — which is not using the tool the person picked, it is talking over them.
Naming a service is the clearest routing signal there is, so it outranks every other
rule in this module.
"""

from __future__ import annotations

from app.agent import ai_tool_router as router


def test_a_named_service_is_honoured():
    for text, expected in (("幫我用 ChatGPT 問一下這題怎麼解", "ChatGPT"),
                           ("去 Claude 問問看", "Claude"),
                           ("幫我上 Gemini 查", "Gemini"),
                           ("用 DeepL 翻成日文", "DeepL"),
                           ("幫我開 Perplexity 查一下", "Perplexity")):
        decision = router.route(text)
        assert decision.get("user_named_service"), text
        assert decision["web_candidates"][0]["name"] == expected, text


def test_mentioning_a_service_is_not_asking_for_it():
    """「我昨天用 ChatGPT 查過了，你幫我整理」 is a report of what the user already did."""
    for text in ("ChatGPT 是什麼", "我昨天用 ChatGPT 查過了，你幫我整理",
                 "之前用 Claude 問過"):
        assert not router.route(text).get("user_named_service"), text


def test_the_directive_says_to_go_and_use_it_and_to_admit_failure():
    decision = router.route("幫我用 ChatGPT 問一下這題")
    text = router.directive(decision)
    assert "ChatGPT" in text and "可見瀏覽器" in text
    assert "必須明講" in text, "it has to disclose when it did not use the service"


def test_a_login_free_service_is_not_marked_as_needing_one():
    assert router.route("用 DeepL 翻成日文")["needs_login"] is False
    assert router.route("幫我用 ChatGPT 問一下")["needs_login"] is True
