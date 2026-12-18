from __future__ import annotations

import pytest

from app.interfaces.input import voice_input
from app.voice import wakeword
from app.voice.wakeword import transcript_detector as wd

pytestmark = pytest.mark.usefixtures("friday_owner")


def test_wake_word_triggers_and_strips():
    r = wd.detect("小言，幫我整理資料")
    assert r["triggered"] and r["command"] == "幫我整理資料"


def test_wake_word_with_filler():
    assert wd.detect("嘿 小言 打開瀏覽器")["command"] == "打開瀏覽器"


def test_bare_wake_word_has_empty_command():
    r = wd.detect("小言")
    assert r["triggered"] and r["command"] == ""


def test_no_wake_word():
    r = wd.detect("幫我整理資料")
    assert r["triggered"] is False
    assert wd.strip_wake_word("幫我整理資料") == "幫我整理資料"


def test_dynamic_wake_word_does_not_keep_xiaoyan(monkeypatch):
    from app.db import database

    settings = {"assistant_nickname": "Friday",
                # this owner taught how the recogniser writes their name
                "assistant_name_pronunciations": {"friday": ["Fly Day"]}}
    monkeypatch.setattr(database, "get_setting", lambda k, d=None: settings.get(k, d or ""))
    assert wd.detect("Friday 幫我整理資料")["command"] == "幫我整理資料"
    assert wd.detect("Fly Day 幫我整理資料")["command"] == "幫我整理資料"
    assert wd.detect("小言 幫我整理資料")["triggered"] is False


def test_explicit_wake_words_override_default():
    assert wd.detect("小美 幫我整理資料", wake_words=["小美"])["command"] == "幫我整理資料"
    assert wd.detect("小言 幫我整理資料", wake_words=["小美"])["triggered"] is False


def test_wakeword_capabilities_honest_about_acoustic():
    cap = wakeword.default_detector().capabilities()
    assert cap["available"] is True
    assert cap["mode"] == "transcript_level"
    assert cap["background_acoustic"] is False


def test_transcribe_audio_honest_when_no_backend(monkeypatch):
    monkeypatch.setattr("app.security.keystore.get_api_key", lambda p: None)
    res = voice_input.transcribe_audio(b"abc")
    assert res["ok"] is False and res["reason"] == "no_stt_backend"


def test_route_interrupt_bypasses_wakeword():
    r = voice_input.route_utterance("停", conversation_id="c1", needs_wakeword=True)
    assert r["route"] == "interrupt"


def test_route_requires_wakeword_when_gated():
    r = voice_input.route_utterance("幫我整理資料", conversation_id="c1", needs_wakeword=True)
    assert r["route"] == "needs_wakeword"


def test_route_command_with_wakeword():
    r = voice_input.route_utterance("小言 幫我整理資料", conversation_id="c1", needs_wakeword=True)
    assert r["route"] == "command" and r["command"] == "幫我整理資料"


def test_route_uses_configured_wakeword(monkeypatch):
    from app.db import database

    monkeypatch.setattr(database, "get_setting",
                        lambda k, d=None: "小美" if k == "assistant_nickname" else (d or ""))
    r = voice_input.route_utterance("小言 幫我整理資料", conversation_id="c1", needs_wakeword=True)
    assert r["route"] == "needs_wakeword"
    assert "小美" in r["message"]
    r = voice_input.route_utterance("小美 幫我整理資料", conversation_id="c1", needs_wakeword=True)
    assert r["route"] == "command" and r["command"] == "幫我整理資料"


def test_route_command_in_open_window_without_wakeword():
    r = voice_input.route_utterance("接著幫我轉成 PDF", conversation_id="c1", needs_wakeword=False)
    assert r["route"] == "command" and r["command"] == "接著幫我轉成 PDF"


def test_route_empty_transcript():
    assert voice_input.route_utterance("", conversation_id="c1")["route"] == "empty"


def test_stt_status_includes_wakeword(monkeypatch):
    monkeypatch.setattr("app.security.keystore.get_api_key", lambda p: None)
    st = voice_input.stt_status()
    assert "wakeword" in st and st["wakeword"]["available"] is True
    assert st["server_stt_enabled"] is False
