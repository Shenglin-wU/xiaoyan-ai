"""Phase 3, M7: how results change the coming week - a fictional, labelled demonstration.

    .venv\\Scripts\\python scripts\\phase3_m7_performance_demo.py [--keep]

A throwaway data folder, mock time, the mock platform and the simulated AI writer. No
network, no AI, nothing published for real. All numbers are FICTIONAL.

  days 1-12   the account posts every morning (evergreen topics of its three pillars)
  day 13      the week is planned (before)
              fictional results arrive: 「居家節能」 does well, 「天氣與生活」 keeps doing
              badly, 「電費小知識」 is ordinary; some typed in by the owner (manual), the
              rest simulated; a few readings lack saves or views; one is entered twice
              the week is planned again (after) - what changed, why, and what did not
  then        a second process reads everything back (persistence after a restart)

Report: runtime/benchmarks/phase3_m7_performance_demo.json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAY = "幫我經營 FB 粉專「生活好省電（示範）」，每天早上九點分享居家節能、電費小知識、天氣與生活，給一般家庭看，語氣親切，不要提政治"
PILLARS = [{"name": "居家節能", "keywords": ["節能", "省電"]}, {"name": "電費小知識", "keywords": ["電費"]},
           {"name": "天氣與生活", "keywords": ["天氣"]}, {"name": "家電保養", "keywords": ["家電"]}]
LEANING = {"居家節能": 1.7, "電費小知識": 1.0, "天氣與生活": 0.55, "家電保養": 1.0}      # fictional


def _env(data_root: Path) -> None:
    os.environ["XIAOYAN_DATA_ROOT"] = str(data_root)
    os.environ["XIAOYAN_ASSIGNMENT_PREVIEW"] = "1"
    sys.path.insert(0, str(ROOT))
    sys.stdout.reconfigure(encoding="utf-8")


def run(data_root: Path) -> dict:
    _env(data_root)
    from app.assignments import commands, engine, store
    from app.research.desk import calendar, sources
    from app.runtime import ai_budget
    from app.social import performance, research_link

    start = (engine.now_local() + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    a = commands.say(SAY)["assignment"]
    research = sources.normalise({"enabled": True, "pillars": PILLARS, "sources": []})
    store.update(a["id"], spec={"research": research, "writer": "simulated_ai", "topics": []},
                 created_at=start.timestamp() - 3600, resumed_at=start.timestamp() - 3600)
    engine.approve_auto_publish(a["id"], True, simulated=True)
    aid = a["id"]
    for d in range(12):
        day = start + timedelta(days=d)
        ai_budget.CLOCK = lambda t=day: (t + timedelta(hours=9)).timestamp()
        research_link.plan_calendar(store.get(aid), now=day.replace(hour=3))
        slot = day.replace(hour=9)
        engine.tick(slot - timedelta(minutes=50))
        engine.tick(slot + timedelta(minutes=1))
    published = [d for d in store.drafts(aid) if d.get("status") == engine.DONE]

    day13 = start + timedelta(days=12)
    owner_slot = (day13 + timedelta(days=4)).replace(hour=9).isoformat()
    research_link.set_owner_topic(store.get(aid), owner_slot, "社區節電比賽報名")
    research_link.plan_calendar(store.get(aid), now=day13.replace(hour=3))
    before_plan = research_link.load_calendar(aid)["entries"]
    before_view = performance.view(store.get(aid))

    # Fictional results: three typed in by the owner, the rest simulated; one entered twice.
    manual = sorted(published, key=lambda d: d["slot"])[:3]
    events = []
    entered = {}
    for d in manual:
        pillar = ((d.get("plan") or {}).get("calendar") or {}).get("pillar") or ""
        f = LEANING.get(pillar, 1.0)
        entered[d["id"]] = {"likes": int(40 * f), "comments": int(6 * f), "shares": int(4 * f), "views": int(800 * f)}
        r = performance.record(store.get(aid), d["id"], entered[d["id"]], source="manual", note="主人輸入（示範）")
        events.append(f"手動輸入 {d['slot'][5:10]}（{pillar}）：{'重複，沒有再存' if r['duplicate'] else '已存'}，沒有填收藏")
    again = performance.record(store.get(aid), manual[0]["id"], entered[manual[0]["id"]], source="manual")
    events.append("同一篇同樣的數字再輸入一次：" + ("判定重複，沒有重複計算" if again["duplicate"] else "被存了兩次（錯）"))
    sim = performance.simulate(store.get(aid), seed=13, leaning=LEANING)
    events.append(f"其餘 {sim['added']} 篇加入虛構的模擬數字")
    research_link.plan_calendar(store.get(aid), now=day13.replace(hour=3, minute=5))
    after_plan = research_link.load_calendar(aid)["entries"]
    v = performance.view(store.get(aid))
    effect = v["calendar_effect"] or {}

    locked_changed = [s for s, e in after_plan.items() if s in before_plan and before_plan[s].get("state") == "locked"
                      and before_plan[s].get("topic_id") != e.get("topic_id")]
    # A second process reads everything back: what was kept survives a restart.
    probe = ("import json,sys,os;sys.path.insert(0,r'%s');sys.stdout.reconfigure(encoding='utf-8');"
             "from app.assignments import store;from app.social import performance;"
             "v=performance.view(store.get(%d));print(json.dumps({'with_data':v['with_data'],'version':v['version'],"
             "'used':v['used']}))") % (ROOT, aid)
    env = {**os.environ, "XIAOYAN_DATA_ROOT": str(data_root), "XIAOYAN_ASSIGNMENT_PREVIEW": "1"}
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)
    reread = json.loads(out.stdout.strip().splitlines()[-1]) if out.returncode == 0 else {"error": out.stderr[-400:]}

    ab = _two_weeks_side_by_side(start + timedelta(days=30))
    if os.environ.get("M7_DEBUG"):
        for k, e in sorted(after_plan.items()):
            print(k[5:16], e.get("state"), e.get("title"), e.get("score"),
                  [(p["key"][:4], p["points"]) for p in e.get("parts") or []])
        for c in research_link.scored_candidates(store.get(aid))[:14]:
            sc = c.get("score") or {}
            print("  cand", c["title"], sc.get("total"), [(p["key"][:4], p["points"]) for p in sc.get("parts", [])])
    return {
        "fictional": True, "side_by_side": ab,
        "published": len(published), "events": events,
        "before_suggestions": [s["text"] for s in before_view["suggestions"]],
        "groups": {k: [{x: g[x] for x in ("name", "n", "shrunk", "confidence_zh", "verdict_zh")} for g in v["groups"][k]]
                   for k in ("pillar", "media_type", "time")},
        "suggestions": [{x: s[x] for x in ("text", "why", "applied", "decision")} for s in v["suggestions"]],
        "calendar_effect": effect,
        "checks": {"with_data": v["with_data"], "used_for_planning": v["used"],
                   "sources": v["sources"], "duplicate_refused": again["duplicate"],
                   "slots_swapped_by_results": effect.get("swapped", 0),
                   "max_swaps_allowed": calendar.MAX_RESULT_SWAPS,
                   "locked_slots_changed": locked_changed,
                   "owner_slot_kept": (after_plan.get(owner_slot) or {}).get("title") == "社區節電比賽報名",
                   "real_ai_spent": ai_budget.spent(), "reread_in_new_process": reread},
    }


def _two_weeks_side_by_side(start: datetime, days: int = 18) -> dict:
    """Two accounts with the same pillars and the same fictional results every day; one
    lets results steer the order of topics, the other does not. How many posts each pillar
    got from day 6 on (results steer only once 5 posts have numbers)."""
    from app.assignments import commands, engine, store
    from app.research.desk import sources
    from app.runtime import ai_budget
    from app.social import performance, research_link

    for old in store.all_assignments():
        engine.pause(old["id"], "示範第二段：先暫停")
    ids = {}
    for name, adjust in (("不調整", False), ("依成效調整", True)):
        a = commands.say(SAY.replace("生活好省電（示範）", f"生活好省電（示範・{name}）"))["assignment"]
        research = sources.normalise({"enabled": True, "pillars": PILLARS, "sources": []})
        store.update(a["id"], spec={"research": research, "writer": "simulated_ai", "topics": [],
                                    "performance_adjust": adjust},
                     created_at=start.timestamp() - 3600, resumed_at=start.timestamp() - 3600)
        engine.approve_auto_publish(a["id"], True, simulated=True)
        ids[name] = a["id"]
    for d in range(days):
        day = start + timedelta(days=d)
        ai_budget.CLOCK = lambda t=day: (t + timedelta(hours=9)).timestamp()
        for aid in ids.values():
            research_link.plan_calendar(store.get(aid), now=day.replace(hour=3))
        slot = day.replace(hour=9)
        engine.tick(slot - timedelta(minutes=50))
        engine.tick(slot + timedelta(minutes=1))
        for aid in ids.values():                       # the same fictional numbers for both
            performance.simulate(store.get(aid), leaning=LEANING, noise=0.0, drop_some=False)
    out = {}
    for name, aid in ids.items():
        sent = sorted((d for d in store.drafts(aid) if d.get("status") == engine.DONE), key=lambda d: d["slot"])
        later = [((d.get("plan") or {}).get("calendar") or {}).get("pillar") for d in sent[5:]]
        out[name] = {"posts_counted": len(later), "by_pillar": {p["name"]: later.count(p["name"]) for p in PILLARS},
                     "order": later}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    data_root = Path(tempfile.mkdtemp(prefix="xiaoyan_m7_"))
    try:
        out = run(data_root)
        print("（以下數字全部是虛構的示範資料）")
        for e in out["events"]:
            print("・", e)
        print("\n主軸成效：")
        for g in out["groups"]["pillar"]:
            print(f"  {g['name']}：{g['n']} 篇，約平常的 {g['shrunk']} 倍，{g['verdict_zh']}（{g['confidence_zh']}）")
        print("\n小言的建議：")
        for s in out["suggestions"]:
            print(f"  {'[已小幅調整]' if s['applied'] else '[建議]'} {s['text']}（{s['why']}）{s['decision']}")
        print("\n一週行事曆（成效更新前 → 後）：")
        for r in (out["calendar_effect"] or {}).get("rows", []):
            mark = "★" if r["by_results"] else ("·" if r["changed"] else " ")
            print(f"  {mark} {r['slot'][5:16].replace('T', ' ')} [{r['state_zh']}] {r['before'] or '—'} → {r['after'] or '—'}")
            if r["by_results"]:
                print(f"      {r['why']}")
        ranking = (out["calendar_effect"] or {}).get("ranking") or []
        if ranking:
            print("\n候選主題排名（有成效 → 名次；括號是沒有成效時的名次）：")
            for r in ranking:
                print(f"  {r['rank']:>2}（{r['rank_before']:>2}） {r['title']}  {r['score_before']} → {r['score']}  過去成效 {r['performance']}/5")
        print("\n同一份虛構成效，連續 18 天（第 6 天起）各主軸發了幾篇：")
        for name, row in out["side_by_side"].items():
            print(f"  {name}：{row['by_pillar']}")
            print(f"      {' → '.join(row['order'])}")
        print(json.dumps(out["checks"], ensure_ascii=False, indent=1))
        path = ROOT / "runtime" / "benchmarks" / "phase3_m7_performance_demo.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print("報告：", path)
    finally:
        if not args.keep:
            shutil.rmtree(data_root, ignore_errors=True)


if __name__ == "__main__":
    main()
