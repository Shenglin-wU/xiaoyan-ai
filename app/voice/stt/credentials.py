"""Strict Windows Credential Manager storage for internal Azure STT BYOK."""

from __future__ import annotations

import os

_PROVIDER = "azure_speech_internal_byok"
_REGION = "azure_speech_internal_region"


def internal_byok_enabled() -> bool:
    return os.environ.get("XIAOYAN_INTERNAL_STT_BYOK", "").strip().lower() in {
        "1", "true", "yes", "on",
    }


def _backend():
    from app.security import keystore

    if not keystore._keyring_available():  # type: ignore[attr-defined]
        raise RuntimeError("windows_credential_manager_unavailable")
    return keystore.KeyringBackend()


def get_key() -> str:
    if not internal_byok_enabled():
        return ""
    try:
        return (_backend().get(_PROVIDER) or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def save_key(value: str) -> None:
    if not internal_byok_enabled():
        raise PermissionError("internal_byok_disabled")
    clean = str(value or "").strip()
    if not clean:
        raise ValueError("empty_azure_speech_key")
    _backend().save(_PROVIDER, clean)


def get_region() -> str:
    if not internal_byok_enabled():
        return ""
    try:
        return (_backend().get(_REGION) or "").strip().lower()
    except Exception:  # noqa: BLE001
        return ""


def save_region(value: str) -> None:
    if not internal_byok_enabled():
        raise PermissionError("internal_byok_disabled")
    clean = str(value or "").strip().lower()
    if not clean:
        raise ValueError("empty_azure_speech_region")
    _backend().save(_REGION, clean)


def delete_key() -> None:
    _backend().delete(_PROVIDER)
    _backend().delete(_REGION)


def status() -> dict:
    enabled = internal_byok_enabled()
    try:
        manager = bool(_backend()) if enabled else False
    except Exception:  # noqa: BLE001
        manager = False
    return {
        "mode": "internal_byok" if enabled else "commercial_relay",
        "internal_byok_enabled": enabled,
        "credential_manager_available": manager,
        "key_configured": bool(get_key()) if enabled and manager else False,
        "region_configured": bool(get_region()) if enabled and manager else False,
        "packaged_master_key": False,
    }
