from __future__ import annotations

from app.orb import live_stt


def test_live_input_transcriber_is_optional_without_key(monkeypatch):
    monkeypatch.setattr(live_stt.live_voice, "available", lambda: False)
    client = live_stt.LiveInputTranscriber()
    assert client.enabled is False
    assert client.start() is False


def test_live_result_never_leaks_previous_utterance(monkeypatch):
    monkeypatch.setattr(live_stt.live_voice, "available", lambda: True)
    client = live_stt.LiveInputTranscriber()
    first = client.begin()
    with client._lock:
        client._text = "幫我開啟 LINE"
        client._text_event.set()
    assert client.result(first, timeout=0)["text"] == "幫我開啟 LINE"
    second = client.begin()
    assert second != first
    assert client.result(second, timeout=0)["text"] == ""


def test_live_transcript_revision_replaces_incomplete_prefix():
    assert live_stt._merge_transcript("梅的天氣", "楊梅的天氣") == "楊梅的天氣"
    assert live_stt._merge_transcript("幫我查", "楊梅天氣") == "幫我查楊梅天氣"
    assert live_stt._merge_transcript("幫我查楊梅", "楊梅的天氣") == "幫我查楊梅的天氣"
