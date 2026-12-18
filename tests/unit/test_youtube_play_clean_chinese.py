from __future__ import annotations

from app.agent import router
from app.agent.skills import youtube_play as yt


def test_clean_chinese_music_command_routes_to_youtube_play():
    target = yt.build_target("播放熱血音樂")

    assert target is not None
    assert target["kind"] == "search"
    assert target["query"] == "熱血音樂"
    assert target["vague"] is True
    assert target["music_intent"] is True
    assert yt._eligible("播放熱血音樂", {}) is True
    assert router._task_skill_eligible("youtube_play", "播放熱血音樂", None, None)


def test_clean_chinese_open_youtube_play_music_routes_to_youtube_play():
    target = yt.build_target("幫我開啟 YouTube 播放工作音樂")

    assert target is not None
    assert target["query"] == "工作音樂"
    assert target["clean_zh"] is True


def test_custom_assistant_name_is_removed_from_media_query(monkeypatch):
    monkeypatch.setattr(yt.wake_names, "configured_name", lambda default="小言": "小安")

    target = yt.build_target("小安，幫我開啟 YouTube 播放工作音樂")

    assert target is not None
    assert target["query"] == "工作音樂"


def test_clean_chinese_non_media_play_does_not_route_to_youtube():
    assert yt.build_target("播放簡報") is None
    assert yt._eligible("播放簡報", {}) is False
