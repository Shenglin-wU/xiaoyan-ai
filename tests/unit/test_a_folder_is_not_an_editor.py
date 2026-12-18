"""整理資料夾的任務，回覆結尾冒出「內容已準備好，依你的要求先不發布。」

「幫我把這個資料夾整理一下，同類型的檔案放進各自的子資料夾」 was classified as
fill_editor — 「put the content into the posting box」 — on twitter. The stray sentence
was the visible half; the damaging half is that fill_editor sets requested_actions to
[compose, fill_editor] and feeds the completion gate a content task that does not
exist, so a file job is judged against publishing criteria.

Two ambiguities, both the shape this project already names: a token that matches
without checking what it means.

  · 「放進」 says nothing about WHAT it goes into. A folder, a disk or a file is not
    an editor.
  · The platform token 「x」 is one letter. A word boundary is not enough for one
    letter, because a Windows path has boundaries on both sides of it — it has to be aimed
    at: 發到 x / 貼到 x / 在 x 上.
"""

from __future__ import annotations

import pytest

from app.agent import publish_intent


def _level(message: str) -> str:
    return publish_intent.classify(message)["level"]


def _platform(message: str) -> str:
    return publish_intent.classify(message).get("target_platform") or ""


@pytest.mark.parametrize("message", [
    r"幫我把 C:\Users\me\Desktop\歸位測試 這個資料夾整理一下，同類型的檔案放進各自的子資料夾",
    "把檔案放進資料夾",
    "把照片放到圖片資料夾",
])
def test_moving_files_is_not_filling_an_editor(message):
    assert _level(message) != "fill_editor", message


@pytest.mark.parametrize("message", [
    "把這篇放進發文框",
    "把草稿貼到貼文框",
    "幫我把這段文字放進去",
])
def test_filling_an_editor_still_is(message):
    assert _level(message) == "fill_editor", message


def test_one_letter_has_to_be_aimed_at_to_name_a_platform():
    r"""「C:\x\歸位測試」 named X/Twitter as the target of a folder tidy-up."""
    assert _platform(r"幫我把 C:\x\歸位測試 整理一下") == ""
    assert _platform(r"讀 D:\x\報表.xlsx") == ""
    assert _platform("發到 x") == "twitter"
    assert _platform("幫我發文到 X") == "twitter"


@pytest.mark.parametrize("message, platform", [
    ("幫我發到臉書", "facebook"),
    ("幫我發到 ig", "instagram"),
    ("幫我用 Excel 做表", ""),
    ("online 課程資料", ""),
])
def test_the_other_platform_tokens_are_unchanged(message, platform):
    assert _platform(message) == platform


def test_the_decision_is_made_once():
    """has_fill is read by four branches; guarding one of them moved the bug."""
    import inspect

    src = inspect.getsource(publish_intent.classify)
    assert "_fills_a_folder(t)" in src
    assert src.count("_fills_a_folder") == 1, "decided at the source, not per branch"
