"""小言 said 「我為您向 GPT 查詢並結合了 2026 年最新的房市研究分析」. It had not asked GPT
anything — it had no browser tools that turn — and the correction that exists for
exactly this stayed silent, because it skipped any reply that already mentioned the
service by name. The reply that names the service hardest is the one claiming to
have used it, so the guard switched itself off precisely where it was needed.

Naming a thing is not evidence of having used it.
"""

from __future__ import annotations

import pytest

from app.agent import ai_tool_router
from app.agent.response_formatter import _scrub_forbidden

DECISION = {"user_named_service": True,
            "web_candidates": [{"name": "ChatGPT", "url": "https://chatgpt.com"}]}


@pytest.mark.parametrize("reply", [
    "我為您向 ChatGPT 查詢並整理出以下趨勢",
    "我這就去 ChatGPT 幫我們繪製一張海報",
    "問了 ChatGPT 之後，我把重點整理如下",
])
def test_a_false_claim_of_having_asked_is_corrected_not_skipped(reply):
    note = ai_tool_router.substitution_note(DECISION, reply, used_browser=False)
    assert note, "the reply mentioning the name is why it needs correcting"
    assert "更正" in note, "it contradicts something the reply asserted"
    assert "沒有真的去 ChatGPT" in note


def test_a_reply_that_claims_nothing_still_gets_the_plain_disclosure():
    note = ai_tool_router.substitution_note(DECISION, "以下是台灣房市趨勢", used_browser=False)
    assert note.startswith("（說明"), "nothing to contradict, so nothing to correct"


def test_nothing_is_said_when_the_service_really_was_used():
    assert ai_tool_router.substitution_note(
        DECISION, "我為您向 ChatGPT 查詢", used_browser=True) == ""


@pytest.mark.parametrize("reply,gone", [
    ("我這就去畫一張海報。請稍等我一下，畫面馬上來！", "馬上來"),
    ("我來處理。給我一點時間，很快就好。", "很快就好"),
])
def test_a_promised_deliverable_is_removed_whole_sentence_and_all(reply, gone):
    out = _scrub_forbidden(reply)
    assert gone not in out
    assert "。！" not in out and "，。" not in out, "no punctuation left stranded"


@pytest.mark.parametrize("kept", ["真的嗎？！", "好的！我明白了。", "第一句。第二句。"])
def test_ordinary_punctuation_survives(kept):
    assert _scrub_forbidden(kept) == kept
