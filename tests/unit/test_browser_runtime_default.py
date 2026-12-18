"""Browser runtime selection defaults.

Locks the runtime precedence (flow override > launcher/test env > user Settings > auto)
and the settings round-trip. The arch invariant `_backend("auto") == existing_uia` is
unchanged (its own test/health check still guards it).
"""

from __future__ import annotations

import pytest

from app.browser import runtime_router as rr
from app.db import database


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    database.init_db()
    database.set_setting("browser_runtime", "")        # unset user override
    database.set_setting("browser_runtime_explicit", False)
    monkeypatch.delenv("XIAOYAN_BROWSER_RUNTIME", raising=False)
    yield
    database.set_setting("browser_runtime", "")
    database.set_setting("browser_runtime_explicit", False)


def test_canonical_auto_mapping_unchanged():
    assert rr._backend("auto") == rr.EXISTING_UIA       # arch invariant intact


def test_default_no_env_no_override_is_auto():
    assert rr.runtime_mode() == "auto"                  # canonical default unchanged


def test_launcher_env_makes_background_default(monkeypatch):
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "isolated")
    assert rr.runtime_mode() == rr.ISOLATED             # launcher -> background


def test_launcher_env_overrides_user_setting(monkeypatch):
    # Launchers, repair scripts, and tests must be able to force a deterministic runtime
    # without being masked by stale local Settings DB preferences.
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "isolated")
    database.set_setting("browser_runtime", "auto")
    assert rr.runtime_mode() == rr.ISOLATED


def test_stale_implicit_isolated_setting_migrates_to_visible_browser():
    database.set_setting("browser_runtime", rr.ISOLATED)
    database.set_setting("browser_runtime_explicit", False)
    assert rr.runtime_mode() == rr.AUTO
    assert rr._backend(rr.runtime_mode()) == rr.EXISTING_UIA


def test_explicit_background_choice_remains_supported():
    rr.set_persisted_mode(rr.ISOLATED, explicit=True)
    assert database.get_setting("browser_runtime_explicit") is True
    assert rr.runtime_mode() == rr.ISOLATED


def test_settings_endpoint_roundtrip_and_get(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    monkeypatch.delenv("XIAOYAN_BROWSER_RUNTIME", raising=False)
    c = TestClient(app)
    assert c.post("/api/settings/browser-mode", json={"background": True}).json()["ok"] is True
    assert database.get_setting("browser_runtime") == rr.ISOLATED
    assert database.get_setting("browser_runtime_explicit") is True
    assert c.get("/api/settings").json()["browser_background_mode"] is True
    c.post("/api/settings/browser-mode", json={"background": False})
    assert database.get_setting("browser_runtime") == "auto"
    assert c.get("/api/settings").json()["browser_background_mode"] is False
