"""Tool integration-test evidence manifest.

Exposure to the LLM requires PROVEN integration-test evidence, not a hand-set
boolean. This module reads/writes `tool_contract_manifest.json` at the project
root (shipped with releases). Entries are written by the actual integration
tests; the contract validator checks for a passing entry that matches the
current app version.
"""

from __future__ import annotations

import json
from typing import Optional

from app import __version__, paths

_MANIFEST = paths.PROJECT_ROOT / "tool_contract_manifest.json"
_cache: Optional[dict] = None


def load() -> dict:
    global _cache
    if _cache is None:
        try:
            _cache = json.loads(_MANIFEST.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            _cache = {"app_version": "", "tools": []}
    return _cache


def reload() -> dict:
    global _cache
    _cache = None
    return load()


def has_passing_test(tool_name: str, app_version: Optional[str] = None) -> bool:
    data = load()
    version = app_version or __version__
    for e in data.get("tools", []):
        if (e.get("tool_name") == tool_name and e.get("passed")
                and e.get("app_version") == version):
            return True
    return False


def record(entries: list[dict]) -> None:
    """Merge integration-test results into the manifest (dedup by tool+test)."""
    from datetime import datetime, timezone

    data = load()
    data["app_version"] = __version__
    existing = {(e["tool_name"], e["test_name"]): e for e in data.get("tools", [])}
    stamp = datetime.now(timezone.utc).isoformat()
    for e in entries:
        e = dict(e)
        e.setdefault("timestamp", stamp)
        e["app_version"] = __version__
        existing[(e["tool_name"], e["test_name"])] = e
    data["tools"] = list(existing.values())
    _write(json.dumps(data, ensure_ascii=False, indent=2))
    reload()


def _write(text: str, tries: int = 6) -> None:
    """Whole or not at all, and again when another program holds the file for a
    moment: a release check failed on 「Invalid argument」 opening the manifest after
    the tool under test had passed every check (2026-11-04)."""
    import time

    from app.files import atomic

    for attempt in range(tries):
        try:
            atomic.write_text(_MANIFEST, text)
            return
        except OSError:
            if attempt == tries - 1:
                raise
            time.sleep(0.25 * (attempt + 1))
