"""M9-C checkpoint API: a consent needs the owner's press and every acknowledgement; a real
social site cannot be started (real observation is not switched on); a local test page
can. No session is RUN here (the run drives the desktop: tests/integration/
test_social_observation_live.py)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app
from app.social import observation

ACKS = list(observation.REQUIRED_ACKS)


def _consent(client, **kw):
    body = {"platform": "facebook", "kind": "page", "destination_name": "好宅日常（虛構粉專）",
            "url": "https://www.facebook.com/haozhai", "identity": "好宅日常（虛構粉專）", "minutes": 10,
            "level": "look", "acknowledged": ACKS, "confirm": True, **kw}
    return client.post("/api/social/observe/consent", json=body)


def test_the_checkpoint_refuses_real_sites_now_and_needs_the_owners_every_tick(monkeypatch):
    monkeypatch.delenv(observation.REAL_ENV, raising=False)
    with TestClient(app) as client:
        assert client.get("/social-observe").status_code == 200
        plan = client.get("/api/social/observe/plan").json()
        assert plan["real_enabled"] is False and len(plan["platforms"]) == 5
        assert _consent(client, confirm=False).status_code == 400
        assert _consent(client, acknowledged=ACKS[:2]).status_code == 400
        assert _consent(client, url="https://evil.example.com/").status_code == 400
        made = _consent(client).json()
        assert "還沒開放" in made["can_start"]
        refused = client.post("/api/social/observe/start", json={"consent_id": made["consent"]["id"]})
        assert refused.status_code == 403 and "還沒開放" in refused.json()["detail"]
        assert client.post("/api/social/observe/screenshot", json={"path": "C:/no/such.png"}).status_code == 404
        # the sign-in window is a real site too: refused while real observation is off
        assert client.post("/api/social/observe/sign-in-window", json={"platform": "facebook"}).status_code == 403
        assert client.post("/api/social/observe/forget-profile").json()["ok"] is True
