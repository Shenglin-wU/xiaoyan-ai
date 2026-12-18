from __future__ import annotations

from app.agent import voice_response_planner as vrp


def test_professional_voice_reply_removes_provider_names_and_boss():
    out = vrp.to_speakable(
        "BOSS，xiaoyan 已經幫你整理完成。https://example.com/report\n需要我接著處理時直接說。",
        max_sentences=2,
        assistant_name="小言",
        user_title="",
    )
    assert "BOSS" not in out
    assert "Friday" not in out
    assert "http" not in out
    assert "小言" in out


def test_professional_voice_reply_preserves_configured_names():
    out = vrp.to_speakable(
        "BOSS，xiaoyan 已經幫你整理完成。https://example.com/report",
        max_sentences=2,
        assistant_name="Friday",
        user_title="boss",
    )
    assert "BOSS" in out
    assert "Friday" in out
    assert "小言" not in out
    assert "http" not in out


def test_professional_voice_reply_uses_arbitrary_configured_identity():
    out = vrp.to_speakable(
        "BOSS，xiaoyan 已經幫你整理完成。https://example.com/report",
        max_sentences=2,
        assistant_name="小美",
        user_title="老闆",
    )
    assert "小美" in out
    assert "xiaoyan" not in out
    assert "BOSS" not in out
    assert "http" not in out


def test_professional_voice_reply_replaces_wrong_assistant_name_with_configured_name():
    out = vrp.to_speakable(
        "小言已經完成。",
        max_sentences=1,
        assistant_name="Friday",
        user_title="",
    )
    assert "Friday" in out
    assert "小言" not in out


def test_professional_voice_reply_compacts_polite_fillers():
    out = vrp.to_speakable(
        "好的，我已經把資料整理完成。請問今天有什麼事情需要我幫忙處理嗎？",
        max_sentences=2,
    )
    assert out.startswith("已經把資料整理完成")
    assert "還有什麼要我接著處理" in out
    assert "好的" not in out


def test_card_voice_points_to_screen_without_reading_everything():
    out = vrp.for_voice(
        "已經整理成報告，重點放在畫面上。\n一、資料來源。\n二、比較結果。",
        has_card=True,
    )
    assert "畫面" in out
    assert len(out) < 80
