"""Phase 2: seven days of autonomous content planning, on mock time and mock platforms.

    .venv\\Scripts\\python scripts\\phase2_seven_days.py            (fresh data folder, report printed)
    .venv\\Scripts\\python scripts\\phase2_seven_days.py --keep     (keep the data folder afterwards)

Three accounts, each with its own editorial memory:
  A  Facebook 「好宅日常」  simulated AI, automatic publishing approved BY THE SIMULATION
  B  Instagram「生活小事」  simulated AI, every post approved BY THE SIMULATION, photos + a
                            folder of facts
  C  Threads 「每日一句」   the REAL AI path (budget, pinned model, usage, cost) with a local
                            stand-in for the model - no network request, nothing spent

Days 1-3 run in one process, days 4-7 in a NEW process on the same data folder (a real
restart). On the way: the owner edits a draft (day 2), rejects one and asks for another
(day 3), the AI service fails (day 3), the account is restricted (day 4), a fact with no
source (day 5), the monthly budget runs out (day 5+), a made-up source (day 6), a topic
the owner now avoids (day 6), the media folder emptied and a bot-like draft (day 7).

Every approval here is made by the simulation and stored as such - never as the owner's.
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
DAILY_USD, MONTHLY_USD = 0.01, 0.015
PINNED = ("gemini", "gemini-3.8-flash")


# ── the stand-in for a real model (C only) ───────────────────────────────────────
class StandInModel:
    """Answers like a model, reports usage like a model, makes no request."""

    MAX_OUTPUT_TOKENS = 1000
    stand_in = True            # the ledger and the page call it a stand-in, never money spent

    def __init__(self, provider: str, model: str) -> None:
        self.provider, self.model = provider, model

    def build_initial_messages(self, system: str, user: str, history=None) -> list[dict]:
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def generate(self, messages, tools, on_delta=None, on_activity=None):
        import re

        from app.agent.providers.base import ProviderResponse
        from app.assignments import store

        user = messages[-1]["content"]
        c = next(a for a in store.all_assignments() if (a.get("spec") or {}).get("account") == "每日一句")
        if (c.get("spec") or {}).get("test_next") == "ai_fail":
            raise ConnectionError("stand-in: service unavailable")
        topic = re.search(r"今天的主題：([^；\n]+)；切入角度：([^\n]+)", user)
        from app.social import ai_writer

        t, angle = (topic.group(1), topic.group(2)) if topic else ("生活", "提醒")
        body = ai_writer._BODIES.get(angle.strip()) or ["慢慢來，比較快。"]
        text = f"「{t}」×{angle}\n" + "\n".join(body)
        answer = json.dumps({"title": "", "text": text, "claims": [], "sources_used": []}, ensure_ascii=False)
        return ProviderResponse(text=answer, usage={"input_tokens": 2500, "output_tokens": 400})


def _install_stand_in() -> None:
    from app.social import ai_writer

    ai_writer.PROVIDER_FACTORY = lambda provider, model: StandInModel(provider, model)


# ── one process's days ───────────────────────────────────────────────────────────
def _slots(day: datetime) -> dict[str, datetime]:
    return {"A": day.replace(hour=9), "B": day.replace(hour=19), "C": day.replace(hour=12)}


def _ids() -> dict[str, int]:
    from app.assignments import store

    by_account = {(a.get("spec") or {}).get("account"): a["id"] for a in store.all_assignments()}
    return {"A": by_account["好宅日常"], "B": by_account["生活小事"], "C": by_account["每日一句"]}


def _setup(start: datetime, media: Path, facts: Path) -> None:
    from app.assignments import commands, engine, store
    from app.runtime import ai_budget

    said = {
        "A": "幫我經營 FB 粉專「好宅日常」，每天早上九點發一篇看屋小技巧、社區生活、買房流程，給想買房的小家庭看，語氣親切，不要提政治",
        "B": "幫我經營 IG「生活小事」，每天晚上七點分享社區生活、在地小吃、週末散步，給住在附近的人看，語氣溫暖",
        "C": "幫我經營脆「每日一句」，每天中午十二點發生活提醒、好好休息，語氣輕鬆",
    }
    for key, text in said.items():
        out = commands.say(text)
        assert out["ok"], out
        store.update(out["assignment"]["id"], created_at=start.timestamp() - 3600, resumed_at=start.timestamp() - 3600)
    ids = _ids()
    store.update(ids["B"], spec={"media_folders": [str(media)], "source_folder": str(facts)})
    store.update(ids["C"], spec={"writer": "ai"})
    engine.approve_auto_publish(ids["A"], True, simulated=True)
    engine.approve_auto_publish(ids["C"], True, simulated=True)
    ai_budget.update(provider=PINNED[0], model=PINNED[1], daily_usd=DAILY_USD, monthly_usd=MONTHLY_USD)
    ai_budget.update(real_ai_enabled=True)       # in this throwaway data folder only


def _day(n: int, start: datetime, media: Path, log: list) -> None:
    from app.assignments import engine, store
    from app.runtime import ai_budget
    from app.social import account_guard, editorial_memory, mock_platform

    day = start + timedelta(days=n - 1)
    ids = _ids()
    slots = _slots(day)
    events: list[str] = []
    ai_budget.CLOCK = lambda: clock[0].timestamp()
    # before the day's drafts are written
    if n == 3:
        store.update(ids["C"], spec={"test_next": "ai_fail"}); events.append("C：AI 服務失敗")
    if n == 4:
        ai_budget.update(usage_checked=True); events.append("主人看過 C 那次失敗的費用，解除停用")
    if n == 5:
        store.update(ids["A"], spec={"test_next": "unverified"}); events.append("A：草稿含查不到來源的數字")
    if n == 6:
        store.update(ids["A"], spec={"test_next": "ai_invented_source"}); events.append("A：草稿引用不存在的來源")
        editorial_memory.add_avoid(ids["B"], "在地小吃"); events.append("B：主人說以後不要寫「在地小吃」")
    if n == 7:
        store.update(ids["A"], spec={"test_next": "ai_generic"}); events.append("A：草稿有制式開場和留言+1")
        gone = media.parent / "moved_away"
        gone.mkdir(exist_ok=True)
        for p in media.iterdir():
            shutil.move(str(p), str(gone / p.name))
        events.append("B：素材資料夾被清空")
    for key in ("A", "C", "B"):
        slot = slots[key]
        clock[0] = slot - timedelta(minutes=50)
        engine.tick(clock[0])
        d = store.draft_for(ids[key], slot.isoformat())
        if key == "A" and n == 2 and d and d.get("text"):
            plain = "\n".join(ln.replace(" 🙂", "") for ln in d["text"].splitlines() if not ln.startswith("#"))
            engine.approve_draft(d["id"], plain, simulated=True); events.append("A：主人改稿（拿掉表情符號和 hashtag）")
            from app.assignments import permissions

            if not permissions.auto_publish_allowed(ids["A"]):
                # M6: an edit to a post that was going out by itself takes automatic
                # publishing back. The simulation approves it again, as a simulation.
                engine.approve_auto_publish(ids["A"], True, simulated=True)
                events.append("A：因為改稿，自動發布被收回；模擬測試重新核准")
        if key == "B" and d and d.get("status") in (engine.NEEDS_APPROVAL,):
            if n == 3:
                new = engine.redo_draft(d["id"], "太像廣告，不要這樣寫"); events.append("B：主人退回並要求重寫")
                if new and new.get("status") == engine.NEEDS_APPROVAL:
                    engine.approve_draft(new["id"], simulated=True)
            else:
                engine.approve_draft(d["id"], simulated=True)
        if key == "A" and n == 4:
            mock_platform.set_condition("facebook", "restricted"); events.append("A：Facebook 帳號受限")
        clock[0] = slot + timedelta(minutes=1)
        engine.tick(clock[0])
        if key == "A" and n == 4:
            mock_platform.set_condition("facebook", "ok")
            account_guard.resume("facebook")
            engine.resume(ids["A"]); events.append("A：主人確認帳號沒事，恢復")
    day_log = {"day": n, "date": day.strftime("%m/%d"), "events": events, "accounts": {}}
    for key in ("A", "B", "C"):
        d = store.draft_for(ids[key], slots[key].isoformat())
        day_log["accounts"][key] = {
            "status": d.get("status") if d else None, "subject": ((d or {}).get("plan") or {}).get("subject"),
            "writer": (d or {}).get("writer_label"), "reason": (d or {}).get("hold_reason") or "",
            "expired": (d or {}).get("expired_note") or "",
            "media": [Path(m).name for m in (d or {}).get("media") or []], "ai": (d or {}).get("ai") or {},
            "text": ((d or {}).get("text") or "")[:120]}
    log.append(day_log)


clock = [datetime.now()]


def _part(part: int, data_root: Path, start: datetime) -> None:
    from app.assignments import engine, store
    from app.social import mock_platform

    _install_stand_in()
    media, facts = data_root / "media", data_root / "facts"
    log_path = data_root / "seven_days_log.json"
    log = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else {"days": [], "restart": {}}
    if part == 1:
        _setup(start, media, facts)
        days = (1, 2, 3)
    else:
        # The new process looks at day 3 again: nothing may go out twice.
        before = len(mock_platform.feed())
        third = start + timedelta(days=2)
        for slot in _slots(third).values():
            for m in (1, 30, 90):
                clock[0] = slot + timedelta(minutes=m)
                engine.tick(clock[0])
        log["restart"] = {"feed_before": before, "feed_after_retick": len(mock_platform.feed()),
                          "assignments": len(store.all_assignments()), "drafts": len(store.drafts())}
        days = (4, 5, 6, 7)
    for n in days:
        _day(n, start, media, log["days"])
    log_path.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")


def _prepare_folders(data_root: Path) -> None:
    from PIL import Image

    media = data_root / "media"
    facts = data_root / "facts"
    media.mkdir(parents=True, exist_ok=True)
    facts.mkdir(parents=True, exist_ok=True)
    for i, name in enumerate(("社區生活_公園.jpg", "在地小吃_早餐店.jpg", "週末散步_河堤.jpg", "社區生活_市場.jpg")):
        Image.new("RGB", (320, 320), (90 + i * 30, 140, 200 - i * 20)).save(media / name)
    (facts / "社區公告.txt").write_text("社區公園整修完成後，週末早上八點有小農市集。\n河堤步道全長 3.2 公里，晚上有路燈。\n",
                                       encoding="utf-8")


def report(data_root: Path) -> dict:
    """Read everything back and check it."""
    from app.assignments import engine, store
    from app.runtime import ai_budget, run_ledger
    from app.social import editorial_memory, mock_platform, planner

    ids = _ids()
    log = json.loads((data_root / "seven_days_log.json").read_text(encoding="utf-8"))
    checks: dict[str, object] = {}
    for key, aid in ids.items():
        published = [d for d in store.drafts(aid) if d.get("status") == engine.DONE]
        subjects = [(d.get("plan") or {}).get("subject") for d in published]
        checks[f"{key}_published"] = len(published)
        checks[f"{key}_repeated_subjects"] = len(subjects) - len(set(subjects))
        texts = [d.get("text") or "" for d in published]
        checks[f"{key}_near_duplicate_posts"] = sum(1 for i in range(len(texts)) for j in range(i)
                                                    if planner.similarity(texts[i], texts[j]) >= planner.SIMILAR)
        checks[f"{key}_rejected_or_held_published"] = sum(
            1 for d in store.drafts(aid) if d.get("status") in (engine.REJECTED,) and d.get("post_id"))
        checks[f"{key}_template_text_labelled_as_ai"] = sum(
            1 for d in store.drafts(aid) if d.get("writer") in ("simulated", "template") and (d.get("writer_label") or "").startswith(("AI", "模擬 AI")))
        # Every post this account's memory holds is one of THIS account's own posts.
        own_posts = {d.get("post_id") for d in published}
        in_memory = {e.get("post_id") for e in editorial_memory.load(aid)["published"]}
        checks[f"{key}_memory_entries_not_its_own"] = len(in_memory - own_posts)
    real = [r for r in ai_budget._ledger() if not r.get("simulated")]
    sim = [r for r in ai_budget._ledger() if r.get("simulated")]
    checks["stand_in_cost_usd"] = round(sum(r["usd"] for r in real), 6)
    checks["stand_in_cost_within_monthly"] = checks["stand_in_cost_usd"] <= MONTHLY_USD
    checks["simulated_requests"] = len(sim)
    checks["simulated_cost_usd"] = round(sum(r["usd"] for r in sim), 6)
    checks["approvals_by_owner"] = sum(1 for d in store.drafts() if d.get("approved_by_owner"))
    checks["approvals_by_simulation"] = sum(1 for d in store.drafts() if d.get("approved_by_simulation"))
    checks["restart_duplicates"] = log["restart"]["feed_after_retick"] - log["restart"]["feed_before"]
    checks["feed_total"] = len(mock_platform.feed())
    checks["uncertain_runs"] = sum(1 for r in run_ledger.recent(200) if r.get("status") == run_ledger.UNCERTAIN)
    return {"days": log["days"], "restart": log["restart"], "checks": checks,
            "memory": {k: editorial_memory.view(v) for k, v in ids.items()},
            "ledger": [{k: r[k] for k in ("model", "input_tokens", "output_tokens", "usd", "simulated", "estimated")}
                       for r in ai_budget._ledger()]}


def run(data_root: Path) -> dict:
    """Both parts in their own processes, then the report (in this process)."""
    data_root.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "XIAOYAN_DATA_ROOT": str(data_root), "XIAOYAN_ASSIGNMENT_PREVIEW": "1"}
    start = (datetime.now() + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    for part in (1, 2):
        subprocess.run([sys.executable, __file__, "--part", str(part), "--data-root", str(data_root),
                        "--start", start.isoformat()], check=True, env=env, cwd=str(ROOT))
    os.environ["XIAOYAN_DATA_ROOT"] = str(data_root)
    return report(data_root)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", type=int, default=0)
    ap.add_argument("--data-root", default="")
    ap.add_argument("--start", default="")
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    sys.path.insert(0, str(ROOT))
    if args.part:
        from app.assignments import engine

        start = datetime.fromisoformat(args.start).replace(tzinfo=engine.tz())
        if args.part == 1:
            _prepare_folders(Path(args.data_root))
        _part(args.part, Path(args.data_root), start)
        return
    data_root = Path(args.data_root or tempfile.mkdtemp(prefix="xiaoyan_7days_"))
    try:
        result = run(data_root)
        out = ROOT / "runtime" / "benchmarks" / "phase2_seven_days.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        for day in result["days"]:
            print(f"第 {day['day']} 天 {day['date']}  " + "；".join(day["events"]))
            for key, v in day["accounts"].items():
                print(f"   {key} {v['status']:<15} {v['subject'] or ''}  {v['reason'][:90]}"
                      + ("（已過時）" if v.get("expired") else ""))
        print("restart:", result["restart"])
        print(json.dumps(result["checks"], ensure_ascii=False, indent=1))
        print("report:", out)
    finally:
        if not args.keep:
            shutil.rmtree(data_root, ignore_errors=True)


if __name__ == "__main__":
    main()
