"""The research desk as the social assignment uses it (Phase 3, M1-M2).

An account's research profile lives in its assignment (`spec["research"]`): its pillars,
the sources the owner approved, whether to collect by itself each day (off by default).
This module joins the generic desk to the account:

  refresh(a)       collect from the approved sources (network) and find topics again
  rediscover(a)    find topics again from what is already stored (no network) - after
                   the owner adds a word to avoid, a post goes out, a draft is rejected
  pick(a, slot)    the topic the planner may use today: READY, not waiting at another
                   time, not prepared lately - with its evidence; None when there is none
  view(a)          what the page shows: sources and their state, items with their
                   evidence, topics with their reasons, what changed since the last run,
                   the exact requests made, and what rules can and cannot do
"""

from __future__ import annotations

import time
from datetime import date, datetime
from typing import Any, Optional

from app.research.desk import calendar, collector, fetch, ideas, scoring, sources, store, topics
from app.research.desk import freshness as expiry
from app.social import editorial_memory as memory

ANGLE = "近期消息"


def _today(now: Optional[float] = None) -> date:
    return date.fromisoformat(collector._today(now or time.time()))


def history_for(assignment: dict) -> dict[str, list[dict]]:
    data = memory.load(assignment["id"])

    def subject(e: dict) -> str:
        return f"{e.get('topic') or ''}（{e.get('angle') or ''}）"

    return {"published": [{"subject": subject(e), "text": e.get("text") or "", "slot": e.get("slot"),
                           "pillar": e.get("pillar") or "", "research_items": e.get("research_items") or []}
                          for e in data["published"]],
            "rejected": [{"subject": subject(e), "slot": e.get("slot"), "reason": e.get("reason"),
                          "research_items": e.get("research_items") or []}
                         for e in data["rejected"]]}


def _recent_history(assignment: dict, today: date) -> dict[str, list[dict]]:
    h = history_for(assignment)

    def within(e: dict, days: int) -> bool:
        try:
            return (today - datetime.fromisoformat(str(e.get("slot"))).date()).days <= days
        except (TypeError, ValueError):
            return True

    return {"published": [e for e in h["published"] if within(e, topics.RECENT_DAYS)],
            "rejected": [e for e in h["rejected"] if within(e, topics.REJECT_DAYS)]}


def _discover(assignment: dict, profile: dict, *, now: Optional[float] = None) -> list[dict]:
    today = _today(now)
    window = int(profile.get("freshness_days") or 14) * 2           # older ones show as 「過時」
    items = collector.recent_items(profile["key"], within_days=window, now=now)
    return topics.discover(profile, items, history=_recent_history(assignment, today), today=today)


def refresh(assignment: dict, *, collect: bool = True, now: Optional[float] = None) -> dict[str, Any]:
    profile = sources.profile_for_assignment(assignment)
    run: dict[str, Any] = {"run_id": 0, "sources": [], "new_items": 0, "requests": []}
    if collect:
        run = collector.collect(profile, now=now)
    found = _discover(assignment, profile, now=now)
    previous = store.topic_snapshots(profile["key"], limit=1)
    run_id = run["run_id"] or (previous[0]["run_id"] + 1 if previous else 1)
    if not collect and previous and previous[0]["run_id"] >= run_id:
        run_id = previous[0]["run_id"] + 1
    store.save_topics(profile["key"], run_id, found, topics.METHOD)
    change = topics.diff(previous[0]["topics"] if previous else [], found)
    return {"run": run, "topics": found, "changes": change}


def rediscover(assignment: dict, *, now: Optional[float] = None) -> dict[str, Any]:
    return refresh(assignment, collect=False, now=now)


def enabled(assignment: dict) -> bool:
    return bool(sources.normalise((assignment.get("spec") or {}).get("research")).get("enabled"))


# ── M3: every kind of candidate, scored ─────────────────────────────────────────
def candidates(assignment: dict, *, now: Optional[float] = None) -> list[dict[str, Any]]:
    """News topics (from what was collected), occasions and evergreen pillar topics."""
    profile = sources.profile_for_assignment(assignment)
    today = _today(now)
    full = history_for(assignment)
    out = _discover(assignment, profile, now=now)
    # M8-A: an editor that reads the material (off by default; rules mode returns it unchanged).
    try:
        from app.social import ai_editor

        out = ai_editor.apply(assignment, out, now=now)
    except Exception:  # noqa: BLE001 - the editor never stops a plan; the rules decide
        pass
    out += ideas.occasion_topics(profile, full, today)
    out += ideas.evergreen(profile, full, today)
    return out


def _media_context(assignment: dict) -> tuple[bool, list[str]]:
    from pathlib import Path

    from app.assignments import permissions
    from app.media_library import index
    from app.social import platforms

    spec = assignment.get("spec") or {}
    platform, kind = str(spec.get("platform") or ""), str(spec.get("media_kind") or "")
    needs = platforms.needs_media(platform, kind)
    kinds = platforms.media_kinds(platform, kind)
    rows = index.files(sorted(permissions.granted_scopes(int(assignment["id"]), "media_folder")), status="ok")
    return needs, [f"{Path(r['folder']).name} {Path(r['name']).stem}" for r in rows if r["kind"] in kinds]


def scored_candidates(assignment: dict, *, now: Optional[float] = None) -> list[dict[str, Any]]:
    """Every candidate with its score (READY ones) - what the page lists, best first."""
    found = candidates(assignment, now=now)
    recent = [e["subject"] for e in _recent_history(assignment, _today(now))["published"]]
    needs, names = _media_context(assignment)
    results = _results(assignment)
    for c in found:
        if c["status"] == topics.READY:
            c["score"] = scoring.score(c, recent_subjects=recent, needs_media=needs, media_names=names, results=results)
    found.sort(key=lambda c: (c["status"] != topics.READY, -(c.get("score") or {}).get("total", 0)))
    return found


def _results(assignment: dict) -> Optional[dict]:
    """The account's past results as the score reads them (M7); None when unreadable."""
    try:
        from app.social import performance

        performance.sync(assignment)
        return performance.adjustments(assignment)
    except Exception:  # noqa: BLE001 - results never stop a plan; the score takes the middle value
        return None


def _results_version(assignment: dict) -> str:
    """Moves when the results change or the owner switches 「依成效調整」 on or off."""
    try:
        from app.performance import store as pstore
        from app.social import performance

        return f"{pstore.version(performance.owner_key(assignment['id']))}:{int(performance.adjust_on(assignment))}"
    except Exception:  # noqa: BLE001
        return "0:1"


# ── M4: the rolling seven-day calendar ──────────────────────────────────────────
def _calendar_path(assignment_id: int):
    from pathlib import Path

    from app import paths

    return Path(paths.DATA_ROOT) / "assignments" / "calendar" / f"{int(assignment_id)}.json"


def forget_all_calendars() -> None:
    folder = _calendar_path(0).parent
    for p in folder.glob("*.json") if folder.exists() else []:
        try:
            p.unlink()
        except OSError:
            pass


def load_calendar(assignment_id: int) -> dict[str, Any]:
    import json

    try:
        data = json.loads(_calendar_path(assignment_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"entries": {}, "changes": [], "planned_at": None, **data}


def _save_calendar(assignment_id: int, data: dict) -> None:
    import json

    from app.files import atomic

    data["changes"] = data.get("changes", [])[-150:]
    atomic.write_text(_calendar_path(assignment_id), json.dumps(data, ensure_ascii=False, indent=1))


def _week_slots(assignment: dict, now: datetime) -> list[datetime]:
    from datetime import timedelta

    from app.assignments import engine

    out = []
    for d in range(0, calendar.WEEK_DAYS + 1):
        day = (now + timedelta(days=d)).replace(hour=0, minute=0, second=0, microsecond=0)
        out += [s for s in engine.slots_on(assignment, day) if now < s <= now + timedelta(days=calendar.WEEK_DAYS)]
    return sorted(out)


def plan_calendar(assignment: dict, *, now: Optional[datetime] = None) -> dict[str, Any]:
    """Plan (again) the next seven days and keep it. Rules only; nothing is read from the network."""
    from app.assignments import engine

    now = engine.now_local(now)
    ts = now.timestamp()
    data = load_calendar(assignment["id"])
    slots = _week_slots(assignment, now)
    found = candidates(assignment, now=ts)
    recent = [e["subject"] for e in _recent_history(assignment, _today(ts))["published"]]
    needs, names = _media_context(assignment)
    prepared = {d["slot"]: {**d, "status_zh": engine.status_zh(str(d.get("status")))}
                for d in engine.store.drafts(assignment["id"])
                if d.get("slot") and d.get("status") not in (engine.CANCELLED,)}
    # Topics already written for another time (even if not sent) are not put on the calendar again.
    taken = {((d.get("plan") or {}).get(part) or {}).get("topic_id")
             for d in prepared.values() for part in ("calendar", "research")}
    found = [c for c in found if c["id"] not in taken]
    # What already went out or waits to (the last seven days): the week's mix counts it too.
    from datetime import timedelta

    week_ago = (now - timedelta(days=calendar.WEEK_DAYS)).isoformat()
    history = [{"slot": d["slot"], **{k: ((d.get("plan") or {}).get("calendar") or {}).get(k) for k in ("kind", "pillar")}}
               for d in prepared.values() if week_ago <= d["slot"] <= now.isoformat()
               and d.get("status") in (engine.DONE, engine.READY, engine.NEEDS_APPROVAL, engine.HELD, engine.UNCERTAIN)
               and not d.get("proposal")]
    results = _results(assignment)
    version = _results_version(assignment)
    # New numbers since the last plan (the first plan of an account has nothing to compare).
    results_changed = bool(data.get("planned_at")) and version != str(data.get("results_version") or "0:1")
    before = {k: v for k, v in data["entries"].items() if k > now.isoformat()}
    entries, changes = calendar.plan(slots, found, data["entries"], now=now, recent_subjects=recent,
                                     approved_categories=memory.approved_categories(assignment["id"]),
                                     prepared=prepared, needs_media=needs, media_names=names, history=history,
                                     results=results, results_changed=results_changed)
    keep = {k: v for k, v in data["entries"].items() if k < now.isoformat()}     # the past stays readable
    data["entries"] = {**{k: v for k, v in keep.items() if k >= (now.replace(hour=0, minute=0)).isoformat()},
                       **{e["slot"]: e for e in entries}}
    stamp = now.strftime("%m/%d %H:%M")
    data["changes"] = data.get("changes", []) + [f"{stamp} 重排：{c}" for c in changes]
    if results_changed:
        # What the new results did to the coming week, slot by slot (shown on the page).
        rows = []
        for e in entries:
            old = before.get(e["slot"]) or {}
            moved = (old.get("title") or "") != (e.get("title") or "")
            rows.append({"slot": e["slot"], "before": old.get("title") or "", "after": e.get("title") or "",
                         "state": e.get("state"), "state_zh": e.get("state_zh"), "changed": moved,
                         "by_results": bool(e.get("by_results")),
                         "performance": next((p["points"] for p in e.get("parts") or [] if p["key"] == "performance"), None),
                         "why": e.get("why") or ""})
        # How the candidates rank with and without the results (the same rules otherwise).
        ranking = []
        usable = [c for c in found if c.get("status") == topics.READY and not calendar.is_proposal(
            c, memory.approved_categories(assignment["id"]))]
        if usable:
            plain = {c["id"]: scoring.score(c, recent_subjects=recent, needs_media=needs, media_names=names)["total"]
                     for c in usable}
            withr = {}
            for c in usable:
                sc = scoring.score(c, recent_subjects=recent, needs_media=needs, media_names=names, results=results)
                withr[c["id"]] = (sc["total"], next(p for p in sc["parts"] if p["key"] == "performance"))
            order_plain = sorted(plain, key=lambda i: -plain[i])
            order_with = sorted(withr, key=lambda i: -withr[i][0])
            for rank, cid in enumerate(order_with[:10], start=1):
                c = next(x for x in usable if x["id"] == cid)
                ranking.append({"title": c["title"], "rank": rank, "rank_before": order_plain.index(cid) + 1,
                                "score": withr[cid][0], "score_before": plain[cid],
                                "performance": withr[cid][1]["points"], "why": withr[cid][1]["why"]})
        # For comparison only (never applied): the same week planned from scratch with the
        # same rules, once without results and once with them.
        compare: dict[str, Any] = {}
        try:
            kw = dict(now=now, recent_subjects=recent, approved_categories=memory.approved_categories(assignment["id"]),
                      prepared=prepared, needs_media=needs, media_names=names, history=history)
            without, _ = calendar.plan(slots, found, {}, **kw)
            withr, _ = calendar.plan(slots, found, {}, **kw, results=results)

            def counts(es: list[dict]) -> dict[str, int]:
                out: dict[str, int] = {}
                for e in es:
                    if e.get("pillar"):
                        out[e["pillar"]] = out.get(e["pillar"], 0) + 1
                return out

            compare = {"without": counts(without), "with": counts(withr),
                       "slots": [{"slot": a_["slot"], "without": a_.get("title") or "", "with": b_.get("title") or ""}
                                 for a_, b_ in zip(without, withr)]}
        except Exception:  # noqa: BLE001 - the comparison is only for the page
            compare = {}
        data["results_effect"] = {"at": ts, "stamp": stamp, "version": version, "rows": rows, "ranking": ranking,
                                  "compare": compare,
                                  "swapped": sum(1 for r in rows if r["by_results"]),
                                  "active": bool((results or {}).get("active")),
                                  "inactive_why": (results or {}).get("why") or "",
                                  "note": (f"每次成效更新最多換 {calendar.MAX_RESULT_SWAPS} 個暫定的時段；"
                                           "你指定的、已準備草稿的、24 小時內鎖定的都不會因為成效而換。"
                                           + ("" if any(r["by_results"] for r in rows) else
                                              "這次沒有時段被換掉：成效最多影響 5 分，同主軸不連排、每週要有常青題、"
                                              "和本週其他主題不重複這些規則比成效優先；一個主軸越久沒寫，時效分越高，"
                                              "所以表現差的主軸只會少排一些、不會被擠掉。成效主要影響之後新排進來的日子。"))}
    data["results_version"] = version
    data["planned_at"] = ts
    data["proposals"] = calendar.proposals(found, memory.approved_categories(assignment["id"]), recent_subjects=recent,
                                           needs_media=needs, media_names=names)
    _save_calendar(assignment["id"], data)
    return {"entries": entries, "changes": changes, "mix": calendar.mix_summary(entries),
            "proposals": data["proposals"]}


def calendar_entry(assignment: dict, slot: datetime) -> Optional[dict[str, Any]]:
    """The calendar's topic for this posting time, planned again if the plan is old."""
    from datetime import timedelta

    now = slot - timedelta(hours=1)        # drafts are prepared an hour ahead; mock time follows
    data = load_calendar(assignment["id"])
    entry = data["entries"].get(slot.isoformat())
    stale = not data.get("planned_at") or now.timestamp() - float(data["planned_at"]) > 20 * 3600
    if entry is None or stale or entry.get("state") not in ("owner", "locked"):
        plan_calendar(assignment, now=now)
        entry = load_calendar(assignment["id"])["entries"].get(slot.isoformat())
    return entry


def set_owner_topic(assignment: dict, slot_iso: str, text: str) -> dict:
    data = load_calendar(assignment["id"])
    text = (text or "").strip()[:80]
    if not text:
        raise ValueError("要寫主題")
    data["entries"][slot_iso] = {"slot": slot_iso, "state": "owner", "state_zh": calendar.STATE_ZH["owner"],
                                 "title": text, "kind": "owner", "pillar": "", "topic_id": "owner:" + slot_iso,
                                 "proposal": False, "why": "你指定的主題，小言不會改"}
    data["changes"] = data.get("changes", []) + [f"你把 {slot_iso[5:16].replace('T', ' ')} 指定成「{text}」"]
    _save_calendar(assignment["id"], data)
    return data["entries"][slot_iso]


def clear_owner_topic(assignment: dict, slot_iso: str) -> None:
    data = load_calendar(assignment["id"])
    if (data["entries"].get(slot_iso) or {}).get("state") == "owner":
        data["entries"].pop(slot_iso)
        data["changes"] = data.get("changes", []) + [f"你把 {slot_iso[5:16].replace('T', ' ')} 交回給小言排"]
        _save_calendar(assignment["id"], data)


def evidence_for(assignment: dict, topic_id: str, *, now: Optional[float] = None) -> Optional[dict[str, Any]]:
    """A news topic as it stands now, with its evidence items (None when no longer usable)."""
    profile = sources.profile_for_assignment(assignment)
    found = {c["id"]: c for c in _discover(assignment, profile, now=now)}
    chosen = found.get(topic_id)
    if not chosen or chosen["status"] != topics.READY:
        return None
    by_id = {i["id"]: i for i in store.items(profile["key"], limit=400)}
    from app.research.desk.collector import EVIDENCE_GRADES

    ev = [by_id[i] for i in chosen["items"] if i in by_id and by_id[i].get("reliability") in EVIDENCE_GRADES]
    return {"topic": chosen, "evidence": ev[:6]}


def freshness_now(assignment: dict, plan: dict, when: datetime, *, now: Optional[float] = None) -> dict[str, Any]:
    """Is this post's topic still fit to go out at `when`? Rechecked from what is stored now
    (no network): the newest date of the draft's OWN sources, when they were last seen in a
    collection, and whether a newer item has joined the same story since."""
    from app.research.desk import freshness

    cal = plan.get("calendar") or {}
    kind = cal.get("kind")
    profile = sources.profile_for_assignment(assignment)
    rules = freshness.rules(profile)
    if kind == "occasion":
        return freshness.check({"kind": "occasion", "last_day": cal.get("last_day") or ""}, when, now=now)
    if kind != "news":
        return freshness.check({"kind": kind or "evergreen"}, when, now=now)
    used = set((plan.get("research") or {}).get("items") or [])
    by_id = {i["id"]: i for i in store.items(profile["key"], limit=600)}
    mine = [by_id[i] for i in used if i in by_id]
    if not mine:
        return freshness.check({"kind": "news", "last_day": ""}, when, now=now)
    newest = max((i.get("published_at") or "" for i in mine), default="")
    newer = None
    for c in _discover(assignment, profile, now=now):
        if used & set(c.get("items") or []):
            extra = [by_id[i] for i in c["items"] if i in by_id and i not in used
                     and (by_id[i].get("published_at") or "") > newest]
            if extra:
                newer = max(extra, key=lambda i: i.get("published_at") or "")
    info = {"kind": "news", "published_at": newest,
            "last_day": freshness.last_day("news", newest=newest, expire_days=rules["news_expire_days"]),
            "verified_at": max(float(i.get("last_seen") or i.get("retrieved_at") or 0) for i in mine)}
    return freshness.check(info, when, now=now, recheck_hours=rules["recheck_hours"], newer_item=newer)


def collect_if_due(assignment: dict, *, now: Optional[float] = None) -> None:
    profile = sources.profile_for_assignment(assignment)
    if collector.due(profile, now=now):                       # only when the owner turned it on
        collector.collect(profile, now=now)


def as_sources(evidence: list[dict]) -> list[dict[str, Any]]:
    """Evidence items as the writer's numbered sources (the only facts it may use)."""
    out = []
    for it in evidence:
        date_part = it.get("published_at") or "日期不明"
        title, body = it.get("title") or "", it.get("excerpt") or ""
        text = body if title and title in body else f"{title}：{body}" if body else title
        out.append({"id": f"S{len(out) + 1}", "title": f"{it.get('publisher') or sources.host_of(it['url'])}｜{date_part}",
                    "text": text, "url": it.get("final_url") or it.get("url"),
                    "publisher": it.get("publisher") or "", "published_at": it.get("published_at") or "",
                    "reliability": it.get("reliability") or "", "item_id": it["id"]})
    return out


def _blocked_news(assignment: dict) -> list[dict[str, Any]]:
    """Time-sensitive topics that were taken off or held, and why: expired candidates, and
    drafts stopped by a freshness check when prepared or just before publishing."""
    from app.assignments import engine

    out = []
    for c in candidates(assignment):
        if c.get("kind") == "news" and c.get("expired"):
            out.append({"where": "候選主題", "title": c["title"], "why": c.get("rejected_reason") or "",
                        "published_at": c.get("published_at") or "", "last_day": c.get("last_day") or ""})
    for d in engine.store.drafts(assignment["id"]):
        if d.get("freshness_blocked") or (d.get("blocked_before_publish") and "時效" in str(d.get("hold_reason"))):
            out.append({"where": f"{str(d.get('slot'))[5:16].replace('T', ' ')} 的貼文",
                        "title": (d.get("plan") or {}).get("subject") or "", "why": d.get("hold_reason") or "",
                        "published_at": ((d.get("plan") or {}).get("calendar") or {}).get("published_at") or "",
                        "last_day": ((d.get("plan") or {}).get("calendar") or {}).get("last_day") or ""})
    for line in load_calendar(assignment["id"]).get("changes") or []:
        if "時效" in line or "過期" in line:
            out.append({"where": "行事曆", "title": "", "why": line, "published_at": "", "last_day": ""})
    return out[-30:]


def view(assignment: dict) -> dict[str, Any]:
    spec = assignment.get("spec") or {}
    profile = sources.profile_for_assignment(assignment)
    key = profile["key"]
    snapshots = store.topic_snapshots(key, limit=2)
    states = store.source_state(key)
    runs = store.runs(key, limit=3)
    cal = load_calendar(assignment["id"])
    from app.assignments import engine

    now = engine.now_local().isoformat()
    upcoming = sorted((e for k, e in cal["entries"].items() if k >= now[:10]), key=lambda e: e["slot"])
    scored = [c for c in scored_candidates(assignment) if c.get("score")][:15] if profile.get("enabled") else []
    return {
        "calendar": upcoming, "calendar_changes": cal.get("changes", [])[-12:][::-1],
        "proposals": [p for p in cal.get("proposals") or []
                      if p.get("category") not in memory.approved_categories(assignment["id"])],
        "calendar_planned_at": cal.get("planned_at"), "calendar_mix": calendar.mix_summary(
            [e for e in upcoming if e["slot"] >= now]),
        "scored": [{k: c.get(k) for k in ("id", "title", "kind", "pillar", "category", "score", "explain")}
                   for c in scored],
        "categories": {"approved": memory.load(assignment["id"]).get("approved_categories") or [],
                       "simulated": memory.load(assignment["id"]).get("simulated_categories") or []},
        "blocked_news": _blocked_news(assignment) if profile.get("enabled") else [],
        "freshness_rules": expiry.rules(profile),
        "weights": scoring.WEIGHTS, "weight_names": scoring.NAMES,
        "rules": {"lock_h": calendar.LOCK_H, "replace_margin": calendar.REPLACE_MARGIN,
                  "news_share": calendar.NEWS_SHARE},
        "enabled": bool(profile.get("enabled")), "auto_collect": bool(profile.get("auto_collect")),
        "configured": bool((spec.get("research") or {}).get("sources")),
        "freshness_days": profile.get("freshness_days"), "pillars": profile.get("pillars"),
        "sources": [{**s, "kind_zh": sources.KIND_NAMES.get(s["kind"], s["kind"]),
                     "state": states.get(s["id"]) or {}} for s in profile.get("sources") or []],
        "items": [collector.describe(i) for i in store.items(key, limit=60)],
        "topics": snapshots[0]["topics"] if snapshots else [],
        "topics_at": snapshots[0]["at"] if snapshots else None,
        "changes": topics.diff(snapshots[1]["topics"], snapshots[0]["topics"]) if len(snapshots) > 1 else None,
        "runs": runs, "method_note": topics.METHOD_NOTE, "rule_vs_ai": topics.RULE_VS_AI,
        "user_agent": fetch.USER_AGENT, "min_gap_s": fetch.MIN_GAP_S,
    }
