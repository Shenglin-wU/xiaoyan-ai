"""Single source of truth for the active LLM provider + key (賈維斯化前端接線 §二).

Settings page, test-connection, /api/status, /api/chat and the provider clients must
ALL read the provider/key/model from here, so "settings says set" can never disagree
with "/api/chat can't read it". The key lives only in the keystore (OS keyring /
Fernet file); this never returns the secret in to_dict().
"""

from __future__ import annotations

import os
from typing import Any, Optional

DEFAULT_PROVIDER = "gemini"
SUPPORTED_PROVIDERS = ("gemini", "openai", "claude", "openrouter")
SELECTION_SCHEMA = "multi-provider-v1"


def active_provider() -> str:
    from app.db import database

    # Old builds may have left experimental provider values in the DB.  Only a
    # selection made by the new multi-provider UI is allowed to activate one.
    if database.get_setting("ai_provider_schema", "") != SELECTION_SCHEMA:
        return DEFAULT_PROVIDER
    value = str(database.get_setting("ai_provider", DEFAULT_PROVIDER) or "").lower()
    return value if value in SUPPORTED_PROVIDERS else DEFAULT_PROVIDER


def select_provider(provider: str) -> str:
    """Persist an explicit new-schema provider selection."""
    from app.db import database

    value = str(provider or "").lower().strip()
    if value not in SUPPORTED_PROVIDERS:
        raise ValueError("unsupported_provider")
    database.set_setting("ai_provider", value)
    database.set_setting("ai_provider_schema", SELECTION_SCHEMA)
    database.set_setting("ai_model", "")
    return value


BRAIN_MODES = ("auto", "flash", "pro")
DEFAULT_BRAIN_MODE = "auto"   # fully automatic per-task (Flash/Pro) — invisible to the user.


def brain_mode() -> str:
    """Brain policy — 'auto' (decide per task, the default), or a forced 'flash'/'pro'.
    This is a DEVELOPER knob (env/DB), NOT shown to end users; the product is hands-off."""
    from app.db import database

    m = os.environ.get("XIAOYAN_BRAIN_MODE") or database.get_setting("brain_mode", DEFAULT_BRAIN_MODE)
    m = (m or DEFAULT_BRAIN_MODE).lower()
    return m if m in BRAIN_MODES else DEFAULT_BRAIN_MODE


def active_model(provider: Optional[str] = None) -> Optional[str]:
    """A representative concrete model id for the active (or given) provider — used by
    /api/status and non-task call sites. Priority: env override → explicit `ai_model`
    setting → brain mode (auto/flash → fast; pro → reasoning) → provider default. The
    agent loop does NOT rely on this for auto mode: it picks per task (see brain_selector),
    so a quick 查天氣 runs on Flash while 寫文案 runs on Pro."""
    from app.db import database

    env = os.environ.get("XIAOYAN_AI_MODEL")
    if env:
        return env
    explicit = database.get_setting("ai_model", None)
    p = provider or active_provider()
    prefixes = {"gemini": "gemini-", "openai": "gpt-", "claude": "claude-"}
    if explicit and (p == "openrouter" or str(explicit).lower().startswith(prefixes[p])):
        return explicit
    from app.agent import model_router

    tc = model_router.REASONING if brain_mode() == "pro" else model_router.FAST
    return model_router.select_model(p, tc)


def get_active_key(provider: Optional[str] = None) -> str:
    """The API key for the active (or given) provider, from the keystore. '' if none."""
    from app.security import keystore

    p = provider or active_provider()
    try:
        return keystore.get_api_key(p) or ""
    except Exception:  # noqa: BLE001
        return ""


def _key_source(has_key: bool) -> str:
    if not has_key:
        return "none"
    # The keystore is the only secret store (OS keyring or Fernet file). No env keys.
    return "runtime_secret"


def get_active_provider_config() -> dict[str, Any]:
    """{provider, has_key, key_source, model, web_enabled} — never the key itself."""
    from app.db import database

    provider = active_provider()
    has_key = bool(get_active_key(provider))
    return {
        "provider": provider,
        "has_key": has_key,
        "key_source": _key_source(has_key),
        "model": active_model(provider),
        "web_enabled": bool(database.get_setting("ai_web_enabled", True)),
    }
