"""Background music made locally, and links into the apps people already use.

「做成一支有配樂感的短片」 came back silent (the only music generator was a paid
service the owner chose not to use). LINE / Outlook / Google Maps had no way in.
"""

from __future__ import annotations

import wave
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np
import pytest

from app import paths
from app.agent import executor, prefill_links
from app.tools import manifest

av = pytest.importorskip("av")


def _run(name, args):
    return executor.run_tool(name, args, confirmed=False)


def test_a_track_of_every_mood_is_made_here(tmp_path):
    from app.media import music_gen, video_analysis

    for mood in music_gen.MOODS:
        r = _run("make_music", {"mood": mood, "seconds": 12, "path": str(tmp_path / f"{mood}.wav")})
        assert r.success and r.verified, (mood, r.error_message)
        with wave.open(r.data["local_path"]) as w:
            pcm = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768
        assert 0.05 < float(np.sqrt((pcm ** 2).mean())) and np.abs(pcm).max() < 0.99   # sound, no clipping
        found = video_analysis.beats(r.data["local_path"])
        assert abs(found["bpm"] - r.data["bpm"]) < 2, (mood, found["bpm"])             # beat-sync can use it
    assert "不花錢" in r.summary
    manifest.record([{"tool_name": "make_music", "test_name": "test_a_track_of_every_mood_is_made_here",
                      "passed": True}])


def test_a_video_with_no_music_file_gets_music_of_its_length():
    from tests.integration.test_video_tools import _clip
    from app.media.video_editor import _audio_chunks

    folder = paths.UPLOADS_PATH / "music_video"
    folder.mkdir(parents=True, exist_ok=True)
    clip = _clip(folder / "silent.mp4", 6, (90, 140, 200))
    r = _run("video_edit", {"clips": [{"path": str(clip)}], "music_mood": "cheerful", "original_volume": 0})
    assert r.success, r.error_message
    x = np.concatenate([c.mean(axis=0) for c in _audio_chunks(Path(r.data["local_path"]))])
    q = 48000 // 2
    levels = [float(np.sqrt((x[i:i + q] ** 2).mean())) for i in range(0, x.size - q, q)]
    assert min(levels[1:-3]) > 0.02 and "沒有版權問題" in r.summary                # music all the way


def test_links_into_line_outlook_and_maps():
    url, what = prefill_links.build("line_share", {"body": "週五七點同學會"})
    assert url.startswith("https://line.me/R/share?text=") and "選好聊天室" in what
    url, _ = prefill_links.build("outlook_event", {"title": "看房", "start": "2026-10-09T16:00"})
    q = parse_qs(urlparse(url).query)
    assert q["subject"] == ["看房"] and q["startdt"] == ["2026-10-09T16:00:00"] and q["enddt"] == ["2026-10-09T17:00:00"]
    url, _ = prefill_links.build("maps_directions", {"destination": "台北101", "mode": "大眾運輸"})
    q = parse_qs(urlparse(url).query)
    assert q["destination"] == ["台北101"] and q["travelmode"] == ["transit"]
    assert prefill_links.build("maps_search", {})[0] == ""


def test_a_schedule_question_is_answered_without_a_second_round():
    """「我後天有什麼行程？」 spent a second model round rephrasing a ready list."""
    from app.agent import loop
    from app.agent.providers.base import ProviderResponse, ToolCall
    from app.agent.providers.scripted import ScriptedProvider
    from app.routines import calendar_events as ce

    if ce._file().exists():
        ce._file().unlink()
    ask = ProviderResponse(tool_calls=[ToolCall("calendar_list_events", {}, "c1")])
    provider = ScriptedProvider([ask, ProviderResponse(text="（不該被叫到）", stop_reason="STOP")])
    res = loop.run_tool_loop(provider, "我後天有什麼行程？")
    # One round, and the reply is the calendar's own words (reminders other tests
    # booked may be listed too - that is the same answer).
    assert len(provider.calls) == 1
    assert res["friendly_message"] == res["steps"][-1]["summary"] and "行程" in res["friendly_message"]
    # A request that goes on still gets its second round.
    provider = ScriptedProvider([ask, ProviderResponse(text="好，我也幫你提醒。", stop_reason="STOP")])
    res = loop.run_tool_loop(provider, "我後天有什麼行程？然後幫我排一個提醒")
    assert len(provider.calls) == 2 and "提醒" in res["friendly_message"]
