"""TTS provider registry (開發指令 §五) — the ONE place TTS provider priority lives.

Priority (highest first): CosyVoice → MeloTTS → GPT-SoVITS → Windows SAPI (fallback).
`select()` returns the first AVAILABLE provider; the Windows SAPI fallback is
always last and is never removed, so 小言 can always speak offline even with no
GPU / neural backend. This is the single selection path used by
`app.voice.select_tts`, so there is no second registry.
"""

from __future__ import annotations

from typing import Any, Optional

from app.logging_setup import get_logger

logger = get_logger("app.voice.tts_provider_registry")


def all_providers() -> list[Any]:
    """Instantiate every known provider in priority order (highest first)."""
    from app.voice.providers.cosyvoice import CosyVoiceTTS
    from app.voice.providers.gpt_sovits import GptSovitsTTS
    from app.voice.providers.macos_say import MacSayTTS
    from app.voice.providers.melotts import MeloTTS
    from app.voice.providers.windows_sapi import WindowsSapiTTS

    # SAPI (Windows) 與 macOS say 都是「OS 內建、離線、永遠保底」的 provider,
    # 但每台機器只有一個 available()——所以兩個都放進清單,由 available() 決定用哪個。
    provs = [CosyVoiceTTS(), MeloTTS(), GptSovitsTTS(), WindowsSapiTTS(), MacSayTTS()]
    return sorted(provs, key=lambda p: getattr(p, "priority", 0), reverse=True)


def select() -> Optional[Any]:
    """First available provider by priority, or None (no SAPI on non-Windows)."""
    for p in all_providers():
        try:
            if p.available():
                return p
        except Exception as e:  # noqa: BLE001 — a broken provider must not block others
            logger.warning("provider %s.available() failed: %s", getattr(p, "name", "?"), e)
    return None


def _provider_name(p: Any) -> str:
    return str(getattr(p, "name", "") or "unknown")


def _normalise_diagnosis(p: Any, diagnosis: dict[str, Any]) -> dict[str, Any]:
    """Return one stable status schema while preserving legacy keys.

    Older provider implementations expose ``provider``. Runtime diagnostics and
    dashboards expect ``name``. Keep both so existing callers remain compatible.
    """
    out = dict(diagnosis or {})
    name = str(out.get("name") or out.get("provider") or _provider_name(p))
    out["name"] = name
    out.setdefault("provider", name)
    out["available"] = bool(out.get("available"))
    out.setdefault("reason", "ok" if out["available"] else "unavailable")
    return out


def status() -> dict:
    """Honest per-provider readiness + which one would be selected (for the UI /
    status endpoint). Never throws."""
    out = []
    for p in all_providers():
        try:
            out.append(_normalise_diagnosis(p, p.diagnose()))
        except Exception as e:  # noqa: BLE001
            name = _provider_name(p)
            out.append({"name": name, "provider": name, "available": False,
                        "reason": f"diagnose_error:{type(e).__name__}"})
    sel = select()
    selected = _provider_name(sel) if sel else None
    return {"available": bool(sel), "providers": out, "selected": selected,
            "priority": ["cosyvoice", "melotts", "gpt_sovits", "windows_sapi", "macos_say"]}
