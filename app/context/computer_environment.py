"""Read-only personal computer environment understanding.

This module builds a safe, compact snapshot of what Xiaoyan can use on this
machine: installed app names, visible browser tabs, active window, built-in web
tools, and a generic task-to-tool capability map.

Privacy boundary: it does not read file contents, cookies, passwords, or full
browser history. Browser "habits" here mean the currently visible/known tabs and
safe domain labels, not a silent history scrape.
"""

from __future__ import annotations

from collections import Counter
from urllib.parse import urlparse
from typing import Any


_APP_CATEGORY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("browser", ("chrome", "edge", "firefox", "brave", "opera", "browser")),
    ("communication", ("line", "discord", "slack", "teams", "zoom", "skype", "telegram")),
    ("office", ("word", "excel", "powerpoint", "onenote", "office", "wps", "libreoffice")),
    ("design", ("photoshop", "illustrator", "figma", "canva", "lightroom", "xd")),
    ("media", ("spotify", "youtube", "vlc", "obs", "media player", "itunes")),
    ("development", ("visual studio", "vscode", "code", "pycharm", "git", "docker", "node")),
    ("files", ("explorer", "onedrive", "dropbox", "google drive")),
)


_WEB_TOOLS = [
    {
        "name": "web_search",
        "use_for": "Search public web information quickly without opening the browser.",
        "safe_for": ["news", "facts", "research", "tool discovery"],
    },
    {
        "name": "web_fetch",
        "use_for": "Read a public webpage returned by search as untrusted data.",
        "safe_for": ["article reading", "summaries", "source extraction"],
    },
    {
        "name": "weather",
        "use_for": "Fast forecast lookup, with Taiwan places handled locally first.",
        "safe_for": ["weather", "rain", "temperature"],
    },
    {
        "name": "taiwan_data",
        "use_for": "Taiwan-specific public data lookups.",
        "safe_for": ["Taiwan open data", "local references"],
    },
    {
        "name": "browser_read_page",
        "use_for": "Read a logged-in or dynamic page that web_fetch cannot access.",
        "safe_for": ["current page", "logged-in pages", "dynamic sites"],
    },
]


_TASK_ROUTES = [
    {
        "task": "open_or_control_local_app",
        "prefer": ["desktop_list_apps", "desktop_open_app", "desktop_snapshot"],
        "note": "Use installed local apps before searching the web.",
    },
    {
        "task": "public_research",
        "prefer": ["web_search", "web_fetch"],
        "note": "Search and read public pages without browser UI when possible.",
    },
    {
        "task": "logged_in_website_work",
        "prefer": ["browser_list_tabs", "browser_switch_tab", "browser_read_page", "browser_snapshot"],
        "note": "Use the user's normal browser for pages that require login.",
    },
    {
        "task": "ai_web_tool_operation",
        "prefer": ["computer_environment_snapshot", "browser_list_tabs", "browser_read_page",
                   "browser_snapshot", "browser_type", "browser_commit_action"],
        "note": "Operate visible AI/web tools through their visible interface: observe, fill, submit, wait, verify.",
    },
    {
        "task": "document_output",
        "prefer": ["create_document", "create_pdf", "create_spreadsheet", "create_presentation"],
        "note": "Create a real downloadable artifact in the requested format.",
    },
    {
        "task": "taiwan_local_query",
        "prefer": ["taiwan_data", "weather", "web_search", "web_fetch"],
        "note": "Prefer Taiwan-aware tools and official/public sources.",
    },
]


def _category(name: str) -> str:
    low = (name or "").lower()
    for cat, keys in _APP_CATEGORY_KEYWORDS:
        if any(k in low for k in keys):
            return cat
    return "other"


def _domain(url: str) -> str:
    try:
        host = urlparse(url or "").netloc.lower()
    except Exception:  # noqa: BLE001
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def installed_apps_snapshot(*, limit: int = 120, force_refresh: bool = False) -> dict[str, Any]:
    from app.desktop import installed_apps

    raw = installed_apps.scan(force=force_refresh)
    apps = []
    for rec in sorted(raw.values(), key=lambda r: (r.get("name") or "").lower()):
        name = str(rec.get("name") or "").strip()
        if not name:
            continue
        apps.append({
            "name": name,
            "category": _category(name),
            "source": rec.get("source", ""),
        })
    selected = apps[: max(1, min(int(limit or 120), 500))]
    counts = Counter(a["category"] for a in apps)
    return {
        "available": True,
        "count": len(apps),
        "returned": len(selected),
        "apps": selected,
        "categories": dict(sorted(counts.items())),
    }


def active_window_snapshot() -> dict[str, Any]:
    try:
        from app.desktop import service

        if not service.capability_ok():
            return {"available": False, "reason": "desktop_unavailable"}
        r = service.execute("get_active_window")
        if not r.get("success"):
            return {"available": False, "reason": r.get("error_type", "no_window")}
        return {
            "available": True,
            "title": r.get("title", ""),
            "process_name": r.get("process_name", ""),
            "observed_at": r.get("observed_at", ""),
        }
    except Exception as e:  # noqa: BLE001
        return {"available": False, "reason": f"{type(e).__name__}: {e}"}


def browser_snapshot(*, include_tabs: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {"available": False, "tabs": [], "domains": []}
    try:
        from app.browser import existing_browser_executor as uia

        win = uia.find_normal_browser_window()
        if win:
            out.update({
                "available": True,
                "browser": win.get("browser", ""),
                "window_title": win.get("window_title", ""),
            })
        if include_tabs:
            from app.browser import runtime_router

            r = runtime_router.execute("list_tabs", {}, timeout=8)
            if r.get("success"):
                tabs = []
                for tab in r.get("tabs", [])[:50]:
                    title = str(tab.get("title") or "").strip()
                    url = str(tab.get("url") or "").strip()
                    tabs.append({
                        "index": tab.get("index"),
                        "title": title[:160],
                        "domain": _domain(url) or tab.get("probable_domain", ""),
                        "active": bool(tab.get("active")),
                        "tab_ref": tab.get("tab_ref", ""),
                    })
                domains = sorted({t["domain"] for t in tabs if t.get("domain")})
                out.update({
                    "available": True,
                    "tabs_available": True,
                    "tab_count": len(tabs),
                    "tabs": tabs,
                    "domains": domains,
                    "full": bool(r.get("full")),
                })
            else:
                out.update({
                    "tabs_available": False,
                    "tab_error": r.get("error_type", "tabs_unavailable"),
                })
    except Exception as e:  # noqa: BLE001
        out["reason"] = f"{type(e).__name__}: {e}"
    return out


def tool_recommendations(task: str = "") -> list[dict[str, Any]]:
    q = (task or "").lower()
    ranked = list(_TASK_ROUTES)
    if any(k in q for k in ("ai", "chatgpt", "claude", "gemini", "canva", "notion",
                            "網頁工具", "ai工具", "產生圖片", "生成")):
        ranked.sort(key=lambda r: 0 if r["task"] == "ai_web_tool_operation" else 1)
    elif any(k in q for k in ("打開", "開啟", "啟動", "軟體", "app", "程式")):
        ranked.sort(key=lambda r: 0 if r["task"] == "open_or_control_local_app" else 1)
    elif any(k in q for k in ("pdf", "docx", "excel", "xlsx", "簡報", "文件", "報告")):
        ranked.sort(key=lambda r: 0 if r["task"] == "document_output" else 1)
    elif (any(k in q for k in ("天氣", "台灣", "房價", "實價", "行情", "地址", "在哪"))
          or _names_a_taiwan_place(q)):
        ranked.sort(key=lambda r: 0 if r["task"] == "taiwan_local_query" else 1)
    elif any(k in q for k in ("登入", "網站", "分頁", "瀏覽器", "facebook", "line", "591")):
        ranked.sort(key=lambda r: 0 if r["task"] == "logged_in_website_work" else 1)
    return ranked


def _names_a_taiwan_place(text: str) -> bool:
    """Any Taiwan place, from the gazetteer that already exists.

    This branch used to list 桃園, 台北 and 楊梅 by hand — the towns whoever wrote it
    happened to live near. A user in 高雄 or 花蓮 asking the same kind of question got
    a worse ranking for no reason. Forty places are already on file; asking them costs
    nothing and treats everyone the same.
    """
    try:
        from app.research import tw_places

        return any(name in (text or "") for name in tw_places.TW_PLACES)
    except Exception:  # noqa: BLE001 - a ranking hint must never break a snapshot
        return False


def snapshot(*, include_apps: bool = True, include_browser: bool = True,
             include_tabs: bool = True, app_limit: int = 120,
             force_refresh: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "privacy": {
            "reads_file_contents": False,
            "reads_browser_history": False,
            "reads_passwords_or_cookies": False,
        },
        "active_window": active_window_snapshot(),
        "web_tools": list(_WEB_TOOLS),
        "task_routes": list(_TASK_ROUTES),
    }
    if include_apps:
        data["installed_apps"] = installed_apps_snapshot(limit=app_limit, force_refresh=force_refresh)
    if include_browser:
        data["browser"] = browser_snapshot(include_tabs=include_tabs)
        try:
            from app.context import browser_habits

            saved = browser_habits.load_saved_index()
            if saved:
                data["browser_habits_index"] = saved
        except Exception:  # noqa: BLE001
            pass
    return data


def recommend(task: str = "") -> dict[str, Any]:
    out = {
        "task": task,
        "recommendations": tool_recommendations(task),
        "available_web_tools": list(_WEB_TOOLS),
    }
    try:
        from app.context import browser_habits

        saved = browser_habits.load_saved_index()
        if saved:
            out["authorized_browser_habits"] = saved
    except Exception:  # noqa: BLE001
        pass
    return out
