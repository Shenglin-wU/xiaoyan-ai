"""Browser discovery API via the real ASGI app — confirms 小言 reports the user's
normal browsers and a session plan, without launching the bundled test Chromium.
Runs the real discovery on this machine (read-only)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.browser import service as browser_service
from app.main import create_app

pytestmark = pytest.mark.skipif(not browser_service.installed(),
                                reason="Playwright runtime not installed")

client = TestClient(create_app())


def test_discover_endpoint_returns_session_plan_not_bundled_by_default():
    r = client.get("/api/browser/discover").json()
    assert r["ok"] is True
    assert "discovery" in r and "session" in r and "connection" in r
    # the plan is one of the three real modes — never silently a hidden test browser
    assert r["session"]["mode"] in ("existing_window", "installed_browser", "isolated_browser")
    # discovery enumerates the supported normal browsers (chrome/edge/brave/firefox)
    names = {b["browser"] for b in r["discovery"]["browsers"]}
    assert {"chrome", "edge"}.issubset(names)
