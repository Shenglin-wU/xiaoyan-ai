"""Phase 3, M3-M4: fourteen days of planning without the owner giving any topic.

    .venv\\Scripts\\python scripts\\phase3_calendar_14_days.py [--keep]

A throwaway data folder, mock time, local fixture websites (a government feed and a media
feed whose material changes every day), the mock platform, the simulated AI writer. No
network, no AI, nothing published for real. Each day: collect at 03:00, plan the week,
prepare at 08:10, publish at 09:01. On the way:
  day 2   the simulation agrees to news topics for the pillars (as a test, never the owner)
  day 5   major news (an official notice + two media) appears
  day 8   every source fails
  day 10  the owner chooses the topic for day 12 themselves
Checks: a topic every day, none twice, the next 24 hours never changed, the owner's slot
kept, the week's mix (news at most half, at least one evergreen, no pillar twice in a
row), no AI spent. Report: runtime/benchmarks/phase3_calendar_14_days.json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOV = "https://www.energy-demo.gov.tw/rss.xml"
MEDIA = "https://media-demo.example.com/feed.xml"
SAY = "幫我經營 FB 粉專「生活好省電（模擬）」，每天早上九點分享居家節能、電費小知識、天氣與生活，給一般家庭看，語氣親切，不要提政治"
PILLARS = [{"name": "居家節能", "keywords": ["節能", "省電", "冷氣", "家電", "冰箱", "照明"]},
           {"name": "電費小知識", "keywords": ["電費", "電價", "用電", "電表"]},
           {"name": "天氣與生活", "keywords": ["天氣", "氣溫", "寒流", "降雨", "鋒面", "低溫"]}]
DAILY = ["冰箱溫度設定與省電", "LED 照明更換補助說明", "寒流來襲保暖用電安全", "電表讀數怎麼看",
         "夏季電價與非夏月差別", "冷氣保養季節提醒", "家電待機耗電調查", "鋒面過境注意降雨", "節能標章怎麼辨認",
         "電費帳單常見問題", "低溫特報與居家保暖", "節能家電汰換流程", "用電高峰時段說明", "冷氣濾網清洗教學"]


def _env(data_root: Path) -> None:
    os.environ["XIAOYAN_DATA_ROOT"] = str(data_root)
    os.environ["XIAOYAN_ASSIGNMENT_PREVIEW"] = "1"
    sys.path.insert(0, str(ROOT))
    sys.stdout.reconfigure(encoding="utf-8")


def run(data_root: Path, start_date: str = "") -> dict:
    _env(data_root)
    from app.assignments import commands, engine, store
    from app.research.desk import calendar, fetch, sources
    from app.runtime import ai_budget
    from app.social import editorial_memory, mock_platform, research_link

    start = (datetime.fromisoformat(start_date).replace(tzinfo=engine.tz()) if start_date
             else (engine.now_local() + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0))
    state = {"day": 1, "down": False}

    def rss(title: str, items: list[tuple]) -> str:
        body = "".join(f"<item><title>{t}</title><link>{link}</link><pubDate>{format_datetime(when)}</pubDate>"
                       f"<description>{desc}</description></item>" for t, link, when, desc in items)
        return f"<?xml version='1.0' encoding='utf-8'?><rss version='2.0'><channel><title>{title}</title>{body}</channel></rss>"

    def material(url: str) -> str:
        d = state["day"]
        today = start + timedelta(days=d - 1, hours=6)
        gov_items, media_items = [], []
        for k in range(max(1, d - 2), d + 1):                     # three days of material at a time
            subject = DAILY[(k - 1) % len(DAILY)]
            when = start + timedelta(days=k - 1, hours=6)
            gov_items.append((f"{subject}", f"https://www.energy-demo.gov.tw/n/{k}", when,
                              f"{subject}：示範能源署整理的說明，提醒家庭用電注意事項。"))
        media_items.append((f"生活專欄：{DAILY[(d + 6) % len(DAILY)]}", f"https://media-demo.example.com/a/{d}", today,
                            f"{DAILY[(d + 6) % len(DAILY)]}的生活小撇步分享。"))
        if d >= 5:
            big = start + timedelta(days=4, hours=7)
            gov_items.append(("電價調整方案正式公布 家庭用電費率說明", "https://www.energy-demo.gov.tw/n/major", big,
                              "電價調整方案正式公布，說明家庭用電費率與節能建議。"))
            media_items.append(("電價調整方案公布 家庭電費怎麼算", "https://media-demo.example.com/a/major", big,
                                "電價調整方案公布後，家庭電費的計算方式整理。"))
        return rss("示範能源署", gov_items) if url == GOV else rss("示範生活媒體", media_items)

    def transport(url, headers, timeout):
        if state["down"]:
            return {"status": 503, "final_url": url, "headers": {}, "body": b""}
        if url.endswith("/robots.txt"):
            return {"status": 200, "final_url": url, "headers": {}, "body": b"User-agent: *\nAllow: /\n"}
        if url in (GOV, MEDIA):
            return {"status": 200, "final_url": url, "headers": {"content-type": "text/xml"},
                    "body": material(url).encode("utf-8")}
        return {"status": 404, "final_url": url, "headers": {}, "body": b""}

    fetch.TRANSPORT, fetch.SLEEP = transport, (lambda s: None)
    a = commands.say(SAY)["assignment"]
    research = sources.normalise({"enabled": True, "pillars": PILLARS, "sources": [
        sources.make_source("feed", GOV, approved=True), sources.make_source("feed", MEDIA, approved=True)]})
    store.update(a["id"], spec={"research": research, "writer": "simulated_ai", "topics": []},
                 created_at=start.timestamp() - 3600, resumed_at=start.timestamp() - 3600)
    engine.approve_auto_publish(a["id"], True, simulated=True)
    aid = a["id"]
    log: list[dict] = []
    violations: list[str] = []
    owner_slot = None
    previous_plan: dict[str, dict] = {}
    for d in range(1, 15):
        state["day"] = d
        day = start + timedelta(days=d - 1)
        events = []
        ai_budget.CLOCK = lambda t=day: (t + timedelta(hours=9)).timestamp()
        if d == 2:
            for p in PILLARS:
                for kind in ("時事", "節日"):
                    editorial_memory.approve_category(aid, f"{p['name']}|{kind}", simulated=True)
            events.append("模擬測試同意了三個主軸的時事、節日類主題（不算主人的同意）")
        state["down"] = d == 8
        if d == 8:
            events.append("所有來源都讀不到")
        at3 = day.replace(hour=3)
        refreshed = research_link.refresh(store.get(aid), now=at3.timestamp())
        planned = research_link.plan_calendar(store.get(aid), now=at3)
        # Locked slots (next 24 hours) must not change from the previous plan, unless unusable.
        for e in planned["entries"]:
            before = previous_plan.get(e["slot"])
            slot_dt = datetime.fromisoformat(e["slot"])
            if before and (slot_dt - at3).total_seconds() <= calendar.LOCK_H * 3600 \
                    and e.get("topic_id") != before.get("topic_id") and "不能用了" not in (e.get("why") or "") \
                    and e.get("state") not in ("owner", "prepared"):
                violations.append(f"day {d}: locked slot {e['slot']} changed")
        previous_plan = {e["slot"]: e for e in planned["entries"]}
        if d == 10:
            owner_slot = (start + timedelta(days=11)).replace(hour=9).isoformat()
            research_link.set_owner_topic(store.get(aid), owner_slot, "週年慶感謝大家")
            events.append("主人把第 12 天指定成「週年慶感謝大家」")
        slot = day.replace(hour=9)
        engine.tick(slot - timedelta(minutes=50))
        engine.tick(slot + timedelta(minutes=1))
        draft = store.draft_for(aid, slot.isoformat()) or {}
        cal = (draft.get("plan") or {}).get("calendar") or {}
        log.append({"day": d, "date": day.strftime("%m/%d"), "events": events,
                    "collected_new": refreshed["run"]["new_items"], "sources_ok": [s["ok"] for s in refreshed["run"]["sources"]],
                    "status": draft.get("status"), "kind": cal.get("kind"), "pillar": cal.get("pillar"),
                    "topic": (draft.get("plan") or {}).get("subject"), "score": cal.get("score"),
                    "why": ((draft.get("plan") or {}).get("reasons") or [""])[0][:90],
                    "hold": (draft.get("hold_reason") or "")[:80], "changes": planned["changes"][:3]})
    drafts = sorted(store.drafts(aid), key=lambda x: x["slot"])
    sent = [x for x in drafts if x.get("status") == engine.DONE]
    topics_used = [((x.get("plan") or {}).get("calendar") or {}).get("topic_id") for x in drafts]
    kinds = [((x.get("plan") or {}).get("calendar") or {}).get("kind") for x in drafts]
    pillars = [((x.get("plan") or {}).get("calendar") or {}).get("pillar") for x in sent]

    def window(x0: dict) -> list[str]:
        """Kinds of the posts that went out in the seven days starting at this one."""
        end = (datetime.fromisoformat(x0["slot"]) + timedelta(days=7)).isoformat()
        return [((x.get("plan") or {}).get("calendar") or {}).get("kind") for x in sent if x0["slot"] <= x["slot"] < end]

    windows = [window(x) for x in sent if datetime.fromisoformat(x["slot"]) + timedelta(days=6)
               <= datetime.fromisoformat(drafts[-1]["slot"])]
    owner_draft = store.draft_for(aid, owner_slot) if owner_slot else None
    checks = {
        "days_with_a_topic": sum(1 for x in drafts if (x.get("plan") or {}).get("topic")),
        "days": 14,
        "published": sum(1 for x in drafts if x.get("status") == engine.DONE),
        "repeated_topics": len([t for t in topics_used if t]) - len({t for t in topics_used if t}),
        "same_pillar_two_days_running": sum(1 for p, q in zip(pillars, pillars[1:]) if p and p == q),
        "most_news_in_any_7_days": max((w.count("news") for w in windows), default=0),
        "least_evergreen_in_any_7_days": min((w.count("evergreen") for w in windows), default=0),
        "occasions": kinds.count("occasion"),
        "owner_slot_kept": bool(owner_draft and (owner_draft.get("plan") or {}).get("topic") == "週年慶感謝大家"),
        "locked_slot_violations": violations,
        "major_news_used": any("電價調整方案" in str((x.get("plan") or {}).get("topic")) for x in sent),
        "news_published_after_its_last_day": sum(
            1 for x in sent if ((x.get("plan") or {}).get("calendar") or {}).get("kind") in ("news", "occasion")
            and str(x["slot"])[:10] > str(((x.get("plan") or {}).get("calendar") or {}).get("last_day") or "9999")),
        "held_for_freshness": sum(1 for x in drafts if x.get("freshness_blocked") or (
            x.get("blocked_before_publish") and "時效" in str(x.get("hold_reason")))),
        "real_ai_spent": ai_budget.spent(),
        "feed_posts": len(mock_platform.feed()),
        "owner_approvals": sum(1 for x in drafts if x.get("approved_by_owner")),
    }
    return {"log": log, "checks": checks, "calendar_changes": research_link.load_calendar(aid)["changes"][-40:]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--start", default="", help="mock start date, e.g. 2026-12-14 (occasions in range)")
    args = ap.parse_args()
    data_root = Path(tempfile.mkdtemp(prefix="xiaoyan_14days_"))
    try:
        out = run(data_root, args.start)
        for row in out["log"]:
            print(f"第 {row['day']:>2} 天 {row['date']} [{row['status']}] {row['kind'] or '-':9} {row['pillar'] or '-':6} "
                  f"{row['score'] if row['score'] is not None else '':>5} {row['topic'] or ''}"
                  + (f"  ←{'；'.join(row['events'])}" if row["events"] else "") + (f"\n        暫停：{row['hold']}" if row["hold"] else ""))
        print(json.dumps(out["checks"], ensure_ascii=False, indent=1))
        path = ROOT / "runtime" / "benchmarks" / f"phase3_calendar_14_days{('_' + args.start) if args.start else ''}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print("報告：", path)
    finally:
        if not args.keep:
            shutil.rmtree(data_root, ignore_errors=True)


if __name__ == "__main__":
    main()
