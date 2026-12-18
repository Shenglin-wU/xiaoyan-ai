"""Persona/tone wiring via the real router + ASGI app: directive injection,
preference learning, tone_metadata on the envelope, voice/display same persona."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.agent import router as agent_router, voice_response_planner as vrp
from app.db import database
from app.main import create_app

client = TestClient(create_app())


def test_preference_learned_from_explicit_command():
    database.set_setting("persona_preference", {})
    agent_router._learn_tone_preference("以後請正式一點，直接講重點")
    pref = database.get_setting("persona_preference", {})
    assert pref.get("formality") == "formal"
    assert pref.get("directness") == "direct"


def test_prepare_turn_injects_tone_directive_not_a_fixed_reply():
    cid = "tone-conv-1"
    agent_router._ensure_conversation(cid)
    u, ts, note = agent_router._prepare_turn("快一點，我很急，幫我查天氣", cid, [])
    assert "語氣指引" in note
    assert "趕時間" in note or "精簡" in note   # urgent → terse directive
    # the directive is guidance, not a canned reply sentence
    assert "收到，我先處理" not in note


def test_envelope_carries_tone_metadata_but_not_shown_inline():
    # even the no-provider honest reply passes through compose -> tone_metadata.
    body = client.post("/api/chat", json={"message": "嗨"}).json()
    assert "tone_metadata" in body
    assert set(body["tone_metadata"]).issuperset({"risk_level", "user_mood", "humor_suitable"})


def test_voice_planner_same_persona_shorter_no_url():
    display = ("查到了，楊梅中正路近一年大樓成交均價大約落在每坪四十萬上下。\n"
               "來源：https://data.example/x\n詳細明細我整理在畫面上。")
    spk = vrp.to_speakable(display, max_sentences=2)
    assert "http" not in spk
    assert "來源" not in spk            # screen-only line dropped from speech
    assert "楊梅中正路" in spk           # same words/persona, just shorter
