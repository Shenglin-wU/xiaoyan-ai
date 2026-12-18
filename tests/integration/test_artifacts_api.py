"""Phase 2 Artifact API via the real ASGI app: metadata, token download (200),
bad/expired token (403), per-task list."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.artifacts import permissions, service
from app.main import create_app

client = TestClient(create_app())


def test_metadata_and_token_download_and_reject():
    a = service.create_text("api-task-1", "hello.txt", "你好，小言", )
    # metadata: no local_path leaks
    m = client.get(f"/api/artifacts/{a.artifact_id}").json()
    assert m["ok"] and "local_path" not in m["artifact"]
    dl = m["artifact"]["download_url"]
    # a valid token downloads the bytes
    r = client.get(dl)
    assert r.status_code == 200 and "你好，小言" in r.text
    # a bad token is rejected
    bad = client.get(f"/api/artifacts/{a.artifact_id}/download?token=garbage")
    assert bad.status_code == 403
    # an expired token is rejected
    exp = permissions.make_token(a.artifact_id, ttl_s=-5)
    r2 = client.get(f"/api/artifacts/{a.artifact_id}/download?token={exp}")
    assert r2.status_code == 403


def test_task_artifacts_listing():
    service.create_text("api-task-2", "a.txt", "1")
    service.create_text("api-task-2", "b.txt", "2")
    lst = client.get("/api/tasks/api-task-2/artifacts").json()
    assert lst["ok"] and len(lst["artifacts"]) >= 2
    for art in lst["artifacts"]:
        assert "local_path" not in art


def test_unknown_artifact_is_not_found():
    r = client.get("/api/artifacts/art_nope").json()
    assert r["ok"] is False and r["reason"] == "not_found"
