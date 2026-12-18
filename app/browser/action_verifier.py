"""Action verifier (開發指令: 低資源本機瀏覽器 §十二.3).

Canonical post-action verification for the local controller: did the page change
after a click, and is media actually playing? Media verification reuses the single
strengthened multi-signal path (Windows audio session + Vision player_state +
screenshot frame change), so there is one source of truth. Page-change is judged
from a real title change. No network/GPU required for the frame + audio signals.
"""

from __future__ import annotations

from typing import Any


def window_title(handle: str) -> str:
    try:
        from app.browser import existing_browser_executor as uia_exec

        return uia_exec.verify_foreground(handle).get("window_title", "")
    except Exception:  # noqa: BLE001
        return ""


def verify_page_changed(handle: str, before_title: str) -> dict[str, Any]:
    after = window_title(handle)
    changed = bool(after and after != before_title)
    return {"changed": changed, "before": before_title, "after": after,
            "evidence": ["window_title_changed"] if changed else []}


def verify_playback() -> dict[str, Any]:
    """Real multi-signal media verification (one source of truth). Returns
    {verified, evidence, ...}; works offline (frame + audio need no network/GPU)."""
    from app.browser import runtime_router as rr

    try:
        r = rr._verify_media({})  # noqa: SLF001 — single source of truth
        return {"verified": bool(r.get("verified")), "evidence": r.get("evidence", []),
                "player_state": r.get("player_state"), "audio": r.get("audio")}
    except Exception as e:  # noqa: BLE001
        return {"verified": False, "evidence": [], "error_type": f"verify_error:{type(e).__name__}"}
