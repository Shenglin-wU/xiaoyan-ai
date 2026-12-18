"""Computer environment tools.

Read-only tools that let the model understand the user's machine before acting:
installed apps, visible browser tabs, built-in web tools, and task routing hints.
"""

from __future__ import annotations

from app.context import browser_habits
from app.context import computer_environment as env
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    return True


def _snapshot(payload: dict) -> ToolResult:
    data = env.snapshot(
        include_apps=bool(payload.get("include_apps", True)),
        include_browser=bool(payload.get("include_browser", True)),
        include_tabs=bool(payload.get("include_tabs", True)),
        app_limit=int(payload.get("app_limit") or 120),
        force_refresh=bool(payload.get("force_refresh", False)),
    )
    app_count = (data.get("installed_apps") or {}).get("count")
    tab_count = (data.get("browser") or {}).get("tab_count")
    bits = []
    if app_count is not None:
        bits.append(f"{app_count} installed apps")
    if tab_count is not None:
        bits.append(f"{tab_count} visible browser tabs")
    summary = "Computer environment snapshot ready: " + ", ".join(bits or ["basic context"])
    return results.ok(summary, data, executed=True, verified=True,
                      verification_evidence=["environment_snapshot_built"])


def _recommend(payload: dict) -> ToolResult:
    task = str(payload.get("task") or payload.get("query") or "")
    data = env.recommend(task)
    first = (data["recommendations"] or [{}])[0]
    summary = f"Recommended route: {first.get('task', 'general')}"
    return results.ok(summary, data, executed=True, verified=True,
                      verification_evidence=["environment_route_recommended"])


def _browser_habits(payload: dict) -> ToolResult:
    include_history = bool(payload.get("include_history", False))
    data = browser_habits.build_index(
        include_bookmarks=bool(payload.get("include_bookmarks", True)),
        include_history=include_history,
        include_current_tabs=bool(payload.get("include_current_tabs", True)),
        history_days=int(payload.get("history_days") or 30),
        max_items=int(payload.get("max_items") or 120),
        save=bool(payload.get("save", True)),
    )
    parts = [
        f"{data['counts'].get('bookmarks', 0)} bookmarks",
        f"{data['counts'].get('current_tabs', 0)} current tabs",
    ]
    if include_history:
        parts.append(f"{data['counts'].get('history_items', 0)} summarized history items")
    return results.ok("Browser habits index built: " + ", ".join(parts),
                      data, executed=True, verified=True,
                      verification_evidence=["browser_habits_index_built"])


def _m_snapshot(args: dict) -> dict:
    return {
        "include_apps": args.get("include_apps", True),
        "include_browser": args.get("include_browser", True),
        "include_tabs": args.get("include_tabs", True),
        "app_limit": args.get("app_limit", 120),
        "force_refresh": args.get("force_refresh", False),
    }


def _m_recommend(args: dict) -> dict:
    return {"task": args.get("task") or args.get("query") or ""}


def _m_browser_habits(args: dict) -> dict:
    return {
        "include_bookmarks": args.get("include_bookmarks", True),
        "include_history": args.get("include_history", False),
        "include_current_tabs": args.get("include_current_tabs", True),
        "history_days": args.get("history_days", 30),
        "max_items": args.get("max_items", 120),
        "save": args.get("save", True),
    }


register(ToolSpec(
    name="computer_environment_snapshot",
    description=(
        "Read a safe snapshot of this computer environment: installed app names/categories, "
        "active window, visible browser tabs/domains when available, built-in web tools, "
        "and generic task routing hints. It does not read files, cookies, passwords, or "
        "full browser history."
    ),
    parameters_schema={"type": "object", "properties": {
        "include_apps": {"type": "boolean"},
        "include_browser": {"type": "boolean"},
        "include_tabs": {"type": "boolean"},
        "app_limit": {"type": "integer"},
        "force_refresh": {"type": "boolean"},
    }},
    handler=_snapshot, capability=_available, payload_mapper=_m_snapshot,
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
    capability_category="other",
))

register(ToolSpec(
    name="browser_habits_index",
    description=(
        "Build an owner-authorized browser habits index from bookmarks, current visible "
        "tabs, and optionally summarized history. It returns safe domain/page summaries "
        "only; it never reads cookies, passwords, form data, cache, or page contents. "
        "Use include_history only when the user explicitly authorized browser history."
    ),
    parameters_schema={"type": "object", "properties": {
        "include_bookmarks": {"type": "boolean"},
        "include_history": {"type": "boolean"},
        "include_current_tabs": {"type": "boolean"},
        "history_days": {"type": "integer"},
        "max_items": {"type": "integer"},
        "save": {"type": "boolean"},
    }},
    handler=_browser_habits, capability=_available, payload_mapper=_m_browser_habits,
    risk_level="medium", state=STABLE, has_integration_test=True, domain="system",
    capability_category="other",
))

register(ToolSpec(
    name="computer_tool_recommend",
    description=(
        "Given a user task, recommend whether Xiaoyan should use local apps, web_search/"
        "web_fetch, browser tabs, Taiwan data tools, or document artifact tools first."
    ),
    parameters_schema={"type": "object", "properties": {
        "task": {"type": "string"},
        "query": {"type": "string"},
    }},
    handler=_recommend, capability=_available, payload_mapper=_m_recommend,
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
    capability_category="other",
))
