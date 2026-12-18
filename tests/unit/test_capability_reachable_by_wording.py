"""Capabilities that exist but ordinary wording cannot reach.

Sweeping fifteen realistic instructions for turns that name work and receive no
tools found seven. Two were real misroutes to image GENERATION, with the right
tool sitting unused: 「幫我截個圖」 and 「幫我把這張圖去背」 both came back 「你想做什麼
樣的圖？告訴我內容或風格，例如「一隻在海邊的貓，插畫風」。」
"""

from __future__ import annotations

import pathlib

from app.agent import image_assets, task_complexity


def test_a_screen_capture_is_not_a_drawing_request():
    """The word list had 截圖 and 截張圖 but not 截個圖, and 圖 alone counted as
    「draw me something」."""
    for text in ("幫我截個圖", "幫我截圖", "幫我截一張圖", "擷取畫面", "幫我拍個畫面"):
        assert image_assets.is_screenshot_request(text), text
        assert image_assets.wants_image(text) is False, text
        assert task_complexity.classify(text).reason == "screenshot", text


def test_editing_a_picture_is_not_drawing_one():
    """remove_background existed the whole time and was unreachable."""
    for text in ("幫我把這張圖去背", "幫我把這張圖裁切一下", "幫我壓縮這張圖"):
        assert image_assets.wants_image_edit(text), text
        assert image_assets.wants_image(text) is False, text
    assert task_complexity.classify("幫我把這張圖去背").reason == "image_edit_requested"


def test_asking_for_a_drawing_still_asks_for_a_drawing():
    """The narrowing must not take the real image path with it."""
    for text in ("幫我畫一張貓的圖", "幫我做一張社群配圖", "幫我生成圖片"):
        assert image_assets.wants_image(text) is True, text


def test_the_screenshot_wording_has_one_definition():
    import inspect

    source = inspect.getsource(task_complexity)
    assert "image_assets.is_screenshot_request(" in source
    assert "截圖|螢幕截圖" not in source, "a second screenshot word list"


def test_the_direct_route_shares_the_same_screenshot_rule():
    """Found by review. I said the definition was unified and left a second regex in
    direct_local_tasks: it missed 截個圖, so the classifier sent that turn to an owner
    that did not recognise it, and it matched 截圖 inside 「把這張截圖去背」, capturing a
    fresh screen instead of editing the picture."""
    from app.agent import direct_local_tasks

    assert direct_local_tasks._wants_screen_capture("幫我截個圖") is True
    assert direct_local_tasks._wants_screen_capture("把這張截圖去背") is False
    source = pathlib.Path("app/agent/direct_local_tasks.py").read_text(encoding="utf-8")
    assert "截圖|截一張|螢幕截圖" not in source, "a second screenshot word list"
