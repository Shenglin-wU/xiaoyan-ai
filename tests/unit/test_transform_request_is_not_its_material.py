"""The text to translate or rewrite is material, not the user's instruction.

「把這句翻成英文：我們下季會在南部開一間新門市」 was classified open_result from the 開
in the sentence to translate, and the reply asked what to search for.
"""

from __future__ import annotations

from app.agent import understanding


def test_the_material_after_the_colon_does_not_decide_the_intent():
    assert understanding._classify_intent(
        "把這句翻成英文：我們下季會在南部開一間新門市，並導入新的庫存系統。") == "transform_text"
    assert understanding._classify_intent(
        "把這段改寫得正式一點：請刪除舊檔案，然後打開新的系統。") == "transform_text"
    assert understanding._classify_intent("Translate this: open the door and delete the file") == "transform_text"


def test_the_material_is_not_a_live_data_question():
    from app.agent import freshness

    msg = "把這句翻成英文：我們下季會在南部開一間新門市，並導入新的庫存系統。"
    assert freshness.classify(msg, understanding.understand(msg, {}))["tier"] == freshness.TIER_C
    assert freshness.classify("今天台北天氣怎樣", {})["tier"] == freshness.TIER_A, "real live questions stay live"


def test_ordinary_requests_are_unchanged():
    assert understanding._classify_intent("幫我刪除桌面上的舊檔案") == "delete_files"
    assert understanding._classify_intent("幫我查一下今天台灣的新聞") != "transform_text"
    assert understanding._classify_intent("翻譯是什麼意思") != "transform_text", "no colon, no material"
