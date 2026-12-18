"""The installed copy's voice records (read 2026-11-11) held fourteen 「tts_start_timeout」
failures in one day. Each sat beside a barge-in in the orb's log: the owner talked over a
reply that was queued, it was stopped before it began, and eight seconds later the timer
wrote down that speech had failed to start. A reply that was stopped did not fail."""

from __future__ import annotations

import pytest

from app.orb import app as orb_app
from app.orb import voice_native as V
from app.orb import voice_out
from app.voice import latency_metrics


class _Timer:
    """Holds the timeout instead of waiting eight seconds for it."""

    made: list = []

    def __init__(self, seconds, fn):
        self.fn = fn
        _Timer.made.append(self)

    def start(self):
        pass


@pytest.fixture()
def recorded(monkeypatch):
    rows = []
    _Timer.made = []
    monkeypatch.setattr(latency_metrics, "record_response", lambda **kw: rows.append(kw))
    monkeypatch.setattr(V.threading, "Timer", _Timer)
    monkeypatch.setattr(voice_out, "speak", lambda text, on_started=None, **kw: True)
    return rows


def test_a_reply_that_never_began_is_a_late_start(recorded):
    assert V._speak_status_with_latency("好的")
    _Timer.made[-1].fn()
    assert [r.get("reason") for r in recorded] == ["tts_start_timeout"]


def test_a_reply_stopped_before_it_began_is_not_a_failure(recorded, monkeypatch):
    monkeypatch.setattr(voice_out, "_drop_chain", lambda: None)
    monkeypatch.setattr(voice_out, "_mark_playback_ended", lambda **kw: None)
    assert V._speak_status_with_latency("好的")
    voice_out.stop()                                   # the owner talked over it
    _Timer.made[-1].fn()
    assert recorded == []


def test_the_orbs_own_replies_follow_the_same_rule(recorded, monkeypatch):
    monkeypatch.setattr(orb_app.threading, "Timer", _Timer)
    monkeypatch.setattr(orb_app._TTS_SCHEDULER, "speak_once", lambda *a, **k: True)
    monkeypatch.setattr(voice_out, "_drop_chain", lambda: None)
    monkeypatch.setattr(voice_out, "_mark_playback_ended", lambda **kw: None)
    orb_app._speak_with_latency("這是回覆", capture_mode="physical_mic")
    voice_out.stop()
    _Timer.made[-1].fn()
    assert recorded == []
    orb_app._speak_with_latency("這是另一則回覆", capture_mode="physical_mic")
    _Timer.made[-1].fn()
    assert [r.get("reason") for r in recorded] == ["tts_start_timeout"]
