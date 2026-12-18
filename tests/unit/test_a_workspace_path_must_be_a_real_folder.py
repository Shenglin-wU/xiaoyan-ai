"""A workspace is a folder the owner names in full.

An empty path became "." — the server's working directory, 小言's own install
folder — and was stored as a WRITABLE workspace; a relative path meant whatever the
cwd happened to be. The project folder, anything inside it, and a whole drive are
refused too.
"""
from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import paths
from app.db import database
from app.main import app


@pytest.fixture()
def client():
    return TestClient(app)


def _post(client, path):
    return client.post("/api/settings/workspaces",
                       json={"display_name": "測試", "path": path}).json()


@pytest.mark.parametrize("path,error", [("", "empty_path"), ("   ", "empty_path"),
                                        (".", "relative_path"),
                                        ("some/relative/folder", "relative_path")])
def test_an_empty_or_relative_path_is_refused(client, path, error):
    before = database.list_workspaces()
    res = _post(client, path)
    assert res["ok"] is False
    assert res["error"] == error, "refused for what it is, not by luck of the cwd"
    assert res["message"]
    assert database.list_workspaces() == before, "nothing was stored"


def test_the_project_folder_and_anything_inside_it_is_refused(client):
    for p in (paths.PROJECT_ROOT, paths.PROJECT_ROOT / "app",
              paths.PROJECT_ROOT / "runtime" / "somewhere"):
        res = _post(client, str(p))
        assert res["ok"] is False and res["error"] == "app_folder", p


def test_a_drive_root_is_refused(client):
    anchor = Path(paths.PROJECT_ROOT.anchor)       # C:\ on Windows, / elsewhere
    res = _post(client, str(anchor))
    assert res["ok"] is False and res["error"] == "drive_root"


def test_an_ordinary_absolute_folder_is_still_registered(client):
    target = Path.home() / f"xiaoyan-ws-test-{uuid.uuid4().hex[:8]}"   # never created
    res = _post(client, str(target))
    assert res["ok"] is True
    assert str(target) in {w["path"] for w in database.list_workspaces()}
