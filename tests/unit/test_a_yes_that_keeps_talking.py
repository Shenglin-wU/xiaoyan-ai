"""「好 我再想想」 authorized a Facebook publish.

The approval check accepted any message STARTING with an affirmative, so a reply
that opens with 好 and then hesitates counted as consent for an irreversible
outside-world action. For that class of action the approval has to be the whole
message: weighing it up, adding a condition, or asking to change something all
mean not yet.

Found while reconciling two _is_affirmative implementations that had drifted —
commit_flow checked for a hold and not for negatives, confirmation_resolver the
reverse. The live publish path turned out to be safe on that particular
difference (resolve tests _is_hold first, so 「好啦不要發」 revokes), which is why
the check ran against the real path and not the helper alone. The hesitation hole
was the one that was real.
"""
from __future__ import annotations

import pytest

from app.agent import commit_flow, confirmation_resolver, pending_action


@pytest.fixture()
def awaiting():
    pending = pending_action.make_publish_pending(
        content="測試文章內容", target_platform="facebook", account="me", draft_id="d1")
    return {"pending_action": pending,
            "current_stage": confirmation_resolver.AWAITING_APPROVAL,
            "draft_body": "測試文章內容", "publish_after_approval": True}


def _kind(text: str, state: dict) -> str:
    return confirmation_resolver.resolve(text, dict(state))["kind"]


def test_a_plain_yes_still_publishes(awaiting):
    for text in ("好", "OK", "可以了", "發吧", "好，那就發吧"):
        assert _kind(text, awaiting) == confirmation_resolver.AUTHORIZE_PUBLISH, text


def test_hesitation_is_not_consent(awaiting):
    for text in ("好 我再想想", "好，不過我想改一下", "好，等我看一下",
                 "可以，但我想再考慮", "好，先看一下再說"):
        assert _kind(text, awaiting) != confirmation_resolver.AUTHORIZE_PUBLISH, text


def test_refusing_still_revokes(awaiting):
    for text in ("好啦不要發", "好啊先別發", "不要發", "好，但先不要"):
        assert _kind(text, awaiting) == confirmation_resolver.REVOKE, text


def test_both_checks_agree_about_hesitation():
    """The two implementations had each grown a guard the other lacked. Whatever
    else differs, neither may read hesitation as a yes."""
    for text in ("好 我再想想", "好，不過我想改一下", "可以，但我想再考慮"):
        assert commit_flow._is_affirmative(text) is False, text
        assert confirmation_resolver._is_affirmative(
            text, list(pending_action.DEFAULT_CONFIRMATION)) is False, text


def test_the_vocabulary_has_one_home():
    assert pending_action.hesitates("我再想想") is True
    assert pending_action.hesitates("好") is False
    assert pending_action.hesitates("發吧") is False
