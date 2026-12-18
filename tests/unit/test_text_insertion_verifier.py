"""本輪 §六: filling a composer is not done until the text is verified IN the box —
readback >=80% match PLUS >=2 evidence items; a visible publish button is recorded but
NEVER clicked; OCR readback is an allowed alternative.
"""

from __future__ import annotations

from app.browser import text_insertion_verifier as tiv


def test_match_ratio_substring_is_full():
    assert tiv.match_ratio("端午節快樂", "端午節快樂 #貼文") == 1.0
    assert tiv.match_ratio("", "anything") == 0.0
    assert tiv.match_ratio("完全不同", "abcxyz") < 0.5


def test_success_requires_focus_paste_and_readback_match():
    draft = "今天是端午節，祝大家佳節愉快。"
    v = tiv.verify(expected_text=draft, readback_text=draft,
                   editable_focused=True, paste_executed=True,
                   composer_dialog_visible=True, publish_button_visible=True)
    assert v["success"] is True
    assert "editable_focused" in v["evidence"]
    assert "paste_executed" in v["evidence"]
    assert "readback_text_matched" in v["evidence"]
    assert "publish_button_visible_but_not_clicked" in v["evidence"]
    assert len(v["evidence"]) >= 2


def test_no_readback_match_is_not_success():
    v = tiv.verify(expected_text="端午節快樂", readback_text="",
                   editable_focused=True, paste_executed=True,
                   composer_dialog_visible=True)
    assert v["success"] is False
    assert v["text_present"] is False


def test_below_threshold_fails():
    v = tiv.verify(expected_text="端午節快樂一整天都開心", readback_text="端午",
                   editable_focused=True, paste_executed=True)
    assert v["success"] is False


def test_ocr_readback_allowed():
    draft = "端午節安康"
    v = tiv.verify(expected_text=draft, readback_text="",
                   editable_focused=True, paste_executed=True,
                   composer_dialog_visible=True, ocr_text=draft)
    assert v["readback_via_ocr"] is True
    assert v["text_present"] is True
    assert v["success"] is True


def test_not_focused_not_success_even_with_text():
    v = tiv.verify(expected_text="abc", readback_text="abc",
                   editable_focused=False, paste_executed=True,
                   composer_dialog_visible=True)
    assert v["success"] is False
