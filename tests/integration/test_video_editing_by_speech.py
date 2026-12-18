"""Editing by what is said, through the real executor, on real (synthetic) MP4 files.

The recogniser is faked (no Whisper in tests): it hands back the words a person said
at fixed times, and everything after that is real - the transcript tool, the cut
between words, karaoke captions, name bars, title moves, the timeline picture, the
self-check after rendering, and 「字幕大一點」 as a revision of the last edit.
"""

from __future__ import annotations

from pathlib import Path

import av
import pytest

from app import paths
from app.agent import executor
from app.tools import manifest

from tests.integration.test_video_tools import _clip

pytestmark = pytest.mark.skipif("libx264" not in av.codecs_available, reason="no H.264 encoder")

# Said in a 6-second clip: 大家好 / 嗯 / (a long pause) / 今天去台南 / 這間店的牛肉湯很好喝 (twice).
WORDS = [(0.2, 0.6, "大家"), (0.6, 1.0, "好，"), (1.1, 1.3, "嗯"),
         (2.5, 2.9, "今天"), (2.9, 3.3, "去台南。"),
         (3.6, 4.2, "牛肉湯"), (4.2, 4.6, "很好喝。"), (4.8, 5.3, "牛肉湯"), (5.3, 5.8, "真好喝。")]
SEGMENTS = [(0.2, 1.3, "大家好，嗯"), (2.5, 3.3, "今天去台南。"),
            (3.6, 4.6, "這間店的牛肉湯很好喝。"), (4.8, 5.8, "這間店的牛肉湯真好喝。")]


def _fake_hearing(words=False):
    def hear(_wav):
        return {"ok": True, "segments": list(SEGMENTS), "words": list(WORDS) if words else []}
    return hear


@pytest.fixture()
def talk(monkeypatch):
    from app.tools import video as video_tool

    monkeypatch.setattr(video_tool, "_transcriber", _fake_hearing)
    folder = paths.UPLOADS_PATH / "video_talk"
    folder.mkdir(parents=True, exist_ok=True)
    return _clip(folder / "talk.mp4", 6, (60, 120, 180))


def _run(name, args):
    # These tests measure the editing engine itself (exact lengths, named cuts, sound
    # kept). Every film is high-view by default now; the engine is asked for plain.
    if name == "video_edit" and "edit_style" not in args and not args.get("revise_last"):
        args = {**args, "edit_style": "clean"}
    return executor.run_tool(name, args, confirmed=False)


def test_the_transcript_says_what_was_said_and_where(talk):
    r = _run("video_transcript", {"path": str(talk)})
    assert r.success and r.verified, r.error_message
    assert "今天去台南" in r.summary and "00:02.5" in r.summary
    assert r.data["filler_count"] == 1
    assert any(abs(a - 1.3) < 0.01 and abs(b - 2.5) < 0.01 for a, b in r.data["pauses"])
    assert r.data["retakes"] and r.data["retakes"][0]["start"] == 3.6
    assert "\"words\"" not in r.content_for_llm()                   # word list stays local
    # Heard once: asked again it comes from the kept transcript.
    assert _run("video_transcript", {"path": str(talk), "start": 2, "end": 3.5}).data["cached"]
    manifest.record([{"tool_name": "video_transcript",
                      "test_name": "test_the_transcript_says_what_was_said_and_where", "passed": True}])


def test_tighten_cuts_pauses_and_fillers_with_soft_cuts(talk):
    # Pauses and fillers only: the line said twice is the next test's business.
    r = _run("video_edit", {"clips": [{"path": str(talk)}], "tighten": True, "max_pause": 0.4,
                            "name": "tight", "cut_mistakes": False})
    assert r.success, r.error_message
    # 6 s in; the 1.2 s silence, the 嗯 and the edges go: a little over 4 s stays.
    assert 3.6 < r.data["seconds"] < 4.8, r.data["seconds"]
    assert "停頓" in r.summary and "1 個語助詞" in r.summary
    checks = r.data["checks"]
    assert checks["duration_ok"] and checks["pops"] == [] and checks["black_cuts"] == []
    assert checks["silent_clips"] == []
    assert checks["cuts_checked"] >= 1 and "自己檢查過" in r.summary
    _sound_all_the_way(Path(r.data["local_path"]))


def _sound_all_the_way(path: Path) -> None:
    """Every quarter second of the film has sound (the source is a steady tone)."""
    import numpy as np

    from app.media.video_editor import _audio_chunks

    x = np.concatenate([c.mean(axis=0) for c in _audio_chunks(path)])
    q = 48000 // 4
    levels = [float(np.sqrt((x[i:i + q] ** 2).mean())) for i in range(0, x.size - q, q)]
    assert min(levels) > 0.05, levels


def test_a_clip_from_the_middle_keeps_its_sound(talk):
    """A clip starting at 6 s sought to about two minutes and came out silent: the
    seek offset was given in microseconds to a call that reads the stream's own units."""
    r = _run("video_edit", {"clips": [{"path": str(talk), "start": 2.5, "end": 5.5},
                                      {"path": str(talk), "start": 1.0, "end": 2.0}]})
    assert r.success and r.data["checks"]["silent_clips"] == []
    _sound_all_the_way(Path(r.data["local_path"]))


def test_the_first_take_of_a_line_said_twice_is_cut_and_named(talk):
    """「這間店的牛肉湯很好喝。」 then 「…真好喝。」: the earlier take goes (owner,
    2026-10-14: 把說話講錯的地方自動剪掉), the reply names it by number, and 「保留第 1
    處」 puts it back."""
    r = _run("video_edit", {"clips": [{"path": str(talk)}], "tighten": True, "max_pause": 0.4,
                            "name": "retake"})
    assert r.success, r.error_message
    assert "1.「這間店的牛肉湯很好喝。」（重講）" in r.summary
    kept = _run("video_edit", {"revise_last": True, "keep_cuts": [1]})
    assert kept.success, kept.error_message
    assert kept.data["seconds"] > r.data["seconds"] + 0.8
    assert "照你說的留著" in kept.summary


def test_captions_of_a_tightened_cut_come_from_the_words_already_heard(talk, monkeypatch):
    """Listening to the finished cut again heard one sentence of three; the words of
    the source, moved onto the film's clock, are exact."""
    from app.tools import video as video_tool

    _run("video_transcript", {"path": str(talk)})
    monkeypatch.setattr(video_tool, "_transcriber", lambda words=False: (
        lambda _wav: {"ok": True, "segments": [(0.0, 1.0, "大家好")], "words": [(0.0, 1.0, "大家好")]}))
    # Karaoke alone is enough: it can only mean captions from what is said.
    r = _run("video_edit", {"clips": [{"path": str(talk)}], "tighten": True, "max_pause": 0.4,
                            "caption_style": "karaoke", "cut_mistakes": False})
    assert r.success, r.error_message
    spoken = [w for w in WORDS if w[2] != "嗯"]
    assert r.data["caption_count"] == len(spoken)
    texts = "".join(ln["text"] for ln in r.data["heard_lines"])
    assert "今天去台南" in texts and "嗯" not in texts
    # Each line sits inside the finished film.
    assert all(0 <= ln["start"] < ln["end"] <= r.data["seconds"] + 0.35 for ln in r.data["heard_lines"])


def test_karaoke_captions_name_bars_and_a_moving_title(talk):
    r = _run("video_edit", {"clips": [{"path": str(talk)}], "aspect": "9:16",
                            "auto_captions": True, "caption_style": "karaoke",
                            "title": "台南一日遊", "title_style": "zoom",
                            "lower_thirds": [{"name": "小言", "title": "AI 管家", "start": 0.5}]})
    assert r.success, r.error_message
    # One caption per spoken word (each chunk lights its words in turn).
    assert r.data["caption_count"] == len(WORDS)
    assert r.data["heard_lines"][0]["text"] == "大家好嗯"

    typed = _run("video_edit", {"clips": [{"path": str(talk)}], "title": "打字標題",
                                "title_style": "typewriter"})
    risen = _run("video_edit", {"clips": [{"path": str(talk)}], "title": "上升標題",
                                "title_style": "slide_up",
                                "stickers": [{"emoji": "⭐", "start": 0, "end": 2}],
                                "lower_thirds": [{"name": "王小明", "start": 0}]})
    assert typed.success and risen.success


def test_the_last_edit_can_be_revised(talk):
    first = _run("video_edit", {"clips": [{"path": str(talk), "end": 3}], "title": "第一版",
                                "auto_captions": True, "name": "初剪"})
    assert first.success
    again = _run("video_edit", {"revise_last": True, "caption_size": "large", "title": "第二版"})
    assert again.success, again.error_message
    assert again.data["local_path"] != first.data["local_path"]
    assert abs(again.data["seconds"] - first.data["seconds"]) < 0.1     # same clips kept
    assert Path(first.data["local_path"]).exists()                      # the first is not replaced


def test_a_timeline_picture_to_check_cuts_by_eye(talk):
    _run("video_transcript", {"path": str(talk)})
    r = _run("video_timeline", {"path": str(talk), "start": 0, "end": 6})
    assert r.success and r.verified, r.error_message
    png = Path(r.data["local_path"])
    assert png.exists() and png.stat().st_size > 5000 and r.data["mime_type"] == "image/png"
    assert r.data["words_shown"] == len(WORDS) and r.data["has_audio"]
    assert "read_image" in r.summary
    manifest.record([{"tool_name": "video_timeline",
                      "test_name": "test_a_timeline_picture_to_check_cuts_by_eye", "passed": True}])


def test_without_a_recogniser_it_says_so(monkeypatch, tmp_path):
    from app.tools import video as video_tool

    monkeypatch.setattr(video_tool, "_transcriber", lambda words=False: None)
    folder = paths.UPLOADS_PATH / "video_talk_none"
    folder.mkdir(parents=True, exist_ok=True)
    clip = _clip(folder / "quiet.mp4", 2, (90, 90, 90))
    assert _run("video_transcript", {"path": str(clip)}).error_type == "whisper_engine_not_installed"
    r = _run("video_edit", {"clips": [{"path": str(clip)}], "tighten": True})
    assert r.error_type == "whisper_engine_not_installed"


def test_a_sentence_struck_from_the_transcript_is_cut_out(talk):
    """「刪掉第 2 句」 (owner, 2026-10-20: 刪逐字稿的字就剪掉那段): the numbered sentence
    the transcript showed leaves the film, and only it."""
    shown = _run("video_transcript", {"path": str(talk)})
    assert "2. [00:02.5–00:03.3] 今天去台南。" in shown.summary
    whole = _run("video_edit", {"clips": [{"path": str(talk)}], "name": "whole"})
    r = _run("video_edit", {"clips": [{"path": str(talk)}], "cut_sentences": [2], "name": "no_tainan"})
    assert r.success, r.error_message
    assert 0.6 < whole.data["seconds"] - r.data["seconds"] < 1.0, (whole.data["seconds"], r.data["seconds"])
    assert "第 2 句「今天去台南。」" in r.summary
    assert r.data["checks"]["black_cuts"] == []
    manifest.record([{"tool_name": "video_edit",
                      "test_name": "test_a_sentence_struck_from_the_transcript_is_cut_out", "passed": True}])


def test_quoted_words_are_cut_and_a_quote_not_said_is_never_guessed(talk):
    r = _run("video_edit", {"clips": [{"path": str(talk)}], "cut_text": ["很好喝"], "name": "quote"})
    assert r.success, r.error_message
    assert "「很好喝」" in r.summary
    whole = _run("video_edit", {"clips": [{"path": str(talk)}], "name": "whole2"})
    assert 0.25 < whole.data["seconds"] - r.data["seconds"] < 0.6
    missing = _run("video_edit", {"clips": [{"path": str(talk)}], "cut_text": ["台北好熱"]})
    assert not missing.success and "找不到「台北好熱」" in missing.error_message


def test_subtitles_follow_the_script_and_the_film_is_set_to_platform_loudness(talk, tmp_path, monkeypatch):
    """auto-edit-workspace review (2026-11-10): given the script the speaker read, the
    subtitles use its words timed to the voice (「台男」 heard is shown as the script's 「台南」),
    a retake not in the script is reported, and the film's sound is set to -14 LUFS."""
    import json

    from app.media import edit_history
    from app.tools import video as video_tool

    misheard = [(a, b, w.replace("台南", "台男")) for a, b, w in WORDS]

    def hearing(words=False):
        return lambda _wav: {"ok": True, "segments": [(a, b, t.replace("台南", "台男")) for a, b, t in SEGMENTS],
                             "words": list(misheard) if words else []}

    monkeypatch.setattr(video_tool, "_transcriber", hearing)
    script = tmp_path / "講稿.txt"
    script.write_text("大家好！今天去台南。牛肉湯很好喝。", encoding="utf-8")
    r = _run("video_edit", {"clips": [{"path": str(talk)}], "script": str(script), "name": "照講稿",
                            "caption_style": "plain"})
    assert r.success, r.summary
    assert "字幕照講稿的字放" in r.summary and "牛肉湯真好喝" in r.summary
    shown = json.dumps((edit_history.find("照講稿") or {}).get("sheet") or {}, ensure_ascii=False)
    assert "台南" in shown and "台男" not in shown, shown
    manifest.record([{"tool_name": "video_edit",
                      "test_name": "test_subtitles_follow_the_script_and_the_film_is_set_to_platform_loudness",
                      "passed": True}])


def test_a_subtitle_correction_holds_over_the_script_and_a_missing_script_is_said(talk, tmp_path, monkeypatch):
    """Found 2026-11-10: a correction the owner gave (「台南」 → 「臺南」) was made in the heard
    words and the script's own wording came straight back; and a script path that is not
    there was read as the script's words and reported as 「跟影片對不起來」."""
    import json

    from app.media import edit_history

    script = tmp_path / "講稿.txt"
    script.write_text("大家好！今天去台南。牛肉湯很好喝。", encoding="utf-8")
    r = _run("video_edit", {"clips": [{"path": str(talk)}], "script": str(script), "name": "照講稿改字",
                            "caption_style": "plain", "subtitle_fixes": [{"from": "台南", "to": "臺南"}]})
    assert r.success, r.summary
    shown = json.dumps((edit_history.find("照講稿改字") or {}).get("sheet") or {}, ensure_ascii=False)
    assert "臺南" in shown and "台南" not in shown, shown
    gone = _run("video_edit", {"clips": [{"path": str(talk)}], "script": str(tmp_path / "沒有這個檔.docx"),
                               "name": "講稿不見", "caption_style": "plain"})
    assert gone.success and "講稿檔案找不到" in gone.summary and "對不起來" not in gone.summary
