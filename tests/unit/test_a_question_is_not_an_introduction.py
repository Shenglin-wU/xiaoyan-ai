"""Asked 「你記得我叫什麼嗎」, it answered 「你叫『什麼嗎』」 — and made a joke about it.

The name pattern matched the question itself: 我叫 followed by 什麼嗎. So the real
name was overwritten by the question, and the owner was told his name was a
question word.
"""
from __future__ import annotations

from app.agent import user_memory


def _facts(message: str) -> dict:
    return {f["key"]: f["value"] for f in user_memory.extract(message)["facts"]}


def test_an_introduction_is_kept():
    assert _facts("我叫建宏")["name"] == "建宏"
    assert _facts("我的名字是小王")["name"] == "小王"
    assert _facts("我叫建宏，你好")["name"] == "建宏"


def test_a_question_stores_nothing():
    for message in ("你記得我叫什麼嗎", "你知道我叫什麼名字嗎？", "我叫什麼？"):
        assert "name" not in _facts(message), message


def test_other_facts_are_unaffected():
    facts = _facts("我是房仲，主要跑楊梅")
    assert facts["occupation"] == "房仲"
    assert facts["work_region"] == "楊梅"
