"""Phase 3 M8-A through the real server: the page shows the editor section, the mode is
the rules by default, the simulated editor is labelled and applies nothing by comparing,
real AI cannot be chosen while the budget is off, and a restart keeps the editor's
reading. Fictional material, no network, no model, nothing published."""

from __future__ import annotations

import time
from datetime import date

from fastapi.testclient import TestClient

from app.assignments import store
from app.runtime import ai_budget
from tests import m8_fixture as fx


def test_the_editor_through_the_page_api_and_a_restart():
    from app.main import create_app

    with TestClient(create_app()) as client:
        r = client.post("/api/assignments/say",
                        json={"text": "幫我經營 FB 粉專「示範省電」，每天早上九點分享居家節能、電費小知識，給一般家庭看"}).json()
        aid = r["assignment"]["id"]
        store.update(aid, spec={"research": fx.research_spec()})
        fx.install(store.get(aid), date.today(), retrieved_at=time.time())
        assert "規則判斷 vs AI 輔助判斷" in client.get("/assignments").text
        ed = client.get("/api/assignments").json()["assignments"][0]["editor"]
        assert ed["mode"] == "rules" and "result" not in ed

        refused = client.post(f"/api/assignments/{aid}/editor/mode", json={"mode": "ai"})
        assert refused.status_code == 400 and "預算是 0" in refused.json()["detail"]

        r = client.post(f"/api/assignments/{aid}/editor/mode", json={"mode": "simulated_ai"}).json()
        ed = r["overview"]["assignments"][0]["editor"]
        assert ed["simulated"] and "不是真的模型" in ed["label"] and ed["ok"]
        assert any(len(ev["refs"]) == 3 for ev in ed["result"]["events"])          # three headlines, one event
        assert ed["result"]["injection_seen"] and ed["compare"]["rows"]
        assert ed["worst_case"]["output_cap"] and ed["worst_case"]["input_tokens"] > 0
        assert ai_budget.spent() == {"today": 0.0, "month": 0.0}
        at = ed["at"]

    with TestClient(create_app()) as client:
        ed = client.get("/api/assignments").json()["assignments"][0]["editor"]
        assert ed["mode"] == "simulated_ai" and ed["at"] == at                  # kept, not asked again
        r = client.post(f"/api/assignments/{aid}/editor/mode", json={"mode": "rules"}).json()
        assert r["overview"]["assignments"][0]["editor"]["mode"] == "rules"
