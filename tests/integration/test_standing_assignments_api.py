"""Phase 1 standing assignments through the real server and the real executor: the page,
its API, a server restarted in between (a new app on the same data folder), and the
social_assignment tool with its confirmation. Mock platforms only; no AI call."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient

from app.agent import executor
from app.assignments import engine
from app.tools import manifest

SAY = "幫我經營 FB 粉專「楊梅好房」，每天早上九點發一篇看屋小技巧，給想在楊梅買房的人看，語氣親切，不要提政治"


def _at(hour, minute=0):
    return (engine.now_local().replace(hour=hour, minute=minute, second=0, microsecond=0)).isoformat()


def test_the_page_and_api_carry_an_assignment_through_a_restart():
    from app.assignments import store
    from app.main import create_app

    with TestClient(create_app()) as client:
        assert "小言 長期任務" in client.get("/assignments").text
        made = client.post("/api/assignments/say", json={"text": SAY}).json()
        assert made["ok"] and "楊梅好房" in made["message"]
        aid = made["assignment"]["id"]
        store.update(aid, created_at=0, resumed_at=0)
        ov = client.post("/api/assignments/tick", json={"at": _at(8, 10)}).json()["overview"]
        draft = ov["assignments"][0]["drafts"][0]
        assert draft["status"] == "needs_approval"
    # A restart: a new server process on the same data folder.
    with TestClient(create_app()) as client:
        ov = client.get("/api/assignments").json()
        a = ov["assignments"][0]
        assert a["title"] == "楊梅好房" and a["drafts"][0]["id"] == draft["id"]
        assert client.post(f"/api/assignments/drafts/{draft['id']}/approve", json={"text": "早安，聊聊採光。"}).json()["ok"]
        ov = client.post("/api/assignments/tick", json={"at": _at(9, 1)}).json()["overview"]
        assert ov["feed"][0]["text"] == "早安，聊聊採光。"
        assert ov["assignments"][0]["drafts"][0]["status"] == "published"
        # Same time again: nothing more goes out.
        ov = client.post("/api/assignments/tick", json={"at": _at(9, 5)}).json()["overview"]
        assert len(ov["feed"]) == 1
        # Misbehaving platform from the page: restricted pauses the account and the assignment.
        client.post(f"/api/assignments/{aid}/approve", json={})
        client.post("/api/assignments/platforms/facebook/condition", json={"condition": "restricted"})
        tomorrow = (engine.now_local().replace(hour=9, minute=1, second=0, microsecond=0) + timedelta(days=1)).isoformat()
        ov = client.post("/api/assignments/tick", json={"at": tomorrow}).json()["overview"]
        assert ov["assignments"][0]["status"] == "paused" and ov["platforms"]["facebook"]["paused"]
        assert len(ov["feed"]) == 1


def test_the_tool_creates_pauses_and_asks_before_stopping():
    from app.assignments import store

    made = executor.run_tool("social_assignment", {"command": SAY})
    assert made.success and made.verified, made.error_message
    aid = made.data["assignment_id"]
    paused = executor.run_tool("social_assignment", {"command": "暫停楊梅好房"})
    assert paused.success and store.get(aid)["status"] == "paused"
    asked = executor.run_tool("social_assignment", {"command": "永久停止楊梅好房"})
    assert asked.needs_confirmation and store.get(aid)["status"] == "paused"
    stopped = executor.run_tool("social_assignment", {"command": "永久停止楊梅好房"}, confirmed=True)
    assert stopped.success and store.get(aid)["status"] == "stopped"
    manifest.record([{"tool_name": "social_assignment", "test_name": "test_the_tool_creates_pauses_and_asks_before_stopping",
                      "passed": True}])
