"""Phase 2 through the real server: the budget settings (real AI asked before it is
switched on, refused without limits), feedback and avoided topics, a rewrite, the media
preview limited to approved folders, the seven-day fast-forward - and the seven-day
simulation script, whose days 4-7 run in a NEW process on the same data folder.
Mock platforms and a local model stand-in only: no network request, nothing spent."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from app.assignments import engine, store

ROOT = Path(__file__).resolve().parents[2]
SAY = "幫我經營 IG「生活小事」，每天晚上七點分享社區生活、週末散步，給住在附近的人看，語氣溫暖"


def _at(hour, minute=0, days=0):
    from datetime import timedelta

    return (engine.now_local().replace(hour=hour, minute=minute, second=0, microsecond=0) + timedelta(days=days)).isoformat()


def test_the_page_runs_planning_budget_memory_and_media(tmp_path, real_media):
    from app.main import create_app

    real_media(tmp_path / "社區生活_公園.jpg")
    real_media(tmp_path / "週末散步_河堤.jpg", color=(200, 120, 60))
    with TestClient(create_app()) as client:
        page = client.get("/assignments").text
        assert "階段預覽" in page and "模擬 AI" in page
        ov = client.get("/api/assignments").json()
        assert ov["budget"]["settings"]["real_ai_enabled"] is False and ov["budget"]["spent"]["month"] == 0
        assert "還沒有在真實平台上驗證" in ov["platform_note"]
        # Switching real AI on is asked, and refused without limits even after a yes.
        asked = client.post("/api/assignments/budget", json={"real_ai_enabled": True}).json()
        assert asked["needs_confirmation"]
        refused = client.post("/api/assignments/budget", json={"real_ai_enabled": True, "confirm": True,
                                                               "provider": "gemini", "model": "gemini-3.8-flash"}).json()
        assert refused["settings"]["real_ai_enabled"] is False and "上限都要大於 0" in refused["message"]

        made = client.post("/api/assignments/say", json={"text": SAY}).json()
        aid = made["assignment"]["id"]
        store.update(aid, created_at=0, resumed_at=0)
        client.post(f"/api/assignments/{aid}/edit", json={"media_folders": [str(tmp_path)]})
        client.post(f"/api/assignments/{aid}/memory/feedback", json={"text": "少用驚嘆號"})
        ov = client.post("/api/assignments/tick", json={"at": _at(18, 10)}).json()["overview"]
        a = ov["assignments"][0]
        d = a["drafts"][0]
        assert a["writer_mode"] == "simulated_ai" and "模擬 AI" in a["writer_label"]
        assert d["status"] == "needs_approval" and d["plan"]["topic"] and d["media"]
        assert a["editorial"]["feedback"][0]["text"] == "少用驚嘆號"
        assert ov["budget"]["simulated"]["requests"] == 1 and ov["budget"]["estimate"]["per_post_usd"] is not None
        # The approved photo is shown; anything else is not.
        assert client.get(f"/api/assignments/{aid}/media", params={"path": d["media"][0]}).status_code == 200
        assert client.get(f"/api/assignments/{aid}/media", params={"path": str(ROOT / "app" / "main.py")}).status_code == 404
        # Rewrite: the first is rejected with its reason, a new one takes the slot.
        redo = client.post(f"/api/assignments/drafts/{d['id']}/redo", json={"reason": "太像廣告"}).json()
        assert redo["draft"]["id"] != d["id"] and redo["draft"]["slot"] == d["slot"]
        assert redo["overview"]["assignments"][0]["editorial"]["rejected"][0]["reason"] == "太像廣告"
        # Fast-forward seven days: nothing is approved for the owner, so nothing goes out.
        sim = client.post("/api/assignments/simulate-days", json={"days": 7}).json()
        assert sim["totals"]["prepared"] >= 6 and sim["totals"]["published"] == 0
        assert sim["overview"]["feed"] == []
        subjects = [x["plan"].get("subject") for x in sim["overview"]["assignments"][0]["drafts"] if x.get("plan")]
        assert len(subjects) >= 7


def test_seven_days_with_a_restart_in_the_middle(tmp_path):
    data_root = tmp_path / "seven_days"
    env = {**os.environ, "XIAOYAN_DATA_ROOT": str(data_root), "PYTHONIOENCODING": "utf-8"}
    code = ("import sys, json; sys.path.insert(0, r'%s'); import scripts.phase2_seven_days as s; "
            "from pathlib import Path; r = s.run(Path(r'%s')); print('RESULT=' + json.dumps(r['checks'], ensure_ascii=False)); "
            "print('DAYS=' + json.dumps(r['days'], ensure_ascii=False))") % (ROOT, data_root)
    out = subprocess.run([sys.executable, "-c", code], env=env, cwd=str(ROOT), capture_output=True, text=True,
                         encoding="utf-8", timeout=600)
    assert out.returncode == 0, out.stderr[-3000:]
    line = next(ln for ln in out.stdout.splitlines() if ln.startswith("RESULT="))
    checks = json.loads(line[len("RESULT="):])
    days = json.loads(next(ln for ln in out.stdout.splitlines() if ln.startswith("DAYS="))[len("DAYS="):])
    for key in "ABC":
        assert checks[f"{key}_repeated_subjects"] == 0 and checks[f"{key}_near_duplicate_posts"] == 0
        assert checks[f"{key}_rejected_or_held_published"] == 0 and checks[f"{key}_template_text_labelled_as_ai"] == 0
        assert checks[f"{key}_memory_entries_not_its_own"] == 0
    assert checks["restart_duplicates"] == 0 and checks["uncertain_runs"] == 0
    assert checks["approvals_by_owner"] == 0 and checks["approvals_by_simulation"] > 0
    assert checks["stand_in_cost_within_monthly"] and checks["simulated_cost_usd"] == 0
    by_day = {d["day"]: d["accounts"] for d in days}
    assert "沒有回應" in by_day[3]["C"]["reason"]                       # the AI service failed
    assert by_day[4]["A"]["status"] == "failed"                          # the account was restricted
    assert "12.7%" in by_day[5]["A"]["reason"]                          # a fact with no source
    assert "不存在的來源" in by_day[6]["A"]["reason"]
    assert "AI 預算不夠" in by_day[7]["C"]["reason"]                    # the month's budget ran out
    assert "缺素材" in by_day[7]["B"]["reason"] and "制式" in by_day[7]["A"]["reason"]
    assert by_day[6]["B"]["subject"] and "在地小吃" not in by_day[6]["B"]["subject"]
