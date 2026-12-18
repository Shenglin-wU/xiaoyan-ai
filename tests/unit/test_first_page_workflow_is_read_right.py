"""The sentences that start the first Facebook Page workflow are read as what they ask for
(2026-12-03, critical-path review). Three were read wrong:

- 「寫一篇貼文，放進發文框就好，先不要發」 - the owner-presses workflow itself - was a
  cancellation, so nothing would have been written into the composer;
- 「發一張照片…文字你幫我寫」 was a draft shown in the chat, never posted;
- a page named without quotes (「用好宅日常粉專的身分發」) lost its name, so the account the
  press is checked against was 「one of my pages」.

Replayed over the owner's 851 stored requests: none changes."""

from __future__ import annotations

import pytest

from app.agent import publish_intent
from app.social import identity


def test_fill_the_composer_and_hold_is_not_a_cancellation():
    p = publish_intent.classify("幫我在粉絲專頁「好宅日常」寫一篇貼文，放進發文框就好，先不要發")
    assert p["level"] == publish_intent.FILL_EDITOR
    assert p["requested_actions"] == ["compose", "fill_editor"]
    assert "publish" not in p["requested_actions"]
    assert p["publish_authorization"]["explicit"] is False and p["publish_authorization"]["revoke"] is True


@pytest.mark.parametrize("text", ["先不要發", "取消發布", "這篇先不要發，放到桌面資料夾"])
def test_a_plain_hold_is_still_a_cancellation(text):
    assert publish_intent.classify(text)["level"] == publish_intent.CANCEL


def test_a_draft_with_a_hold_and_no_composer_stays_a_draft():
    assert publish_intent.classify("幫我寫一篇貼文，先不要發")["level"] == publish_intent.DRAFT_CONTENT


@pytest.mark.parametrize("text", ["在我的粉專發一張照片，照片在桌面的看屋.jpg，文字你幫我寫",
                                  "幫我在脆發一篇，內容你想"])
def test_words_left_to_xiaoyan_do_not_make_a_post_a_draft(text):
    p = publish_intent.classify(text)
    assert p["level"] == publish_intent.PUBLISH
    assert p["requested_actions"] == ["fill_editor", "publish", "verify_publication"]


@pytest.mark.parametrize("text", ["幫我發文，打一份稿給我看", "幫我寫一封信，內容你幫我寫"])
def test_a_draft_or_a_letter_is_not_turned_into_a_post(text):
    assert publish_intent.classify(text)["level"] != publish_intent.PUBLISH


@pytest.mark.parametrize("text,name", [("用好宅日常粉專的身分發一篇週末看屋的文章", "好宅日常"),
                                       ("以好宅日常粉絲專頁的名義發一篇", "好宅日常"),
                                       ("幫我在粉專「好宅日常」發一篇", "好宅日常")])
def test_a_page_named_with_or_without_quotes_is_that_page(text, name):
    assert identity.post_as(text) == {"as": identity.PAGE, "name": name}


@pytest.mark.parametrize("text", ["用我的粉專的身分發一篇", "在粉專發一篇", "用粉專發"])
def test_my_page_names_no_page(text):
    assert identity.post_as(text) == {"as": identity.PAGE, "name": ""}


def test_a_group_post_is_the_person():
    assert identity.post_as("幫我在臉書社團「楊梅買房交流」發一篇看屋心得")["as"] == identity.PERSON
