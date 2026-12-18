from app.agent import model_router
from app.agent.providers import base, select
from app.agent.providers.openrouter import OpenRouterAgentProvider


def test_capability_matrix_has_requested_public_fields():
    for name in ("gemini", "claude", "openai", "openrouter", "local"):
        caps = base.capabilities(name)
        assert {"text", "tool_use", "vision", "streaming"} <= set(caps)
    assert base.capabilities("local")["tool_use"] is False


def test_openrouter_models_only_come_from_model_router():
    assert model_router.select_model("openrouter", model_router.FAST) == "openrouter/auto"
    assert OpenRouterAgentProvider("secret").model == model_router.default_model("openrouter")


def test_named_provider_uses_its_own_key(monkeypatch):
    seen = []
    monkeypatch.setattr("app.security.keystore.get_api_key", lambda name: seen.append(name) or "secret")
    provider, error = select.build_provider_for("openrouter")
    assert error == ""
    assert provider.name == "openrouter"
    assert seen == ["openrouter"]


def test_failover_uses_configured_alternate_and_skips_failed_provider(monkeypatch):
    keys = {"gemini": "", "openai": "", "claude": "claude-key", "openrouter": ""}
    monkeypatch.setattr("app.providers.provider_config.get_active_key", lambda name=None: keys.get(name, ""))
    monkeypatch.setattr("app.providers.provider_config.active_model", lambda name=None: None)
    provider, error = select.select_failover_provider("gemini")
    assert error == ""
    assert provider.name == "claude"


def test_failover_is_blocked_after_any_tool_work():
    from app.agent import router

    assert router._safe_to_failover({"steps": [{"tool": "open_app"}]}) is False
    assert router._safe_to_failover({"steps": [], "metrics": {"tool_calls": 1}}) is False
    assert router._safe_to_failover({"steps": [], "metrics": {"tool_calls": 0}}) is True
