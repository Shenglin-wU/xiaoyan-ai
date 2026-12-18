"""User-editable execution rules (local, per-machine).

Natural-language guidance the user WRITES to teach 小言 how to judge — e.g. how to tell
their own posts apart from others', and when to click 'see more'. This is NOT learned/
internalized; it is a rules FILE read fresh on every run and injected into the vision
prompt as guidance. Stored on THIS machine only (runtime/user_rules/), so it is
cross-user isolated by nature — another person's 小言 can't read your rules.

Never code, never a selector — just the user's words. Safe-degrades to "" when absent or
unreadable so it can only ever ADD guidance, never block the flow.
"""

from __future__ import annotations

from pathlib import Path

from app import paths
from app.logging_setup import get_logger

logger = get_logger("app.agent.user_rules")

STYLE_LEARNING = "style_learning"
_MAX = 4000   # a teaching note, not a document


def _dir() -> Path:
    d = paths.DATA_ROOT / "user_rules"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _path(name: str) -> Path:
    safe = "".join(c for c in (name or STYLE_LEARNING) if c.isalnum() or c in "_-") or STYLE_LEARNING
    return _dir() / f"{safe}.txt"


def get_rules(name: str = STYLE_LEARNING) -> str:
    """The user's rules text, or '' when none/unreadable (never raises)."""
    try:
        p = _path(name)
        return p.read_text(encoding="utf-8").strip() if p.exists() else ""
    except Exception as e:  # noqa: BLE001
        logger.warning("user_rules read failed: %s", e)
        return ""


def set_rules(text: str, name: str = STYLE_LEARNING) -> str:
    """Persist the user's rules (trimmed, capped). Returns the stored text ('' on error)."""
    try:
        t = (text or "").strip()[:_MAX]
        _path(name).write_text(t, encoding="utf-8")
        return t
    except Exception as e:  # noqa: BLE001
        logger.warning("user_rules write failed: %s", e)
        return ""


def get_style_rules() -> str:
    return get_rules(STYLE_LEARNING)
