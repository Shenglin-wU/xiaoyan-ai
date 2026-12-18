"""A missing thing or a bad input is an honest 4xx, never an unhandled 500."""
from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from app import paths
from app.main import app


@pytest.fixture()
def client():
    return TestClient(app, raise_server_exceptions=False)


# ── routines ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("action", ["complete", "disable"])
def test_an_unknown_routine_is_404(client, action):
    r = client.post(f"/api/routines/987654/{action}")
    assert r.status_code == 404


def test_an_unknown_timezone_is_400(client):
    r = client.post("/api/routines", json={"instruction": "提醒我喝水", "time_local": "09:00",
                                           "timezone": "Foo/Bar"})
    assert r.status_code == 400


# ── skills ──────────────────────────────────────────────────────────────────
MISSING = "no_such_skill_here"


def test_reading_a_missing_skill_is_404(client):
    assert client.get(f"/api/skills/{MISSING}").status_code == 404


def test_an_invalid_skill_id_is_400(client):
    assert client.get("/api/skills/BAD!ID").status_code == 400


def test_toggling_or_deleting_a_missing_skill_is_404(client):
    assert client.post(f"/api/skills/{MISSING}/enabled",
                       json={"enabled": False}).status_code == 404
    assert client.delete(f"/api/skills/{MISSING}",
                         params={"owner_confirmed": True}).status_code == 404


def test_history_of_a_missing_skill_is_404_and_creates_nothing(client):
    r = client.get(f"/api/skills/{MISSING}/history")
    assert r.status_code == 404
    assert not (paths.DATA_ROOT / "skill_history" / MISSING).exists()


def test_rollback_and_diff_of_a_missing_skill_are_404(client, tmp_path):
    r = client.post(f"/api/skills/{MISSING}/rollback",
                    json={"revision": "123_abc", "owner_confirmed": True})
    assert r.status_code == 404
    r = client.post(f"/api/skills/{MISSING}/diff", json={"source_dir": str(tmp_path)})
    assert r.status_code == 404
    assert client.post("/api/skills/BAD!ID/rollback",
                       json={"revision": "1", "owner_confirmed": True}).status_code == 400


# ── settings ────────────────────────────────────────────────────────────────
def test_a_whitespace_api_key_is_400_with_a_message(client):
    r = client.post("/api/settings/ai-key", json={"provider": "gemini", "key": "   "})
    assert r.status_code == 400
    assert "空白" in r.json()["detail"]


# ── artifacts ───────────────────────────────────────────────────────────────
def test_downloading_a_deleted_file_is_404(client):
    from app.artifacts import permissions, service

    art = service.create_from_bytes("t-404", "report.txt", b"hello")
    token = permissions.make_token(art.artifact_id)
    ok = client.get(f"/api/artifacts/{art.artifact_id}/download", params={"token": token})
    assert ok.status_code == 200
    os.remove(art.local_path)
    for kind in ("download", "preview"):
        r = client.get(f"/api/artifacts/{art.artifact_id}/{kind}", params={"token": token})
        assert r.status_code == 404, kind
