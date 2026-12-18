"""Demo of goal normalization + candidate find/rank + ambiguous candidates.
Run: python scripts/demo_candidates.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.agent import executor, goal_normalizer
from app.browser import service

FIXTURE = (Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "test_page.html").as_uri()


def run(name, args=None):
    return executor.run_tool(name, args or {})


def main() -> int:
    print("== normalized goal ==")
    g = goal_normalizer.normalize("幫我打開 YouTube 播放 2026 的抖音流行音樂")
    print(json.dumps(g, ensure_ascii=False))

    if not service.execute("warm", timeout=30).get("success"):
        print("Chromium unavailable.")
        return 2
    run("browser_navigate", {"url": FIXTURE})
    run("browser_snapshot", {"max_elements": 300})

    print("\n== find_candidates (case A: 立即觀看) ==")
    fc = run("browser_find_candidates",
             {"intent": "play_media", "query": "立即觀看", "roles": ["link"], "max_candidates": 10})
    print(json.dumps({"confidence": fc.data.get("confidence"),
                      "needs_clarification": fc.data.get("needs_clarification"),
                      "excluded_count": fc.data.get("excluded_count"),
                      "ranked": fc.data.get("ranked")}, ensure_ascii=False))

    print("\n== ambiguous_element format ==")
    snap = run("browser_snapshot", {"max_elements": 300})
    apply_btn = next((e for e in snap.data["elements"]
                      if e["role"] == "button" and (e["name"] or "") == "套用"), None)
    service.execute("strip_refs", timeout=10)
    amb = run("browser_click", {"target_ref": apply_btn["ref"], "revision": snap.data["revision"]})
    print(json.dumps({"success": amb.success, "error_type": amb.error_type,
                      "candidate_count": amb.data.get("candidate_count"),
                      "recommended_action": amb.data.get("recommended_action"),
                      "candidates": amb.data.get("candidates")}, ensure_ascii=False))

    pick = run("browser_click_candidate", {"candidate_id": amb.data["candidates"][1]["candidate_id"]})
    print("\n== click_candidate result ==")
    print(json.dumps({"success": pick.success, "verified": pick.verified,
                      "evidence": pick.verification_evidence}, ensure_ascii=False))
    service.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
