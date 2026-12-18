"""Web voice skipped the acceptance decision the native path has always used.

The browser did its own wake-word handling and then sent every heard sentence
straight to /api/chat, using the confidence score only for interrupts. So the
canonical decision - which turns a half-heard 「幫我把…」 into needs_confirmation
rather than an instruction - never ran for web voice at all. The safety layer would
still confirm the dangerous part, but a partial dangerous sentence should not be
acted on; it should be repeated back.

The fix exposes that ONE decision over HTTP. It deliberately does not add a gate in
the voice API: architecture_health_check forbids a second acceptance gate there, and
it was right to - the first version of this fix called should_auto_submit in the API
and was caught by that rule.
"""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.voice import transcript_filter

client = TestClient(app)


def _route(transcript: str, confidence: float = 0.9) -> dict:
    r = client.post("/api/voice/route",
                    json={"transcript": transcript, "confidence": confidence,
                          "conversation_id": "c-voice", "needs_wakeword": False})
    assert r.status_code == 200
    return r.json()


def test_a_sentence_that_stops_before_its_object():
    # 幫我把 is how most of these start in Chinese and it was not in the prefix list.
    assert transcript_filter.high_risk_incomplete("幫我把") is True
    assert transcript_filter.high_risk_incomplete("幫我把那個") is True
    routed = _route("幫我把那個")
    assert routed["route"] == "needs_confirmation"
    assert routed["reason"] == "high_risk_incomplete"


def test_a_complete_instruction_still_goes_through():
    # Only truncations match: at most two characters after the prefix.
    assert transcript_filter.high_risk_incomplete("幫我把報表整理好") is False
    assert transcript_filter.high_risk_incomplete("幫我寄信給客戶王先生") is False
    assert transcript_filter.high_risk_incomplete("幫我轉成PDF") is False
    assert _route("明天早上九點提醒我看謄本")["route"] == "command"


def test_it_does_not_act_on_what_it_barely_heard():
    assert _route("嗯嗯嗯", confidence=0.2)["route"] == "rejected_transcript"
    assert _route("")["route"] == "empty"


def test_the_browser_asks_before_it_acts():
    js = Path("app/static/app.js").read_text(encoding="utf-8")
    # Both submitting paths — awake free speech, and wake-word plus command.
    assert js.count("voiceSafeToSubmit(") == 3   # one definition, two call sites
    assert "/api/voice/route" in js
    # A broken check must not leave the user unable to speak.
    assert "catch (_) { return true; }" in js


def test_the_decision_lives_in_one_place():
    """One acceptance decision, server-side; neither the browser nor the voice API
    holds a second one. The health check enforces the API half."""
    js = Path("app/static/app.js").read_text(encoding="utf-8")
    for word in ("幫我刪", "幫我付", "幫我發"):
        assert word not in js, word
    api = Path("app/api/voice.py").read_text(encoding="utf-8")
    assert "should_auto_submit(" not in api
    assert "transcript_filter.assess(" not in api
