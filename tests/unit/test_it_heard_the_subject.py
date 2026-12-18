"""「幫我生一張楊梅房市的配圖」 → 「你想做什麼樣的圖？」

The subject was in the sentence. 生 was not among the creation verbs — 生成 was,
but not the 「生一張」 most people say — so no pattern matched and 小言 asked about
something it had just been told.
"""
from __future__ import annotations

from app.agent import router


def test_the_common_way_of_asking_for_a_picture():
    assert router._extract_image_topic("幫我生一張楊梅房市的配圖") == "楊梅房市"
    assert router._extract_image_topic("幫我生一幅山水圖") == "山水"


def test_the_noun_does_not_leak_into_the_subject():
    """A greedy capture left the first half of 配圖 behind: 「楊梅房市的配」."""
    assert not router._extract_image_topic("幫我生一張楊梅房市的配圖").endswith("配")
    assert router._extract_image_topic("配一張社區外觀圖") == "社區外觀"


def test_other_phrasings_still_work():
    assert router._extract_image_topic("幫我畫一隻貓") == "一隻貓"
    assert router._extract_image_topic("做一張楊梅民生街的宣傳圖") == "楊梅民生街的宣傳"


def test_no_subject_still_asks():
    assert router._extract_image_topic("幫我生一張圖") == ""


def test_a_verb_that_is_not_a_verb():
    """The measure word is required, so 醫生 and 學生 cannot open an image request."""
    assert router._extract_image_topic("幫我找醫生的資料") == ""
    assert router._extract_image_topic("幫我查學生的名冊") == ""
