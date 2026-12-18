r"""A film asked from the owner's own photos is made from them, and saved beside them.

Free-key stability check (2026-11-03): 「用桌面 範例房屋\591\範例社區 資料夾裡的照片做一支 30 秒的房屋
介紹影片，要有旁白」 - the model listed the folder, then wrote every scene as a picture to
DRAW: a real listing's tour made of AI drawings, saved in Videos. Owner, same day: 「我是希望
原檔案在哪就存在哪」."""

from __future__ import annotations

import pytest

from app.agent import turn_context
from app.tools import video_produce


@pytest.mark.parametrize("text", [
    "用桌面 範例房屋\\591\\範例社區 資料夾裡的照片做一支 30 秒的房屋介紹影片",
    "用我的照片做一支生日影片",
    "做一支影片，素材：C:\\Users\\x\\a.jpg",
    "把下載裡的影片做成介紹片",
])
def test_the_owners_own_pictures_are_heard(text):
    assert video_produce.names_own_pictures(text)


@pytest.mark.parametrize("text", [
    "幫我做一支介紹台灣夜市的短影音",
    "做一支中秋節影片，要有月亮的圖",
])
def test_a_film_to_draw_is_not_one_of_the_owners(text):
    assert not video_produce.names_own_pictures(text)


def test_a_production_with_no_owner_photo_is_sent_back(monkeypatch):
    turn_context.set_owner_text("用桌面 範例房屋\\591\\範例社區 資料夾裡的照片做一支 30 秒的房屋介紹影片")
    from app.agent import editor_project_ask

    monkeypatch.setattr(editor_project_ask, "ask_first", lambda *a, **k: "", raising=False)
    res = video_produce._produce({"scenes": [{"narration": "這是一間三房的好宅，採光很好。",
                                              "picture": "明亮的客廳"}],
                                  "editor_draft": False})
    assert not res.success and res.error_type == "owner_photos_not_used"
    assert "file" in res.error_message


def test_narration_subtitles_keep_numbers_and_what_de_ties_together():
    """「總價一千六百｜三十八萬」 and 「開啟您的｜理想生活」 were on screen in the same film."""
    from app.media import video_production as vp

    lines = vp.caption_pieces("範例社區二期稀有釋出，總價一千六百三十八萬，開啟您的理想生活。", 8)
    assert "總價一千六百三十八萬" in lines and "開啟您的理想生活" in lines
    lines = vp.caption_pieces("寬敞明亮的客廳，採光通風極佳，給家人最舒適的生活空間。", 6)
    assert not any(ln.endswith("的") and ln != "寬敞明亮的客廳" for ln in lines)
    assert any("舒適的生活空間" in ln for ln in lines)
