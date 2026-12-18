"""Tool permission matrix (通用 Agent 核心 §三) — which tool CAPABILITIES a task of a
given type may use, so tasks can't cross-contaminate (a Facebook post never plays
YouTube; a YouTube task never publishes; a real-price query never touches media).

Capability is derived from the tool NAME generically (no per-tool hard-coding beyond
the prefix map). The matrix lists FORBIDDEN capabilities per task type; everything else
is allowed (we restrict cross-domain misuse, not normal operation). Pure + testable.
"""

from __future__ import annotations

# Task types (align with target_resolver.task_type / action stages).
MEDIA_PLAY = "media_play"
SOCIAL_POST = "social_post"
REAL_PRICE_QUERY = "real_price_query"
WEB_QUERY = "web_query"
FILE_TASK = "file_task"
GENERAL = "general"

# Capabilities.
MEDIA = "media"
EXTERNAL_COMMIT = "external_commit"   # publish / send / submit a social/external post
COMPOSE = "compose"                   # open/fill a social composer
QUERY = "query"                       # query-form fill
FILE = "file"
BROWSER = "browser"
DESKTOP = "desktop"
UNBOUND_TEXT_INPUT = "unbound_text_input"
OTHER = "other"

# task_type -> capabilities it must NOT use.
# This is a coarse task-isolation wall, not a replacement for safety.evaluate.
# Safety still owns risk/confirmation, but this prevents obvious cross-task drift
# before dispatch: a social post cannot suddenly play media; a media task cannot
# publish; a real-price or web query cannot perform external commits.
_FORBIDDEN = {
    MEDIA_PLAY: {EXTERNAL_COMMIT, COMPOSE, UNBOUND_TEXT_INPUT},
    SOCIAL_POST: {MEDIA},
    REAL_PRICE_QUERY: {MEDIA, EXTERNAL_COMMIT, COMPOSE},
    WEB_QUERY: {EXTERNAL_COMMIT},
    FILE_TASK: {MEDIA, EXTERNAL_COMMIT, COMPOSE},
    GENERAL: set(),
}

# Map a task_type alias (e.g. play_media) to the canonical key.
_ALIASES = {"play_media": MEDIA_PLAY, "social_post": SOCIAL_POST,
            "content_task": SOCIAL_POST, "real_price_query": REAL_PRICE_QUERY,
            "maps_query": WEB_QUERY, "web_query": WEB_QUERY, "compose_email": SOCIAL_POST,
            "send_message": SOCIAL_POST, "form_fill": WEB_QUERY}


def normalize_task_type(task_type: str) -> str:
    t = task_type or GENERAL
    return _ALIASES.get(t, t if t in _FORBIDDEN else GENERAL)


def declared_capability(tool_name: str) -> str:
    """The capability a tool EXPLICITLY declares on its ToolSpec (Module E2), or
    "" when none is declared / the tool isn't registered. Lazy registry lookup so
    this module stays import-light."""
    try:
        from app.tools import registry

        spec = registry.get(tool_name)
        return (getattr(spec, "capability_category", "") or "") if spec else ""
    except Exception:  # noqa: BLE001
        return ""


def resolve_capability(tool_name: str) -> str:
    """Prefer the tool's explicit declaration; fall back to name inference."""
    return declared_capability(tool_name) or capability_of(tool_name)


def capability_of(tool_name: str) -> str:
    n = (tool_name or "").lower()
    if "media" in n or n.endswith(".play") or n == "play" or "play_media" in n:
        return MEDIA
    if "commit" in n or "publish" in n or "send_post" in n:
        return EXTERNAL_COMMIT
    if "composer" in n or "compose" in n or "fill_editor" in n or "fill_composer" in n:
        return COMPOSE
    if "query_form" in n or n == "real_price" or "real_price" in n:
        return QUERY
    if n.startswith("file_") or n.startswith("file."):
        return FILE
    if n.startswith("desktop_") or n.startswith("desktop."):
        return DESKTOP
    if n.startswith("browser_") or n.startswith("browser."):
        return BROWSER
    return OTHER


def is_allowed(task_type: str, tool_name: str) -> bool:
    tt = normalize_task_type(task_type)
    return resolve_capability(tool_name) not in _FORBIDDEN.get(tt, set())


def forbidden_reason(task_type: str, tool_name: str) -> str:
    return (f"tool_not_allowed_for_task:{normalize_task_type(task_type)}:"
            f"{resolve_capability(tool_name)}")


def allowed_capabilities(task_type: str) -> set[str]:
    tt = normalize_task_type(task_type)
    allcaps = {MEDIA, EXTERNAL_COMMIT, COMPOSE, QUERY, FILE, BROWSER, DESKTOP,
               UNBOUND_TEXT_INPUT, OTHER}
    return allcaps - _FORBIDDEN.get(tt, set())
