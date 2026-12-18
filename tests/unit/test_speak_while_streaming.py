"""Speaking starts on the first sentence instead of after a silent pause.

The server has always emitted `speaking_preview` once the terminal gates pass, and
recorded it on the response. The frontend never listened to that event, so every
spoken reply waited for the whole turn to finish — built on one side, dead on the
other. Connecting it is only safe if what was already said is not said twice and
the rest is not dropped, which is what `continuation_from` decides.
"""

from __future__ import annotations

from pathlib import Path

from app.agent import read_aloud

APP_JS = Path("app/static/app.js")
ROUTER = Path("app/agent/router.py")
LOOP = Path("app/agent/loop.py")


def test_the_opening_line_is_not_read_twice():
    full = "今天桃園晴。氣溫 28 度。晚上轉涼。"
    assert read_aloud.continuation_from(full, "今天桃園晴。") == "氣溫 28 度。晚上轉涼。"


def test_punctuation_changed_by_the_formatter_still_matches():
    """The streamed sentence and the formatted one differ in punctuation, so a plain
    startswith() would miss and the opening would be spoken a second time."""
    assert read_aloud.continuation_from("今天桃園晴，氣溫 28 度。", "今天桃園晴") == "氣溫 28 度。"


def test_a_superseded_preview_does_not_silence_the_real_reply():
    """If the turn went a different way after the preview went out, the reply must
    still be spoken in full rather than sliced against text that no longer matches."""
    assert read_aloud.continuation_from("完全不同的回覆。第二句。", "我先查一下") == "完全不同的回覆。第二句。"


def test_nothing_is_left_when_the_preview_covered_it_all():
    assert read_aloud.continuation_from("今天桃園晴。", "今天桃園晴。") == ""


def test_no_preview_means_speak_everything():
    assert read_aloud.continuation_from("今天桃園晴。", "") == "今天桃園晴。"


def test_the_loop_records_what_it_spoke_early():
    source = LOOP.read_text(encoding="utf-8")
    assert 'ctx["spoken_preview"] = spoken_preview' in source


def test_the_router_tells_the_client_what_is_left_to_say():
    source = ROUTER.read_text(encoding="utf-8")
    assert '_plan["continuation_text"] = _ra.continuation_from(' in source


def test_the_frontend_listens_to_the_preview_event():
    """This is the whole bug: the event was sent and nobody was listening."""
    source = APP_JS.read_text(encoding="utf-8")
    assert 'ev.event === "speaking_preview"' in source
    assert "voice.previewSpoken = ev.data.text" in source


def test_the_continuation_does_not_cut_off_what_is_still_playing():
    """speakReply starts with stopSpeaking(), so the continuation had to skip it —
    otherwise finishing the reply would chop off its own opening."""
    source = APP_JS.read_text(encoding="utf-8")
    assert "if (!continuation) stopSpeaking();" in source


def test_the_continuation_waits_for_the_preview_stream():
    """Both speaks push clauses into one queue; overlapping them plays out of order."""
    source = APP_JS.read_text(encoding="utf-8")
    assert "if (previous) { try { await previous; } catch (_) {} }" in source
    assert "if (voice.gen !== genAtCall) return;" in source


def test_a_barge_in_during_the_wait_stops_the_continuation():
    source = APP_JS.read_text(encoding="utf-8")
    index = source.index("const genAtCall = voice.gen;")
    assert "voice.gen !== genAtCall" in source[index:index + 400]


def test_a_chinese_sentence_ends_without_a_following_space():
    """The real reason speech never started early. The rule required whitespace or
    end-of-string after the mark; Chinese puts nothing after 。 so mid-stream it could
    only match once the whole reply had arrived. Captured from a live turn: the first
    sentence was complete at 25 characters and the reply ran to 48."""
    partial = "BOSS，今天是星期五晚上，外面天氣還算舒適。忙了一整週，現在"
    assert read_aloud.first_sentence(partial) == "BOSS，今天是星期五晚上，外面天氣還算舒適。"


def test_an_incomplete_sentence_is_not_spoken_yet():
    assert read_aloud.first_sentence("BOSS，") == ""
    assert read_aloud.first_sentence("好的") == ""


def test_a_decimal_point_is_not_the_end_of_a_thought():
    """ASCII . ! ? still need whitespace or the end after them, or 「3.5」 would be
    read out as a finished sentence."""
    assert read_aloud.first_sentence("It costs 3.5 dollars. Next.") == "It costs 3.5 dollars."


def test_both_preview_sites_share_one_sentence_rule():
    """There were two regexes for 「where does a sentence end」 and they disagreed —
    which is how one of them could be wrong for Chinese without the other showing it."""
    source = LOOP.read_text(encoding="utf-8")
    assert source.count("_read_aloud.first_sentence(") == 2
    assert "[。！？!?])(?:" not in source


def test_the_preview_is_cleaned_the_same_way_the_final_speech_is():
    """Found by review. The preview is the model's RAW text and still carries markdown;
    the text it is later compared against has been through the formatter. So
    「**結果**：今天桃園晴。」 did not match 「結果：今天桃園晴。」 and the opening was
    read out twice — after being read as 「星號星號結果」 the first time."""
    preview = read_aloud.first_sentence("**結果**：今天桃園晴。氣溫 28 度。")
    assert preview == "結果：今天桃園晴。"
    assert read_aloud.continuation_from("結果：今天桃園晴。氣溫 28 度。", preview) == "氣溫 28 度。"


def test_the_fallback_players_report_when_playback_ends():
    """Found by review. voice.inflight resolved when the FETCH finished, not when the
    audio finished. The streaming path is safe because clauses go through one ordered
    queue, but the fallbacks have no queue: the continuation would overwrite voice.audio
    and play on top of the opening, and the browser-speech fallback starts with
    speechSynthesis.cancel(), which would cut the opening off mid-word."""
    source = APP_JS.read_text(encoding="utf-8")
    assert "return playClipBlob(await r.blob());" in source
    assert "return speakReplyBrowser(text);" in source
    assert "u.onerror = finish;" in source, "a cancelled utterance must not hang the wait"


def test_the_frontend_script_actually_parses():
    """Nothing checked this. A typo in app.js left every Python test green while the
    whole UI failed to load in the browser."""
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        import pytest

        pytest.skip("node not available on this machine")
    for script in ("app/static/app.js", "app/static/render_util.js"):
        done = subprocess.run([node, "--check", script], capture_output=True, text=True)
        assert done.returncode == 0, f"{script}: {done.stderr}"


def test_the_listener_guard_is_not_satisfied_by_a_mention():
    """Found by review. Checking that the event name appears somewhere would pass on
    a comment or a status table while the payload still went unread."""
    guard = Path("scripts/architecture_health_check.py").read_text(encoding="utf-8")
    assert 'if "ev.data" in window or ".data" in window:' in guard
