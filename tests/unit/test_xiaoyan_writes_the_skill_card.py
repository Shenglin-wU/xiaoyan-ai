"""使用者上傳技能,說明那些小言要幫忙寫上去。

A taught skill's description was the owner's instruction, pasted back verbatim.
On a private machine that is merely blunt. On a public marketplace it is the only
thing another person has to decide whether to install a stranger's method -- and
one of the published skills had 「做某事」 as its entire description.

An instruction is addressed to 小言; a description is addressed to a reader. So
小言 writes the card copy. What it must not do is more important than what it does,
and that is what these pin: no invented capabilities, no description at all when
it cannot write one, and the owner's exact words left alone underneath.
"""

from __future__ import annotations

import pytest

from app.skills import catalog, describe


class _Reply:
    def __init__(self, text):
        self.text = text


class _Provider:
    """A provider that answers with whatever the test wants, in order."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = []

    def build_initial_messages(self, system, user, history=None):
        self.asked.append((system, user))
        return [{"role": "user", "content": user}]

    def generate(self, messages, tools, on_delta=None, on_activity=None):
        return _Reply(self.answers.pop(0) if self.answers else "")


class _BrokenProvider(_Provider):
    def generate(self, messages, tools, on_delta=None, on_activity=None):
        raise ConnectionError("no network")


def test_it_writes_a_description_a_stranger_can_read():
    provider = _Provider("把看屋心得整理成優點、缺點與追蹤事項三段", "看屋速記")
    written = describe.write_card_copy("把我講的看屋心得整理成三段", provider=provider)
    assert written["description"] == "把看屋心得整理成優點、缺點與追蹤事項三段"
    assert written["name"] == "看屋速記"


def test_a_name_the_owner_chose_is_never_overwritten():
    provider = _Provider("整理看屋心得")
    written = describe.write_card_copy("把看屋心得整理成三段", name="屋況速記",
                                       provider=provider)
    assert written["name"] == "", "it must not rename what the owner named"
    assert len(provider.asked) == 1, "and must not spend a call asking for one"


def test_no_provider_means_no_description_not_an_invented_one():
    """Offline it returns nothing and the caller keeps the owner's own words.

    Teaching a skill must not wait on, or fail because of, a network call -- and an
    offline placeholder dressed up as a description is the worse of the two failures.
    """
    written = describe.write_card_copy("把看屋心得整理成三段", provider=None)
    assert written == {"name": "", "description": ""} or written["description"] == ""


def test_a_provider_that_fails_is_silence_not_a_guess():
    written = describe.write_card_copy("把看屋心得整理成三段", provider=_BrokenProvider())
    assert written["description"] == ""
    assert written["name"] == ""


def test_a_model_that_answers_about_the_question_is_discarded():
    for chatter in ("好的，這個技能會…", "以下是說明：整理看屋心得", "我會幫你整理"):
        written = describe.write_card_copy("把看屋心得整理成三段",
                                           provider=_Provider(chatter, ""))
        assert written["description"] == "", chatter


def test_quotes_trailing_stops_and_extra_lines_are_stripped():
    provider = _Provider("「整理看屋心得成三段」。" + chr(10) + "另外還可以…", "")
    written = describe.write_card_copy("把看屋心得整理成三段", provider=provider)
    assert written["description"] == "整理看屋心得成三段"


class TestItDescribesOnlyWhatWasTaught:
    """The one thing that would make this worse than pasting the instruction back.

    A description naming a capability the instruction never mentioned is a claim
    someone acts on, and it is believed precisely because it reads well.
    """

    def test_an_invented_capability_is_rejected(self):
        assert not describe.describes_only_what_was_said(
            "整理心得並自動發布到臉書", "把看屋心得整理成三段")
        assert not describe.describes_only_what_was_said(
            "查完之後寄給客戶", "幫我查一下屋況")
        assert not describe.describes_only_what_was_said(
            "把檔案刪掉", "整理一下我的桌面")

    def test_the_same_claim_worded_differently_is_not_an_invention(self):
        """「發到臉書」 and 「發布至臉書」 are one claim.

        A literal word-for-word check called the second an invention of the first,
        which rejects a description for being better written than the instruction.
        """
        assert describe.describes_only_what_was_said(
            "上網查詢實價登錄資訊並將結果發布至臉書", "幫我上網查實價登錄然後發到臉書")
        assert describe.describes_only_what_was_said(
            "列出今日財經與科技領域各五則新聞", "列今天財經和科技各五則新聞")

    def test_a_faithful_description_passes(self):
        assert describe.describes_only_what_was_said(
            "把看屋心得整理成優點缺點追蹤事項三段", "把我講的看屋心得整理成優點缺點追蹤事項三段")


class TestTheOwnersWordsSurvive:
    def test_the_written_description_goes_on_the_card_and_the_instruction_stays(self, tmp_path):
        candidate = catalog.generate_candidate(
            prompt="把我講的看屋心得整理成三段", name="屋況速記",
            description="把看屋心得整理成優點、缺點與追蹤事項三段")
        skill = candidate["skill"]
        assert skill["description"] == "把看屋心得整理成優點、缺點與追蹤事項三段"

        from pathlib import Path

        body = (Path(candidate["candidate_dir"]) / "SKILL.md").read_text(encoding="utf-8")
        # What the skill runs on is what the owner said, word for word.
        assert "## Owner Request" in body
        assert "把我講的看屋心得整理成三段" in body

    def test_no_written_description_falls_back_to_the_instruction(self):
        candidate = catalog.generate_candidate(
            prompt="把我講的看屋心得整理成三段", name="屋況速記", description="")
        assert candidate["skill"]["description"] == "把我講的看屋心得整理成三段"

    def test_permissions_come_from_the_instruction_never_the_description(self):
        """Reading permissions out of prose would let a sentence grant the browser."""
        candidate = catalog.generate_candidate(
            prompt="把我講的看屋心得整理成三段", name="屋況速記",
            description="整理看屋心得，之後可以用瀏覽器發布出去")
        assert "browser" not in candidate["skill"]["permissions"], candidate["skill"]
