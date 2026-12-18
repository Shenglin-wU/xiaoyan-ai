"""賈維斯化前端接線 §二: settings / status / chat / provider clients all read the
provider+key from ONE source (provider_config)."""

from __future__ import annotations

from app.providers import provider_config


def test_config_shape_and_no_key_leak():
    cfg = provider_config.get_active_provider_config()
    for k in ("provider", "has_key", "key_source", "model", "web_enabled"):
        assert k in cfg
    assert "key" not in cfg and "api_key" not in cfg          # never leak the secret
    assert cfg["key_source"] in ("none", "runtime_secret")


def test_select_provider_uses_config(monkeypatch):
    from app.agent.providers import select
    monkeypatch.setattr(provider_config, "active_provider", lambda: "gemini")
    monkeypatch.setattr(provider_config, "active_model", lambda p=None: None)
    monkeypatch.setattr(provider_config, "get_active_key", lambda p=None: "sk-test")
    prov, reason = select.select_provider()
    assert prov is not None and prov.name == "gemini" and reason == ""
    # no key via the SAME source -> honest no_api_key (not a silent downgrade)
    monkeypatch.setattr(provider_config, "get_active_key", lambda p=None: "")
    prov2, reason2 = select.select_provider()
    assert prov2 is None and reason2 == "no_api_key"


def test_provider_health_uses_config(monkeypatch):
    from app.providers import provider_health
    seen = {}
    monkeypatch.setattr(provider_config, "get_active_key",
                        lambda p=None: seen.setdefault("called", True) or "sk-test")
    provider_health._key_for("claude")
    assert seen.get("called") is True                          # health reads the same source


def test_legacy_provider_value_does_not_activate_without_schema_marker(monkeypatch):
    from app.db import database

    monkeypatch.setattr(database, "get_setting", lambda key, default=None: (
        "claude" if key == "ai_provider" else default
    ))
    assert provider_config.active_provider() == "gemini"
