"""At the publish confirmation only a real yes publishes.

A prefix match authorized the commit on 「好想睡覺」 (starts with 好) and on the
question 「確定嗎」 (starts with 確定).
"""
from __future__ import annotations

import pytest

from app.agent import commit_flow as cf

STATE = cf.COMMIT_CONFIRMATION_REQUIRED


@pytest.mark.parametrize("text", ["好想睡覺", "確定嗎", "可以不要發嗎", "不要送出",
                                  "幫我google一下", "好，我再想想"])
def test_these_do_not_publish(text):
    assert cf.interpret_reply(STATE, text)["commit_authorized"] is False


@pytest.mark.parametrize("text", ["可以", "好的", "發吧", "送出", "確定送出"])
def test_these_do(text):
    assert cf.interpret_reply(STATE, text)["commit_authorized"] is True
