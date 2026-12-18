"""Live /api/chat + /api/tasks path tests via the real ASGI app (TestClient).

No LLM key is needed: these assert the deterministic router/understanding/
composer/formatter + task-control wiring on the real HTTP surface — location
disambiguation through the real stack, the honest no-provider envelope (no
forbidden phrases), and the stop/status endpoints (§6).
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.agent import cancellation, router as agent_router
from app.main import create_app

client = TestClient(create_app())


def test_chat_without_key_is_honest_and_has_no_forbidden_phrases():
    r = client.post("/api/chat", json={"message": "嗨"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    text = (body.get("friendly_message", "") + body.get("display_text", ""))
    for bad in ("換個說法", "步數上限", "我會繼續處理", "請我接續完成"):
        assert bad not in text


def test_location_disambiguation_through_prepare_turn():
    # The real router turn-prep must inherit 桃園/楊梅 from prior task state, never 台北.
    cid = "loc-conv-1"
    agent_router._ensure_conversation(cid)
    # seed prior task state with the 楊梅 address
    from app.db import database
    database.save_task_state(cid, {"task_id": "t1", "conversation_id": cid,
                                   "goal": "查實價登錄",
                                   "entities": {"city": "桃園市", "district": "楊梅區",
                                                "road": "中正路"}})
    u, ts, note = agent_router._prepare_turn("幫我查中正路大樓均價", cid, [])
    ents = u["entities"]
    assert ents.get("city") == "桃園市"
    assert "台北" not in (ents.get("location_text") or "")
    assert u["clarification_required"] is False


def test_task_status_unknown_and_cancel_running():
    # Unknown task: honest not-found.
    s = client.get("/api/tasks/no-such-task/status").json()
    assert s["ok"] is True and s["found"] is False

    # A running task can be cancelled via the endpoint (§6).
    cancellation.start("api-task-1")
    c = client.post("/api/tasks/api-task-1/cancel").json()
    assert c["found"] is True and c["state"] == cancellation.CANCELLING
    s2 = client.get("/api/tasks/api-task-1/status").json()
    assert s2["state"] == cancellation.CANCELLING


def test_interrupt_cancel_message_when_task_running():
    # A 停 utterance while a task is in flight returns an honest cancel reply.
    cid = "interrupt-conv-1"
    agent_router._ensure_conversation(cid)
    cancellation.start(cid)
    body = client.post("/api/chat", json={"message": "停", "conversation_id": cid}).json()
    assert body["status"] == "已取消"
    assert "停" in body["friendly_message"]
    assert "換個說法" not in body["friendly_message"]


def test_interrupt_endpoint_stop_and_abort_publish():
    # The dedicated high-priority interrupt endpoint (§1) — used by the frontend
    # to stop a running task on a SEPARATE connection (not queued behind it).
    cid = "interrupt-ep-1"
    cancellation.start(cid)
    r = client.post(f"/api/tasks/{cid}/interrupt", json={"text": "停"}).json()
    assert r["handled"] and r["type"] == "cancel"
    assert cancellation.is_cancelled(cid) is True

    cid2 = "interrupt-ep-2"
    cancellation.start(cid2)
    r2 = client.post(f"/api/tasks/{cid2}/interrupt", json={"text": "先不要發"}).json()
    assert r2["type"] == "abort_publish"
    assert client.get(f"/api/tasks/{cid2}/status").json()["publish_revoked"] is True


def test_interrupt_endpoint_correction_needs_followup():
    cid = "interrupt-ep-3"
    cancellation.start(cid)
    r = client.post(f"/api/tasks/{cid}/interrupt",
                    json={"text": "是楊梅，不是台北"}).json()
    assert r["type"] == "correct" and r["needs_followup_turn"] is True


def test_voice_new_task_takes_priority_over_running_task():
    cid = "interrupt-voice-takeover-1"
    cancellation.start(cid)

    r = client.post(
        f"/api/tasks/{cid}/interrupt",
        json={
            "text": "幫我打開記事本",
            "modality": "voice",
            "confidence": 0.91,
        },
    ).json()

    assert r["handled"] is True
    assert r["type"] == "new_task"
    assert r["needs_followup_turn"] is True
    assert cancellation.is_cancelled(cid) is True


def test_voice_capabilities_and_interrupt():
    cap = client.get("/api/voice/capabilities").json()
    assert cap["ok"] is True
    assert isinstance(cap["server_stt_available"], bool)
    assert cap["server_stt_enabled"] == cap["server_stt_available"]
    assert cap["decision_owner"] == "app.voice.acceptance.VoiceDecision"
    assert isinstance(cap["providers"], list)

    cid = "voice-conv-1"
    cancellation.start(cid)
    r = client.post("/api/voice/interrupt",
                    json={"transcript": "停", "conversation_id": cid, "confidence": 0.9}).json()
    assert r["handled"] and r["type"] == "cancel"
    assert cancellation.is_cancelled(cid) is True

    # An empty transcript is never faked into an interrupt.
    r2 = client.post("/api/voice/interrupt",
                     json={"transcript": "", "conversation_id": cid}).json()
    assert r2["is_interrupt"] is False


def test_stream_path_handles_interrupt_immediately():
    # /api/chat/stream must honour a 停 on the stream path too (§1) — emit a
    # cancelled frame + result without waiting for any task to finish.
    import json
    cid = "stream-interrupt-1"
    agent_router._ensure_conversation(cid)
    cancellation.start(cid)
    frames = list(agent_router.handle_chat_stream("停", cid))
    events = []
    for f in frames:
        line = next((l for l in f.split("\n") if l.startswith("data: ")), None)
        if line:
            events.append(json.loads(line[6:]))
    kinds = [e.get("event") for e in events]
    assert "cancelled" in kinds
    result_frame = next(e for e in events if e.get("event") == "result")
    assert result_frame["result"]["status"] == "已取消"
    assert "我會繼續處理" not in result_frame["result"]["friendly_message"]
    assert cancellation.is_cancelled(cid) is True


def test_resume_message_preserves_goal_without_publish_auth():
    cid = "resume-conv-1"
    agent_router._ensure_conversation(cid)
    from app.db import database
    database.save_task_state(cid, {"task_id": "r1", "conversation_id": cid,
                                   "goal": "查桃園市楊梅區中正路大樓均價",
                                   "status": "publish_cancelled",
                                   "entities": {"city": "桃園市"}})
    msg = agent_router._resume_message(cid)
    assert msg and "查桃園市楊梅區中正路大樓均價" in msg
    # The resume instruction must NOT carry a publish authorization (§9).
    assert "發出去" not in msg.replace("除非我再次明確說『發出去／發布』", "")
