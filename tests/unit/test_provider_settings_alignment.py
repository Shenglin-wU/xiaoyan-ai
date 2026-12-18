"""Provider settings keep independent keys and an explicit active selection."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api import settings as settings_api
from app.security import keystore


@pytest.fixture()
def client(monkeypatch):
    store = {}
    monkeypatch.setattr(keystore, "save_api_key", lambda p, k: store.__setitem__(p, k))
    monkeypatch.setattr(keystore, "get_api_key", lambda p: store.get(p))
    monkeypatch.setattr(keystore, "has_api_key", lambda p: bool(store.get(p)))
    monkeypatch.setattr(keystore, "delete_api_key", lambda p: store.pop(p, None))
    from app.main import create_app

    return TestClient(create_app()), store


# ── 只用 Gemini:任何 provider 都存/讀 gemini ─────────────────────────────
def test_key_is_stored_for_selected_provider(client):
    c, store = client
    c.post("/api/settings/ai-key", json={"provider": "claude", "key": "sk-x"})
    assert store == {"claude": "sk-x"}
    assert c.get("/api/settings").json()["ai_api_key_set"] is True
    assert c.get("/api/settings").json()["ai_provider"] == "claude"


def test_delete_targets_named_provider(client):
    c, store = client
    store["gemini"] = "k1"
    c.request("DELETE", "/api/settings/ai-key?provider=gemini")
    assert "gemini" not in store


def test_supported_providers_are_explicit():
    assert set(settings_api.SUPPORTED_PROVIDERS) == {"gemini", "openai", "claude"}


def test_select_existing_provider_without_reentering_key(client):
    c, store = client
    store["openai"] = "sk-existing"
    result = c.post("/api/settings/ai-provider", json={"provider": "openai"}).json()
    assert result == {"ok": True, "ai_provider": "openai", "ai_api_key_set": True}


# ── test-connection 錯誤訊息要具體(401 / 429 / billing / timeout) ─────────
class _Err(Exception):
    def __init__(self, status=None, message=""):
        super().__init__(message)
        self.status_code = status
        self.message = message


def test_error_classification():
    cl = settings_api._classify_test_error
    assert "金鑰" in cl(_Err(401, "unauthorized"))["message"]
    assert cl(_Err(429))["code"] == 429 and "額度" in cl(_Err(429))["message"]
    assert "餘額" in cl(_Err(400, "Your credit balance is too low"))["message"]
    assert "伺服器" in cl(_Err(500))["message"]
    assert "逾時" in cl(TimeoutError("timed out"))["message"]


def test_test_endpoint_returns_specific_message(client, monkeypatch):
    c, store = client
    store["gemini"] = "sk-bad"
    fake = type("P", (), {"model": "m",
                          "build_initial_messages": lambda self, s, u: [],
                          "generate": lambda self, m, t: (_ for _ in ()).throw(_Err(401, "bad key"))})()
    monkeypatch.setattr("app.agent.providers.select.build_provider_for", lambda name: (fake, ""))
    r = c.post("/api/settings/ai-key/test", json={"provider": "gemini"}).json()
    assert r["ok"] is False and "金鑰" in r["message"]
