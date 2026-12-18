"""Process-wide desktop service facade.

The single entry every desktop tool calls. Nothing else owns the desktop
drivers. Mirrors browser.service so the loop/tools treat desktop and browser
uniformly. Health is a real capability check (Win32 reachable + a foreground
window query succeeds).
"""

from __future__ import annotations

from app import hostos


def _worker():
    """The per-OS desktop driver. macOS → AppleScript worker; everything else → Win32 worker.
    Selected here so callers never branch on platform."""
    if hostos.is_mac():
        from app.desktop import macos_worker
        return macos_worker
    from app.desktop import worker
    return worker


def available() -> bool:
    return _worker().available()


def execute(command: str, payload: dict | None = None) -> dict:
    return _worker().execute(command, payload or {})


def health() -> dict:
    if not available():
        return {"ok": False, "reason": "desktop_unavailable"}
    probe = _worker().execute("list_windows", {"max_windows": 1})
    return {"ok": bool(probe.get("success")), "reason": probe.get("error_type", "")}


def capability_ok() -> bool:
    return health().get("ok", False)
