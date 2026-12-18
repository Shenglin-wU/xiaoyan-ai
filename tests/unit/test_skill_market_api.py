from __future__ import annotations

import io
import json
import zipfile

from fastapi.testclient import TestClient

from app.main import create_app


def test_skill_market_api_lists_and_installs(monkeypatch):
    from app.agent import skill_share

    monkeypatch.setattr(skill_share, "market_list", lambda limit=200: {
        "ok": True,
        "skills": [{"id": 7, "name": "早報", "description": "每天早上整理重點"}],
    })
    installed_calls = []

    def fake_install(sid):
        installed_calls.append(sid)
        return {"ok": True, "installed": {"id": "morning", "name": "早報"}}

    monkeypatch.setattr(skill_share, "install_from_market", fake_install)

    client = TestClient(create_app())
    listed = client.get("/api/skills/market?limit=10")
    assert listed.status_code == 200
    assert listed.json()["skills"][0]["name"] == "早報"

    installed = client.post("/api/skills/market-install", json={"id": 7})
    assert installed.status_code == 200
    assert installed.json()["ok"] is True
    assert installed_calls == [7]


def test_skill_market_api_preserves_list_failure_reason(monkeypatch):
    from app.agent import skill_share

    monkeypatch.setattr(skill_share, "market_list", lambda limit=200: {
        "ok": False,
        "reason": "market_rejected:503:市集維護中",
        "status": 503,
        "skills": [],
    })

    client = TestClient(create_app())
    listed = client.get("/api/skills/market")
    body = listed.json()

    assert listed.status_code == 200
    assert body["ok"] is False
    assert body["status"] == 503
    assert body["reason"] == "market_rejected:503:市集維護中"
    assert body["skills"] == []


def test_skill_market_api_preserves_install_failure_reason(monkeypatch):
    from app.agent import skill_share

    monkeypatch.setattr(skill_share, "install_from_market", lambda sid: {
        "ok": False,
        "reason": "market_rejected:404:找不到技能",
        "status": 404,
    })

    client = TestClient(create_app())
    installed = client.post("/api/skills/market-install", json={"id": 404})
    body = installed.json()

    assert installed.status_code == 200
    assert body["ok"] is False
    assert body["status"] == 404
    assert body["reason"] == "market_rejected:404:找不到技能"


def test_skill_install_zip_api_installs_downloaded_marketplace_zip():
    client = TestClient(create_app())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("market_demo/skill.json", json.dumps({
            "id": "market_demo",
            "name": "Marketplace Demo",
            "description": "demo",
            "permissions": [],
        }))
        zf.writestr("market_demo/SKILL.md", "# Marketplace Demo\nUse this skill.")

    res = client.post(
        "/api/skills/install-zip",
        data={"owner_confirmed": "true"},
        files={"file": ("market_demo.zip", buf.getvalue(), "application/zip")},
    )
    body = res.json()

    assert res.status_code == 200
    assert body["ok"] is True
    assert body["installed"]["id"] == "market_demo"


def test_skill_install_zip_api_accepts_website_download_contract():
    client = TestClient(create_app())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("website_contract/skill.json", json.dumps({
            "id": "website_contract",
            "name": "Website Contract",
            "description": "Downloaded from the public skill marketplace.",
        }))
        zf.writestr("website_contract/SKILL.md", "# Website Contract\nFollow the user's confirmed workflow.")

    res = client.post(
        "/api/skills/install-zip",
        data={"owner_confirmed": "true"},
        files={"file": ("website_contract.zip", buf.getvalue(), "application/zip")},
    )
    body = res.json()

    assert res.status_code == 200
    assert body["ok"] is True
    assert body["installed"]["id"] == "website_contract"
    assert body["installed"]["permissions"] == []


def test_skill_install_zip_api_rejects_unsafe_downloaded_zip():
    client = TestClient(create_app())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("../skill.json", "{}")
        zf.writestr("../SKILL.md", "# bad")

    res = client.post(
        "/api/skills/install-zip",
        data={"owner_confirmed": "true"},
        files={"file": ("bad.zip", buf.getvalue(), "application/zip")},
    )
    body = res.json()

    assert res.status_code == 200
    assert body == {"ok": False, "reason": "unsafe_zip_path"}


def test_skill_upload_queue_api_status_and_retry(monkeypatch):
    from app.agent import skill_share

    monkeypatch.setattr(skill_share, "queued_upload_status", lambda: {
        "ok": True,
        "queued": 2,
        "reasons": ["upload_unreachable:TimeoutError"],
        "privacy": "counts_and_reason_codes_only_no_token_no_skill_content",
    })
    monkeypatch.setattr(skill_share, "process_upload_queue", lambda limit=5: {
        "ok": True,
        "processed": int(limit),
        "uploaded": 1,
        "remaining": 1,
        "privacy": "counts_only_no_token_no_skill_content",
    })

    client = TestClient(create_app())

    status = client.get("/api/skills/upload-queue")
    retry = client.post("/api/skills/upload-queue/retry?limit=1")

    assert status.status_code == 200
    assert status.json()["queued"] == 2
    assert "no_token_no_skill_content" in status.json()["privacy"]
    assert retry.status_code == 200
    assert retry.json()["processed"] == 1
    assert retry.json()["uploaded"] == 1
