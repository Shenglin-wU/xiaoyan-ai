"""A folder 小言 could write into but never read back.

Found by running a real flow. Step 1 created today.txt in a workspace the owner
had registered; step 2 could not read it, and the owner was told 「安全機制擋住了我
讀取該資料夾檔案的權限」 about a folder they had just authorised.

The two boundaries had drifted: the workspace sat under AppData, which the read
wall blocks outright, while the write boundary (is_forbidden_path) said nothing
about it. Writing where you cannot read is the more dangerous half of that pair,
so the registration is refused — once, at the moment the owner chooses the folder,
naming the folder and the reason, instead of one confusing failure per later task.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.agent import safety
from app.main import app


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture()
def outside_folder():
    """An ordinary folder OUTSIDE 小言's own tree. pytest's tmp_path lives under the
    project's runtime folder (conftest keeps it out of AppData), and a workspace
    inside 小言's own folder is refused — so these use a path in the home folder
    that is never created (registration of a not-yet-existing folder is allowed)."""
    return Path.home() / f"xiaoyan-ws-test-{uuid.uuid4().hex[:8]}"


def test_the_two_boundaries_really_did_disagree():
    """The state that produced the confusing failure, pinned so it stays visible."""
    blocked = Path.home() / "AppData" / "Local" / "Temp" / "somewhere" / "notes.txt"
    assert safety.is_read_blocked(str(blocked)) is True
    assert safety.is_forbidden_path(str(blocked)) is False


def test_a_folder_it_cannot_read_is_refused_at_registration(client):
    body = {"display_name": "測試區",
            "path": str(Path.home() / "AppData" / "Local" / "Temp" / "xiaoyan-ws-test")}
    res = client.post("/api/settings/workspaces", json=body).json()
    assert res["ok"] is False
    assert res["error"] == "read_blocked"
    assert "AppData" in res["message"], "say which kind of folder, not just 「不行」"


def test_an_ordinary_folder_is_still_registered(client, outside_folder):
    res = client.post("/api/settings/workspaces",
                      json={"display_name": "工作", "path": str(outside_folder)}).json()
    assert res["ok"] is True
    assert res["permission_level"] == "organize"
    from app.db import database

    assert str(outside_folder) in {w["path"] for w in database.list_workspaces()}


def test_a_folder_that_does_not_exist_yet_is_still_a_warning_not_a_refusal(client, outside_folder):
    """Unchanged behaviour: a path the owner will create later is recorded."""
    res = client.post("/api/settings/workspaces",
                      json={"display_name": "之後建", "path": str(outside_folder / "not-yet")}).json()
    assert res["ok"] is True
    assert res["warning"]
