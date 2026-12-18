"""Real-machine demo of the reworked snapshot -> ref -> resolve -> click path.

Prints: a registry descriptor example, a successful click (resolved_by +
verification evidence), and a stale-ref attempt (fast, no 8s wait).
Run: python scripts/demo_resolution.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.agent import executor
from app.browser import service

FIXTURE = (Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "test_page.html").as_uri()


def run(name, args=None):
    return executor.run_tool(name, args or {})


def main() -> int:
    warm = service.execute("warm", timeout=30)
    if not warm.get("success"):
        print("Chromium unavailable:", warm.get("error_type"))
        return 2

    run("browser_navigate", {"url": FIXTURE})
    snap = run("browser_snapshot", {"max_elements": 300})
    print("== snapshot ==")
    print(json.dumps({k: snap.data.get(k) for k in
                      ("revision", "element_count", "total_operable", "truncated", "frame_count")},
                     ensure_ascii=False))

    # Registry descriptor example (internal record incl. token/tag/id/frame).
    reg = service.get_worker()._registry  # demo only
    search_ref = next((e["ref"] for e in snap.data["elements"] if e["role"] == "searchbox"), None)
    rec = reg.resolve(search_ref, snap.data["revision"]) if search_ref else None
    print("\n== ref registry example (searchbox) ==")
    if rec:
        print(json.dumps({k: rec.get(k) for k in
                          ("ref", "revision", "role", "name", "tag", "id", "href",
                           "data", "frame_index", "token")}, ensure_ascii=False))

    # Successful click with evidence.
    btn = next((e for e in snap.data["elements"]
                if e["role"] == "button" and (e["name"] or "") == "項目 100"), None)
    res = run("browser_click", {"target_ref": btn["ref"], "revision": snap.data["revision"]})
    print("\n== click success (100th element) ==")
    print(json.dumps({"success": res.success, "resolved_by": res.data.get("resolved_by"),
                      "verified": res.verified, "evidence": res.verification_evidence},
                     ensure_ascii=False))

    # Stale ref: navigate again (revision bumps), reuse the OLD ref -> fast stale.
    old_ref, old_rev = snap.data["elements"][0]["ref"], snap.data["revision"]
    run("browser_navigate", {"url": FIXTURE})
    t0 = time.monotonic()
    stale = run("browser_click", {"target_ref": old_ref, "revision": old_rev})
    elapsed = time.monotonic() - t0
    print("\n== stale ref attempt ==")
    print(json.dumps({"success": stale.success, "error_type": stale.error_type,
                      "needs_new_snapshot": stale.data.get("needs_new_snapshot"),
                      "elapsed_ms": int(elapsed * 1000)}, ensure_ascii=False))

    service.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
