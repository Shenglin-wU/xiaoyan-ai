"""Select the active provider from settings + keystore.

Honest by design: a missing key returns (None, "no_api_key") — never a silent downgrade.
"""

from __future__ import annotations

from typing import Optional

from app.agent.providers.base import BaseAgentProvider, tool_use_supported
from app.agent.providers.claude import ClaudeAgentProvider
from app.agent.providers.gemini import GeminiAgentProvider
from app.agent.providers.openai_compat import OpenAIAgentProvider
from app.agent.providers.openrouter import OpenRouterAgentProvider
from app.security import keystore

SUPPORTED = ("gemini", "openai", "claude", "openrouter")

DEFAULT_PROVIDER = "gemini"


def get_selected_provider() -> str:
    from app.providers import provider_config

    return provider_config.active_provider()


def get_selected_model() -> Optional[str]:
    from app.providers import provider_config

    return provider_config.active_model()


def select_provider() -> tuple[Optional[BaseAgentProvider], str]:
    """Return the explicitly selected provider; never silently switch families."""
    try:
        from app.providers import provider_config

        name = provider_config.active_provider()
        if name not in SUPPORTED or not tool_use_supported(name):
            return None, "unsupported_provider"
        key = provider_config.get_active_key(name)
        if not key:
            return None, "no_api_key"
        model = provider_config.active_model(name)
        return _build(name, key, model), ""
    except Exception:  # noqa: BLE001
        return None, "provider_init_error"


def build_provider_for(name: str) -> tuple[Optional[BaseAgentProvider], str]:
    """Build one named provider for settings validation."""
    name = (name or "gemini").lower().strip()
    if name not in SUPPORTED:
        return None, "unsupported_provider"
    try:
        key = keystore.get_api_key(name)
    except Exception:  # noqa: BLE001
        key = None
    if not key:
        return None, "no_api_key"
    return _build(name, key), ""


def select_failover_provider(failed_name: str) -> tuple[Optional[BaseAgentProvider], str]:
    """Select an explicitly configured alternate provider.

    This function only chooses an adapter. The router decides whether retrying
    is safe, and may only do so before any tool side effect has started.
    """
    failed = str(failed_name or "").lower().strip()
    for name in SUPPORTED:
        if name == failed or not tool_use_supported(name):
            continue
        try:
            from app.providers import provider_config

            key = provider_config.get_active_key(name)
            if key:
                return _build(name, key, provider_config.active_model(name)), ""
        except Exception:  # noqa: BLE001
            continue
    return None, "no_configured_failover"


def _build(name: str, key: str, model: Optional[str] = None) -> BaseAgentProvider:
    factories = {
        "gemini": GeminiAgentProvider,
        "openai": OpenAIAgentProvider,
        "claude": ClaudeAgentProvider,
        "openrouter": OpenRouterAgentProvider,
    }
    return factories[name](key, model)
