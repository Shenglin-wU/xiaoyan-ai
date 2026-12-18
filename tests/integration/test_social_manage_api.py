"""The unified social management view (M9-B): one instruction makes one assignment with
several destinations; the overview shows each destination's own plan, mode, what 小言
does and what the owner does; group controls pause / resume but never approve."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app

SAY = ("幫我經營 FB 粉專「好宅日常（虛構粉專）」、FB社團「社區生活交流團（虛構社團）」、IG「haozhai.daily（虛構）」"
       "和脆「haozhai.daily（虛構）」，每天早上九點發社區生活和看屋知識，語氣親切")


def test_one_sentence_many_destinations_shown_each_on_its_own():
    with TestClient(app) as client:
        assert client.get("/social-manage").status_code == 200
        made = client.post("/api/assignments/say", json={"text": SAY}).json()
        assert made["ok"] and "4 個目的地" in made["message"]
        o = client.get("/api/social/overview").json()
        assert len(o["groups"]) == 1
        dests = o["groups"][0]["destinations"]
        assert [(d["destination"]["platform"], d["destination"]["kind"]) for d in dests] == [
            ("facebook", "page"), ("facebook", "group"), ("instagram", "account"), ("threads", "account")]
        # no page to open yet: each is draft-only and says what the owner does
        assert all(d["destination"]["mode"] == "draft_only" for d in dests)
        assert all("自己貼上並發佈" in d["destination"]["you_do"] for d in dests)
        assert "社團管理員的審核（平台那邊）" in dests[1]["destination"]["you_do"]
        gid = o["groups"][0]["id"]
        paused = client.post(f"/api/social/groups/{gid}/pause").json()
        assert {d["status"] for d in paused["groups"][0]["destinations"]} == {"paused"}
        assert client.post(f"/api/social/groups/{gid}/approve").status_code == 400     # never group-wide
        resumed = client.post(f"/api/social/groups/{gid}/resume").json()
        assert {d["status"] for d in resumed["groups"][0]["destinations"]} == {"active"}
        assert client.get("/api/social/screen", params={"path": "C:/Windows/win.ini"}).status_code == 404


def test_the_owner_confirms_and_withdraws_one_destinations_identity():
    """M9-D follow-up: the owner's own confirmation of the account, per destination, dated."""
    from app.assignments import permissions

    with TestClient(app) as client:
        client.post("/api/assignments/say", json={"text": SAY})
        o = client.get("/api/social/overview").json()
        ig = o["groups"][-1]["destinations"][2]
        assert ig["identity_confirmed"] is False
        after = client.post(f"/api/social/destinations/{ig['id']}/identity/confirm").json()
        mine = next(d for g in after["groups"] for d in g["destinations"] if d["id"] == ig["id"])
        others = [d for g in after["groups"] for d in g["destinations"] if d["id"] != ig["id"]]
        assert mine["identity_confirmed"] is True and not any(d["identity_confirmed"] for d in others)
        g = permissions.active(ig["id"], "identity", ig["destination"]["identity"])
        assert g and g["source"] == "owner"
        client.post(f"/api/social/destinations/{ig['id']}/identity/withdraw")
        assert not permissions.identity_confirmed(ig["id"], ig["destination"]["identity"])
        assert client.post(f"/api/social/destinations/{ig['id']}/identity/grant-all").status_code == 400
