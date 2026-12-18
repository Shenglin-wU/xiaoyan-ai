"""A rolling seven-day editorial calendar (Phase 3, M4) - rules only, no AI.

Every posting time in the next seven days gets a topic:

  owner      the owner chose it - never changed by 小言
  prepared   a draft already exists for it - left as it is
  locked     less than LOCK_H hours away - not changed, unless its topic stopped being
             usable (a word the owner now avoids, rejected, a duplicate): then it is
             replaced and the change is said, because safety comes before stability
  tentative  further away - kept, unless the topic stopped being usable or a new one
             scores at least REPLACE_MARGIN points higher (「明顯更好」); right after new
             performance results (M7), a smaller margin for at most two slots, said so
  empty      nothing usable - the page asks the owner for a direction

The week's mix: the same pillar not on two posts in a row (when anything else is there),
news at most half the week, at least one evergreen post in the week, never one topic
twice. A topic of a kind the owner has not agreed to yet for that pillar is a PROPOSAL:
it is listed for the owner (`proposals`) and takes no posting time until they agree.

`plan` is pure; the caller keeps the result.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any, Optional

from app.research.desk import scoring, topics

WEEK_DAYS = 7
LOCK_H = 24
REPLACE_MARGIN = 15.0
RESULTS_MARGIN = 1.5       # M7: after new results, a tentative slot changes for this much more,
RESULTS_PERF_GAP = 2.0     # at least this much of it from the 「過去成效」 part (results caused it),
MAX_RESULT_SWAPS = 2       # and no more than this many slots each time results change
NEWS_SHARE = 0.5
STATE_ZH = {"owner": "你指定", "prepared": "已準備草稿", "locked": "鎖定（24 小時內）", "tentative": "暫定",
            "empty": "沒有合適的主題"}


def is_proposal(c: dict, approved: set[str]) -> bool:
    """A kind of topic the owner has not agreed to yet for this pillar (evergreen topics are
    the owner's own pillars; the owner's own entries are theirs)."""
    return c.get("kind") not in ("evergreen", "owner") and c.get("category") not in approved


def proposals(candidates: list[dict], approved: set[str], *, recent_subjects: list[str], limit: int = 6,
              needs_media: bool = False, media_names: list[str] = ()) -> list[dict[str, Any]]:
    """The best READY topics of kinds not agreed yet - shown to the owner, never scheduled."""
    out = []
    for c in candidates:
        if c.get("status") == topics.READY and is_proposal(c, approved):
            sc = scoring.score(c, recent_subjects=recent_subjects, needs_media=needs_media, media_names=list(media_names))
            out.append({"topic_id": c["id"], "title": c["title"], "kind": c["kind"], "pillar": c.get("pillar") or "",
                        "category": c.get("category") or "", "score": sc["total"], "parts": sc["parts"],
                        "explain": c.get("explain") or {}})
    out.sort(key=lambda p: -p["score"])
    return out[:limit]


def _entry(slot: datetime, c: dict, sc: dict, state: str, why: str, approved: set[str]) -> dict[str, Any]:
    proposal = is_proposal(c, approved)
    return {"slot": slot.isoformat(), "topic_id": c["id"], "title": c["title"], "kind": c["kind"],
            "last_day": c.get("last_day"), "published_at": c.get("published_at") or c.get("occasion_date") or "",
            "pillar": c.get("pillar") or "", "angle": c.get("angle") or "", "category": c.get("category") or "",
            "proposal": proposal, "score": sc["total"], "parts": sc["parts"], "state": state,
            "state_zh": STATE_ZH[state], "why": why}


def plan(slots: list[datetime], candidates: list[dict], previous: dict[str, dict], *, now: datetime,
         recent_subjects: list[str], approved_categories: set[str], prepared: dict[str, dict],
         needs_media: bool = False, media_names: list[str] = (),
         history: list[dict] = (), results: Optional[dict] = None,
         results_changed: bool = False) -> tuple[list[dict], list[str]]:
    """(entries in slot order, what changed and why).

    `results` (M7): the account's past results, read by the score's 「過去成效」 part.
    `results_changed`: new numbers arrived since the last plan. Then - and only then - a
    TENTATIVE slot may be given to a topic that scores RESULTS_MARGIN more, at least
    RESULTS_PERF_GAP of it from results, and that no later day is already planned with -
    at most MAX_RESULT_SWAPS slots a time. Owner, prepared and locked slots,
    freshness, the mix rules and the agreed kinds of topic are all exactly as without
    results: an expired topic stays expired however well its kind did.

    `history`: the posts already made or prepared before these slots ({slot, kind,
    pillar}). The mix rules hold over ANY seven days in a row, not only over the seven
    being planned: without it every day's plan had its own allowance of news, and one real
    week carried five news posts."""
    # Only kinds of topic the owner agreed to take a posting time; the others are proposals
    # (see `proposals`) - a proposal on the calendar would leave that day without a post.
    usable = {c["id"]: c for c in candidates
              if c.get("status") == topics.READY and not is_proposal(c, approved_categories)}
    by_id = {c["id"]: c for c in candidates}
    slots = sorted(slots)
    news_cap = max(1, math.floor(WEEK_DAYS * NEWS_SHARE))
    past = sorted((h for h in history if h.get("slot")), key=lambda h: h["slot"])
    entries: list[dict] = []
    changes: list[str] = []

    def week_titles(skip: Optional[str] = None) -> list[str]:
        return [e["title"] for e in entries if e.get("topic_id") != skip and e.get("title")]

    def scored(c: dict, i: Optional[int] = None) -> dict:
        if i is not None and c.get("kind") == "evergreen" and c.get("pillar"):
            # A pillar planned earlier this week has been 「written」 by then: its wait is
            # counted from that day, or one long-waiting pillar would take every other slot.
            earlier = [e["slot"] for e in entries if e.get("pillar") == c["pillar"] and e.get("slot", "") < slots[i].isoformat()]
            if earlier:
                waited = (slots[i].date() - datetime.fromisoformat(max(earlier)).date()).days
                if c.get("gap_days") is None or waited < c["gap_days"]:
                    c = {**c, "gap_days": waited}
        return scoring.score(c, recent_subjects=recent_subjects, week_titles=week_titles(c["id"]),
                             needs_media=needs_media, media_names=list(media_names), results=results)

    def perf(sc: dict) -> dict:
        return next((p for p in sc["parts"] if p["key"] == "performance"), {"points": 0.0, "why": ""})

    swaps = 0

    def the_six_before(i: int) -> list[dict]:
        """The posts in the six days before slot i (history and what is planned before it)."""
        start = (slots[i] - timedelta(days=WEEK_DAYS - 1)).isoformat()
        return [p for p in [*past, *entries] if start <= p.get("slot", "") < slots[i].isoformat() and p.get("kind")]

    def in_time(c: dict, i: int) -> bool:
        """A time-sensitive topic only on or before its last day (freshness.py)."""
        last = c.get("last_day")
        if c.get("kind") not in ("news", "occasion"):
            return True
        return bool(last) and slots[i].date().isoformat() <= last

    def allowed(c: dict, i: int, *, strict: bool) -> bool:
        if any(e.get("topic_id") == c["id"] for e in entries):
            return False
        if not in_time(c, i):
            return False
        before = the_six_before(i)
        if c["kind"] == "news" and sum(1 for e in before if e.get("kind") == "news") >= news_cap:
            return False
        last = (entries or past)[-1] if (entries or past) else None
        if strict and last and last.get("pillar") and last["pillar"] == c.get("pillar"):
            return False
        if strict and len(before) >= WEEK_DAYS - 1 and not any(e.get("kind") == "evergreen" for e in before) \
                and c["kind"] != "evergreen":
            return False                                  # six days without an evergreen post: this one is
        return True

    def best(i: int, exclude: frozenset = frozenset()) -> tuple[Optional[dict], Optional[dict], str]:
        for strict in (True, False):
            pool = [(c, scored(c, i)) for c in usable.values() if c["id"] not in exclude and allowed(c, i, strict=strict)]
            if pool:
                c, sc = max(pool, key=lambda p: (p[1]["total"], p[0].get("newest") or ""))
                return c, sc, "" if strict else "（為了有主題可排，放寬了「同主軸不連續」或「每週一篇常青」）"
        return None, None, ""

    def urgent(i: int) -> Optional[tuple[dict, dict]]:
        """M8-A: a topic the editor marked important and time-sensitive (only READY topics of
        an agreed kind, by a date no later than their freshness allows - app/social/ai_editor)
        that is not already planned on a day in time. The mix rules still apply."""
        day = slots[i].date().isoformat()
        in_time_later = {e.get("topic_id") for k, e in previous.items()
                         if k > slots[i].isoformat() and k[:10] <= str((usable.get(e.get("topic_id")) or {}).get("act_by") or "")}
        pool = [c for c in usable.values() if c.get("urgent") and str(c.get("act_by") or "") >= day
                and c["id"] not in in_time_later]
        for strict in (True, False):
            ok = [(c, scored(c, i)) for c in pool if allowed(c, i, strict=strict)]
            if ok:
                return max(ok, key=lambda p: ((p[0].get("ai") or {}).get("relevance", 0), p[1]["total"]))
        return None

    def urgent_why(c: dict, replaced: str = "") -> str:
        label = (c.get("ai") or {}).get("label") or "AI"
        return (f"{label}判斷「{c['title'][:20]}」重要且有時效，最晚 {str(c.get('act_by'))[5:].replace('-', '/')} 要發，排在這天"
                + (f"；原本暫定的「{replaced[:20]}」改天再排" if replaced else ""))

    for i, slot in enumerate(slots):
        key = slot.isoformat()
        prev = previous.get(key)
        if key in prepared:
            d = prepared[key]
            entries.append({**(prev or {}), "slot": key, "state": "prepared", "state_zh": STATE_ZH["prepared"],
                            "title": (prev or {}).get("title") or (d.get("plan") or {}).get("subject") or "",
                            "kind": (prev or {}).get("kind") or "", "pillar": (prev or {}).get("pillar") or "",
                            "why": f"草稿已準備（{d.get('status_zh') or d.get('status')}）"})
            continue
        if prev and prev.get("state") == "owner":
            entries.append(prev)
            continue
        locked = (slot - now).total_seconds() <= LOCK_H * 3600
        kept = usable.get(prev.get("topic_id")) if prev else None
        why_gone = ""
        if kept is not None and not in_time(kept, i):
            # Freshness comes before a lock: an expired topic is never kept for its slot.
            why_gone = f"時效只到 {str(kept.get('last_day') or '?')[5:].replace('-', '/')}，排在 {slot.strftime('%m/%d')} 會過期"
            kept = None
        if prev and kept is None and prev.get("topic_id") and not why_gone:
            gone = by_id.get(prev["topic_id"])
            why_gone = ((gone or {}).get("rejected_reason") or "；".join((gone or {}).get("review_reasons") or [])
                        or ("這一類主題你沒有同意（或收回了同意）" if gone and is_proposal(gone, approved_categories) else "")
                        or "這個主題已經不在候選清單裡（資料過期或被移除）")
        if kept is not None:
            sc = scored(kept, i)
            if locked:
                entries.append(_entry(slot, kept, sc, "locked", prev.get("why") or "", approved_categories))
                continue
            u = None if kept.get("urgent") else urgent(i)
            if u is not None and u[0]["id"] != kept["id"]:
                why = urgent_why(u[0], kept["title"])
                entries.append({**_entry(slot, u[0], u[1], "tentative", why, approved_categories), "urgent": True})
                changes.append(f"{key[5:16].replace('T', ' ')}：{why}")
                continue
            if not allowed(kept, i, strict=True):
                c, csc, note = best(i)
                if c is not None and c["id"] != kept["id"]:
                    why = f"原本暫定的「{kept['title'][:20]}」會讓這週的組合不符合規則（時事太多、同主軸連續或缺常青題），改成這個{note}"
                    entries.append(_entry(slot, c, csc, "tentative", why, approved_categories))
                    changes.append(f"{key[5:16].replace('T', ' ')}：{why}")
                    continue
            c, csc, _ = best(i)
            if c is not None and c["id"] != kept["id"] and csc["total"] >= sc["total"] + REPLACE_MARGIN:
                why = f"「{c['title'][:20]}」{csc['total']} 分，比原本的「{kept['title'][:20]}」{sc['total']} 分高出 {csc['total'] - sc['total']:.0f} 分，換掉"
                entries.append(_entry(slot, c, csc, "tentative", why, approved_categories))
                changes.append(f"{key[5:16].replace('T', ' ')}：{why}")
                continue
            if results_changed and swaps < MAX_RESULT_SWAPS:
                # A results swap takes a topic no later day is already planned with, so one
                # slot changes - not a chain of slots each taking the next one's topic.
                later = frozenset(e.get("topic_id") for k, e in previous.items() if k > key and e.get("topic_id"))
                # Nor the pillar the next day is planned with: that day would have to change too.
                after = [k for k in previous if k > key]
                nxt = (previous[min(after)].get("pillar") or "") if after else ""
                same = frozenset(cid for cid, cc in usable.items() if nxt and cc.get("pillar") == nxt)
                c, csc, _ = best(i, later | same)
            new_p, old_p = perf(csc or {"parts": []}), perf(sc)
            if (results_changed and swaps < MAX_RESULT_SWAPS and c is not None and c["id"] != kept["id"]
                    and csc["total"] >= sc["total"] + RESULTS_MARGIN
                    and new_p["points"] - old_p["points"] >= RESULTS_PERF_GAP):
                swaps += 1
                why = (f"成效更新後重排：「{c['title'][:20]}」{csc['total']} 分（過去成效 {new_p['points']:g}/5：{new_p['why']}），"
                       f"原本的「{kept['title'][:20]}」{sc['total']} 分（過去成效 {old_p['points']:g}/5：{old_p['why']}）")
                entries.append({**_entry(slot, c, csc, "tentative", why, approved_categories), "by_results": True,
                                "replaced": kept["title"]})
                changes.append(f"{key[5:16].replace('T', ' ')}：{why}")
                continue
            entries.append(_entry(slot, kept, sc, "tentative", prev.get("why") or "暫定，沒有明顯更好的主題", approved_categories))
            continue
        u = urgent(i)
        if u is not None:
            why = urgent_why(u[0])
            if prev and prev.get("topic_id"):
                why += f"（原本的「{prev.get('title', '')[:20]}」不能用了：{why_gone}）"
            entries.append({**_entry(slot, u[0], u[1], "locked" if locked else "tentative", why, approved_categories),
                            "urgent": True})
            changes.append(f"{key[5:16].replace('T', ' ')}：{why}")
            continue
        c, sc, note = best(i)
        if c is None:
            entries.append({"slot": key, "state": "empty", "state_zh": STATE_ZH["empty"], "title": "", "kind": "",
                            "pillar": "", "why": "沒有可以用的主題，需要你給方向（加主題或來源）"})
            changes.append(f"{key[5:16].replace('T', ' ')}：沒有合適的主題")
            continue
        if prev and prev.get("topic_id"):
            why = f"原本的「{prev.get('title', '')[:20]}」不能用了（{why_gone}），改成這個" + ("（雖然在 24 小時內）" if locked else "")
            changes.append(f"{key[5:16].replace('T', ' ')}：{why}")
        else:
            why = f"分數最高（{sc['total']} 分）" + note
            changes.append(f"{key[5:16].replace('T', ' ')}：排入「{c['title'][:24]}」")
        entries.append(_entry(slot, c, sc, "locked" if locked else "tentative", why, approved_categories))
    return entries, changes


def mix_summary(entries: list[dict]) -> dict[str, Any]:
    kinds = [e.get("kind") for e in entries if e.get("kind")]
    pillars = [e.get("pillar") for e in entries]
    repeats = sum(1 for a, b in zip(pillars, pillars[1:]) if a and a == b)
    ids = [e.get("topic_id") for e in entries if e.get("topic_id")]
    return {"slots": len(entries), "news": kinds.count("news"), "evergreen": kinds.count("evergreen"),
            "occasion": kinds.count("occasion"), "empty": sum(1 for e in entries if e.get("state") == "empty"),
            "same_pillar_in_a_row": repeats, "duplicate_topics": len(ids) - len(set(ids))}
