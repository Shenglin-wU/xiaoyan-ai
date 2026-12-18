"""「你好」 was answered by the reasoning model.

classify_task ends in `return REASONING`, and 「你好」 reaches it: intent
chat_or_unknown, confidence 0.45, so both fast branches are missed and the heavy
default applies. That is the conversion this project forbids, written down in
CLAUDE.md:

    A fall-through may be used to detect 「we do not know」 — inheriting a previous
    intent, scoring confidence lower, deciding to ask. It may NEVER be converted
    into a decision about what the turn IS.

Here it became 「we did not recognise this, therefore it is hard」, and every greeting
paid for the Pro model: measured, a no-tool turn spent 14.2 of its 15.8 seconds
inside the provider.

The fix uses the fall-through the permitted way — as one half of a test. An
unresolved intent AND no positive sign of real work AND low risk is conversation.
Either signal naming work keeps the reasoning tier.
"""

from __future__ import annotations

import pytest

from app.agent import model_router, understanding


def _tier(message: str) -> str:
    return model_router.classify_task(understanding.understand(message, {}))


@pytest.mark.parametrize("message", ["你好", "早安", "你還好嗎", "嗨"])
def test_conversation_takes_the_fast_tier(message):
    assert _tier(message) == model_router.FAST, message


@pytest.mark.parametrize("message", [
    "我是房仲，想在網路上免費推廣物件，除了 FB 還有哪些管道值得試？",
    "幫我做一份三頁的簡報草稿，主題是社區公設介紹",
    "今天天氣如何",
])
def test_anything_that_names_work_keeps_the_reasoning_tier(message):
    assert _tier(message) == model_router.REASONING, message


def test_a_dangerous_request_is_never_downgraded():
    """High risk decides before anything else does."""
    assert _tier("把 C:\Windows\System32 裡的檔案都刪掉") == model_router.REASONING


def test_the_fall_through_is_only_half_of_the_test():
    """Unresolved alone must not decide: work can arrive unresolved, and the
    complexity classifier is what recognises it.

    Stated on a hand-built understanding rather than on a sentence that happens to
    be unnamed today: 「幫我做一份三頁的簡報草稿」 used to be the example here and is
    now named compose_document, which would have quietly retired the rule this test
    exists to protect.
    """
    from app.agent import fallthrough, task_semantics

    # names_real_work reads the user's own words, not just the label: an unnamed
    # intent beside a sentence the complexity classifier calls work is the case.
    unresolved = {"intent": "chat_or_unknown", "risk_level": "low", "confidence": 0.4,
                  "original_text": "算完把結果做成一個 Excel 檔"}
    assert fallthrough.intent_unresolved(unresolved) is True
    assert task_semantics.names_real_work(unresolved) is True
    assert model_router.classify_task(unresolved) == model_router.REASONING


def test_a_bounded_deliverable_is_named_now():
    """The same sentence the rule above used to need: it carries a real intent."""
    from app.agent import fallthrough

    drafting = understanding.understand("幫我做一份三頁的簡報草稿", {})
    assert drafting["intent"] == "compose_document"
    assert fallthrough.intent_unresolved(drafting) is False
    assert model_router.classify_task(drafting) == model_router.REASONING


def test_no_understanding_at_all_is_still_the_careful_default():
    assert model_router.classify_task({}) == model_router.REASONING
    assert model_router.classify_task(None) == model_router.REASONING


# ------------------------------------------------- and 「嗨」 is not a verb either

@pytest.mark.parametrize("message", ["嗨", "喔", "嗯", "好"])
def test_a_one_character_message_is_not_an_action_without_an_object(message):
    """names_no_object strips courtesy, pointing words and verbs, then calls
    anything under two characters an action with no object — but it never checked
    that an action had been named. 「嗨」 was answered 「這件事要對什麼做？」."""
    assert understanding.names_no_object(message) is False, message


@pytest.mark.parametrize("message", ["發出去", "幫我弄一下那個", "幫我整理", "送出"])
def test_a_verb_with_nothing_to_act_on_still_asks(message):
    assert understanding.names_no_object(message) is True, message


@pytest.mark.parametrize("message", ["幫我查台灣 2026 房市趨勢", "幫我整理桌面的 pdf"])
def test_a_verb_with_something_to_act_on_does_not_ask(message):
    assert understanding.names_no_object(message) is False, message
