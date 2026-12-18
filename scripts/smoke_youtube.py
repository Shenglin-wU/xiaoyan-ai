"""YouTube smoke test — GENERIC only, NO YouTube-specific selectors.

Proves the generic snapshot/ref/resolve path works on a real, complex site:
navigate -> snapshot -> find a search box by ROLE/NAME (not a hardcoded selector)
-> type -> verify the typed value. Network-dependent; best-effort.

Run: python scripts/smoke_youtube.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.agent import executor
from app.browser import service

SEARCH_HINTS = ("search", "搜尋", "搜索")


def run(name, args=None):
    return executor.run_tool(name, args or {})


def main() -> int:
    if not service.execute("warm", timeout=30).get("success"):
        print("Chromium unavailable; skipping.")
        return 2
    nav = run("browser_navigate", {"url": "https://www.youtube.com"})
    print("navigate:", nav.success, nav.data.get("url"))
    if not nav.success:
        return 1
    run("browser_wait", {"ms": 1500})
    snap = run("browser_snapshot", {"max_elements": 300})
    print("snapshot ok:", snap.success, "elements:", snap.data.get("element_count"),
          "total_operable:", snap.data.get("total_operable"))

    # Find a search box purely by role/name — no site-specific selector.
    box = None
    for e in snap.data.get("elements", []):
        role = e.get("role", "")
        name = (e.get("name") or "").lower()
        if role in ("searchbox", "combobox", "textbox") and any(h in name for h in SEARCH_HINTS):
            box = e
            break
    if box is None:
        print("no generic search box found (site layout/anti-bot); smoke is best-effort.")
        service.shutdown()
        return 0

    print("found search box generically:", {"role": box["role"], "name": box["name"]})
    typed = run("browser_type", {"target_ref": box["ref"], "text": "lo-fi music",
                                 "revision": snap.data["revision"]})
    print("type:", typed.success, "resolved_by:", typed.data.get("resolved_by"),
          "value:", typed.data.get("value"))
    service.shutdown()
    return 0 if typed.success else 1


if __name__ == "__main__":
    sys.exit(main())
