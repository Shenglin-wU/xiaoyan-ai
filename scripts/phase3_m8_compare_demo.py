"""Phase 3 M8-A: rules vs the SIMULATED AI editor on fictional material.

    .venv\\Scripts\\python scripts\\phase3_m8_compare_demo.py

The 「AI」 here is a local stand-in (app/social/ai_editor.stand_in): rules in the AI's
answer format. This shows where an AI's reading plugs in and how it is checked - it is NOT
a measurement of what a real model would do. No network, no model, nothing published.

Report: runtime/benchmarks/phase3_m8_compare_demo.json
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ST_ZH = {"ready": "可以規劃", "needs_review": "要你看過", "rejected": "不採用"}


def run(data_root: Path) -> dict:
    os.environ["XIAOYAN_DATA_ROOT"] = str(data_root)
    os.environ["XIAOYAN_ASSIGNMENT_PREVIEW"] = "1"
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "tests"))
    sys.stdout.reconfigure(encoding="utf-8")
    import m8_fixture as fx

    from app.assignments import commands, engine, store
    from app.research.desk import calendar, ideas
    from app.runtime import ai_budget
    from app.social import ai_editor, editorial_memory, research_link

    a = commands.say("幫我經營 FB 粉專「示範省電（虛構）」，每天早上九點分享居家節能、電費小知識、天氣與生活，給一般家庭看")["assignment"]
    store.update(a["id"], spec={"research": fx.research_spec(), "editor": "simulated_ai"})
    for p in fx.PILLARS:
        editorial_memory.approve_category(a["id"], f"{p['name']}|時事", simulated=True)
    editorial_memory.note_published(a["id"], {"plan": {"topic": "冰箱溫度怎麼設最省電", "angle": "實用小技巧"},
                                              "slot": (engine.now_local() - timedelta(days=2)).replace(
                                                  hour=9, minute=0, second=0, microsecond=0).isoformat(),
                                              "text": "冰箱的事"})
    fx.install(store.get(a["id"]), date.today(), retrieved_at=time.time())
    a = store.get(a["id"])
    rules = research_link._discover(a, research_link.sources.profile_for_assignment(a))
    ai = ai_editor.apply(a, rules)
    by = {c["id"]: c for c in ai}
    topics_cmp = [{"title": c["title"], "rules": ST_ZH[c["status"]], "ai": ST_ZH[by[c["id"]]["status"]],
                   "why": by[c["id"]].get("rejected_reason") or "；".join((by[c["id"]].get("review_reasons") or [])[-1:]),
                   "urgent": bool(by[c["id"]].get("urgent")), "act_by": by[c["id"]].get("act_by") or ""} for c in rules]
    u = ai_editor.load(a["id"])
    week = ai_editor.compare(a)

    # The "too late" case: a calendar already planned with evergreen posts; an important,
    # time-sensitive story arrives whose rule score is not 15 points better than them.
    now = datetime(2026, 11, 16, 8, 0)
    slots = [now.replace(hour=9) + timedelta(days=d) for d in range(7)]
    prof = {"pillars": fx.PILLARS, "audience": "一般家庭", "avoid": []}
    ever = ideas.evergreen(prof, {"published": []}, date(2026, 11, 16))
    news = {"id": "late", "kind": "news", "title": "（示範）電價新制本週五生效", "pillar": "電費小知識",
            "category": "電費小知識|時事", "status": "ready", "fit": 2, "newest": "2026-11-16", "last_day": "2026-11-19",
            "evidence": {"strength": "中", "newest_age_days": 1}, "explain": {"goal": "x", "audience": ""}}
    kw = dict(now=now, recent_subjects=[], approved_categories={"電費小知識|時事"}, prepared={})
    first, _ = calendar.plan(slots, ever, {}, **kw)
    prev = {e["slot"]: e for e in first}
    by_rules, _ = calendar.plan(slots, ever + [news], prev, **kw)
    marked = {**news, "urgent": True, "act_by": "2026-11-18", "ai": {"label": "模擬 AI 編輯", "relevance": 9, "why": "官方公告，週五生效"}}
    by_ai, _ = calendar.plan(slots, ever + [marked], prev, **kw)
    when = lambda es: next((e["slot"][5:10] for e in es if e.get("topic_id") == "late"), "沒有排進這一週")  # noqa: E731
    return {"simulated": True, "label": ai_editor.LABELS["simulated_ai"], "topics": topics_cmp,
            "events": [{k: ev[k] for k in ("title", "refs", "relevance", "important", "time_sensitive", "act_by", "repeats")}
                       | {"facts": len(ev["facts"]), "unsupported": len(ev["unsupported"]), "conflicts": len(ev["conflicts"])}
                       for ev in u["result"]["events"]],
            "injection_seen": u["result"]["injection_seen"], "week": week["rows"],
            "too_late_case": {"rules": when(by_rules), "simulated_ai": when(by_ai), "deadline": "11-18",
                              "locked_first_day_kept": by_ai[0]["topic_id"] == first[0]["topic_id"]},
            "real_ai_spent": ai_budget.spent(), "simulated_requests": ai_budget.summary()["simulated"]["requests"]}


def main() -> None:
    data_root = Path(tempfile.mkdtemp(prefix="xiaoyan_m8_cmp_"))
    try:
        out = run(data_root)
        print(f"（「AI」是{out['label']}；不是真的模型的表現）\n")
        for t in out["topics"]:
            mark = "→" if t["rules"] != t["ai"] else " "
            print(f"  {t['title'][:24]:<24} 規則：{t['rules']:<5} {mark} 模擬 AI：{t['ai']:<5}{' ★重要，最晚 ' + t['act_by'][5:] if t['urgent'] else ''}")
            if t["rules"] != t["ai"]:
                print(f"      {t['why'][:90]}")
        print("\n  被移除指令的資料：", out["injection_seen"])
        tl = out["too_late_case"]
        print(f"\n重要新聞（最晚 {tl['deadline']} 要發）：規則排在 {tl['rules']}；模擬 AI 排在 {tl['simulated_ai']}；"
              f"24 小時內鎖定的第一天{'沒有變' if tl['locked_first_day_kept'] else '被改了（錯）'}")
        print("真的 AI 花費：", out["real_ai_spent"], "；模擬請求：", out["simulated_requests"])
        path = ROOT / "runtime" / "benchmarks" / "phase3_m8_compare_demo.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print("報告：", path)
    finally:
        shutil.rmtree(data_root, ignore_errors=True)


if __name__ == "__main__":
    main()
