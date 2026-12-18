"""The owner can SEE their flows, not only talk to them."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app
from app.flows import store


def test_flows_are_listed_with_their_steps():
    store.save(name="看得到", steps=["讀桌面的成交.xlsx", "算每坪均價"])
    client = TestClient(app)

    r = client.get("/api/flows")

    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    mine = [f for f in body["flows"] if f["name"] == "看得到"]
    assert mine and mine[0]["steps"] == ["讀桌面的成交.xlsx", "算每坪均價"]
    assert "run_count" in mine[0] and "last_run_at" in mine[0]


def test_running_an_unknown_flow_says_so_instead_of_pretending():
    client = TestClient(app)

    r = client.post("/api/flows/run", json={"name": "沒有這個"})

    assert r.status_code == 200
    assert r.json()["ok"] is False
    assert r.json()["reason"] == "flow_not_found"


def test_a_flow_can_be_deleted():
    store.save(name="刪得掉", steps=["讀檔案", "做表格"])
    client = TestClient(app)

    # Deleting says who asked for it, like the skills API does.
    refused = client.post("/api/flows/delete", json={"name": "刪得掉"}).json()
    assert refused["ok"] is False and refused["reason"] == "owner_confirmation_required"
    assert "刪得掉" in [f["name"] for f in client.get("/api/flows").json()["flows"]]

    done = client.post("/api/flows/delete",
                       json={"name": "刪得掉", "owner_confirmed": True}).json()
    assert done["ok"] is True
    names = [f["name"] for f in client.get("/api/flows").json()["flows"]]
    assert "刪得掉" not in names
