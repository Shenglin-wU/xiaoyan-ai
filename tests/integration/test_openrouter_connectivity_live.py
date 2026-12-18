"""Optional real OpenRouter connectivity diagnostic.

This test is intentionally non-blocking for offline CI. It never prints or
serializes the API key and uses the same production connectivity probe.
"""

from __future__ import annotations

import pytest

from app.providers import connectivity_probe, provider_config


def _probe() -> dict:
    key = provider_config.get_active_key("openrouter")
    if not key:
        pytest.skip("OpenRouter key is not configured in the secure keystore")
    result = connectivity_probe.probe("openrouter", api_key=key, timeout=8.0)
    if result.get("status") in {"network_error", "tls_error"}:
        pytest.skip(f"external OpenRouter diagnostic unavailable: {result.get('status')}")
    return result


pytestmark = pytest.mark.external_network


def test_openrouter_live_connectivity_uses_production_probe():
    result = _probe()
    assert result["provider"] == "openrouter"
    assert result["status"] in {"ok", "auth_error", "rate_limited"}
    serialized = repr(result)
    assert "Bearer " not in serialized
    assert "api_key" not in serialized
