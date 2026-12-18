"""Phase 3, M7 through the real server: the page shows the results section, the owner's
numbers are kept (a duplicate is not), fictional demo numbers are asked first and
labelled, steering can be switched off, the week is planned again from the results, and
everything is still there after a restart (a new app, and a separate Python process, on
the same data folder). Mock platform, no network, no AI."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app import paths
from app.assignments import engine, store

ROOT = Path(__file__).resolve().parents[2]
PILLARS = [{"name": "居家節能", "keywords": []}, {"name": "電費小知識", "keywords": []},
           {"name": "天氣與生活", "keywords": []}]


def _published(aid: int, pillar: str, day: int) -> str:
    slot = engine.now_local() - timedelta(days=20 - day)
    d = {"id": uuid.uuid4().hex[:12], "assignment_id": aid, "slot": slot.replace(hour=9, minute=0, second=0, microsecond=0).isoformat(),
         "status": engine.DONE, "platform": "facebook", "post_id": uuid.uuid4().hex[:8], "media": [], "text": pillar,
         "plan": {"topic": pillar, "angle": "實用小技巧", "subject": f"{pillar}（實用小技巧）",
                  "calendar": {"kind": "evergreen", "pillar": pillar, "category": f"{pillar}|常青"}}}
    store.save_draft(d)
    return d["id"]


def test_results_through_the_page_api_and_a_restart():
    from app.main import create_app
    from app.research.desk import sources

    with TestClient(create_app()) as client:
        r = client.post("/api/assignments/say",
                        json={"text": "幫我經營 FB 粉專「示範省電」，每天早上九點分享居家節能，給一般家庭看"}).json()
        aid = r["assignment"]["id"]
        store.update(aid, spec={"research": sources.normalise({"enabled": True, "pillars": PILLARS, "sources": []})})
        page = client.get("/assignments").text
        assert "成效與策略" in page and "虛構示範數字" in page
        ids = [_published(aid, p, i) for i, p in enumerate(["居家節能", "天氣與生活", "電費小知識"] * 3)]
        ov = client.get("/api/assignments").json()
        perf = ov["assignments"][0]["performance"]
        assert perf["published"] == 9 and perf["with_data"] == 0 and perf["suggestions"][0]["kind"] == "wait"

        # The owner's own numbers: kept, labelled, a duplicate not counted twice.
        body = {"draft_id": ids[0], "metrics": {"likes": "72", "comments": 11, "shares": 7, "views": "1,500"}}
        r = client.post(f"/api/assignments/{aid}/performance/record", json=body).json()
        assert r["ok"] and "你輸入" in r["message"]
        r = client.post(f"/api/assignments/{aid}/performance/record", json=body).json()
        assert "沒有重複計算" in r["message"]
        bad = client.post(f"/api/assignments/{aid}/performance/record", json={"draft_id": ids[1], "metrics": {"likes": -1}})
        assert bad.status_code == 400 and "負數" in bad.json()["detail"]
        nope = client.post(f"/api/assignments/{aid}/performance/record",
                           json={"draft_id": ids[1], "metrics": {"likes": 1}, "observed_at": "not a time"})
        assert nope.status_code == 400

        # Fictional demo numbers are asked first, then labelled 模擬.
        r = client.post(f"/api/assignments/{aid}/performance/simulate", json={}).json()
        assert r["needs_confirm"] and "虛構" in r["message"]
        r = client.post(f"/api/assignments/{aid}/performance/simulate", json={"confirm": True}).json()
        perf = r["overview"]["assignments"][0]["performance"]
        assert perf["sources"]["simulated"] == 8 and perf["sources"]["manual"] == 1 and perf["active"]
        assert perf["simulated_in_use"] and perf["calendar_effect"]["rows"]
        manual = next(p for p in perf["posts"] if p["item"] == ids[0])
        assert manual["source"] == "manual" and "收藏" in manual["missing"]

        # Steering can be switched off; the analysis is still shown.
        r = client.post(f"/api/assignments/{aid}/performance/settings", json={"adjust": False}).json()
        perf = r["overview"]["assignments"][0]["performance"]
        assert perf["active"] is False and perf["adjust_on"] is False and perf["groups"]["pillar"]
        version = perf["version"]

    # A restart: a new app on the same data folder.
    with TestClient(create_app()) as client:
        perf = client.get("/api/assignments").json()["assignments"][0]["performance"]
        assert perf["with_data"] == 9 and perf["version"] == version and perf["adjust_on"] is False
        r = client.post(f"/api/assignments/{aid}/performance/forget-simulated", json={}).json()
        perf = r["overview"]["assignments"][0]["performance"]
        assert perf["sources"]["simulated"] == 0 and perf["sources"]["manual"] == 1

    # And a separate Python process reads the same numbers from disk.
    probe = (f"import json,sys;sys.path.insert(0,r'{ROOT}');sys.stdout.reconfigure(encoding='utf-8');"
             f"from app.assignments import store;from app.social import performance;"
             f"v=performance.view(store.get({aid}));print(json.dumps({{'with_data':v['with_data'],'manual':v['sources']['manual']}}))")
    env = {**os.environ, "XIAOYAN_DATA_ROOT": str(paths.DATA_ROOT)}
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)
    assert out.returncode == 0, out.stderr[-500:]
    assert json.loads(out.stdout.strip().splitlines()[-1]) == {"with_data": 1, "manual": 1}
