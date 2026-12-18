"""Candidate topics that do not come from collected news (Phase 3, M3) - all rules, no AI.

  evergreen  a pillar the owner set × a way into it (practical tip, myth, steps…). No
             outside facts are needed, so no evidence is needed. When the pillar has not
             been written for a while the candidate says so (the account's gap).
  occasion   a day people talk about, 1-10 days ahead (occasions.py), paired with the
             pillar written least lately. The pairing is a rule - whether it suits is for
             the owner (and a new kind of topic starts as a proposal, see CATEGORY below).

Every candidate has the same shape as a news topic from topics.discover, so scoring and
the calendar treat them alike. `category` = pillar|kind: a kind of topic the owner has
not agreed to yet for that pillar is a PROPOSAL until they do (news and occasions; the
evergreen pillars are the owner's own list, so those are agreed already).
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from typing import Any, Optional

from app.research.desk import occasions, topics

ANGLES = ("實用小技巧", "常見迷思", "怎麼一步步做", "常見問題", "小情境", "清單整理", "經驗分享", "新手提醒")
KIND_ZH = {"news": "時事", "occasion": "節日", "evergreen": "常青"}


def category(pillar: str, kind: str) -> str:
    return f"{pillar}|{KIND_ZH.get(kind, kind)}"


def _id(*parts: str) -> str:
    return "t" + hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:10]


def last_written(history: dict, pillar: str, today: date) -> Optional[int]:
    """Days since this pillar last went out (by the published entries' pillar or topic)."""
    days = []
    for e in history.get("published") or []:
        if e.get("pillar") == pillar or pillar in str(e.get("subject") or ""):
            try:
                days.append((today - datetime.fromisoformat(str(e.get("slot"))).date()).days)
            except (TypeError, ValueError):
                continue
    return min(days) if days else None


def _used_recently(history: dict, title: str) -> str:
    for e in history.get("published") or []:
        if topics.similarity(title, str(e.get("subject") or "")) >= 0.85:
            return f"{str(e.get('slot') or '')[5:10]} 發過"
    for e in history.get("rejected") or []:
        if topics.similarity(title, str(e.get("subject") or "")) >= 0.85:
            return f"你 {str(e.get('slot') or '')[5:10]} 退回過"
    return ""


def evergreen(profile: dict, history: dict, today: date) -> list[dict[str, Any]]:
    out = []
    avoid = [w for w in profile.get("avoid") or [] if w]
    for p in profile.get("pillars") or []:
        name = p["name"]
        gap = last_written(history, name, today)
        for angle in ANGLES:
            title = f"{name}（{angle}）"
            hit = [w for w in avoid if w in name]
            used = _used_recently(history, title)
            status = topics.REJECTED if (hit or used) else topics.READY
            reason = (f"碰到你說要避開的「{hit[0]}」" if hit else f"重複：{used}" if used else "")
            out.append({
                "id": _id("evergreen", name, angle), "kind": "evergreen", "title": title, "pillar": name,
                "angle": angle, "status": status, "status_zh": topics.STATUS_ZH[status], "rejected_reason": reason,
                "review_reasons": [], "gap_days": gap, "items": [], "item_titles": [], "method": topics.METHOD,
                "category": category(name, "evergreen"), "newest": "",
                "evidence": {"usable": 0, "strength": "不需要", "publishers": []},
                "explain": {"goal": f"就是你設定的主軸「{name}」，用「{angle}」的角度寫",
                            "audience": f"寫給你設定的讀者「{profile.get('audience') or '—'}」；適不適合，規則無法確認",
                            "boundaries": reason if hit else "沒有碰到你說要避開的字詞",
                            "history": (f"這個主軸 {gap} 天沒寫了" if gap is not None else "這個主軸還沒寫過")
                                       + (f"；{used}" if used else ""),
                            "evidence": "常青題不寫時事或數字，不需要外部證據"}})
    return out


def occasion_topics(profile: dict, history: dict, today: date, *, within_days: int = 10) -> list[dict[str, Any]]:
    pillars = [p["name"] for p in profile.get("pillars") or []]
    if not pillars:
        return []
    avoid = [w for w in profile.get("avoid") or [] if w]
    least = sorted(pillars, key=lambda n: -(last_written(history, n, today) if last_written(history, n, today) is not None else 9999))[0]
    out = []
    for o in occasions.upcoming(today, within_days=within_days):
        title = f"{o['name']}（{o['date'][5:].replace('-', '/')}）× {least}"
        hit = [w for w in avoid if w in o["name"]]
        used = _used_recently(history, title)
        status = topics.REJECTED if (hit or used) else topics.READY
        reason = (f"碰到你說要避開的「{hit[0]}」" if hit else f"重複：{used}" if used else "")
        out.append({
            "id": _id("occasion", o["name"], o["date"], least), "kind": "occasion", "title": title, "pillar": least,
            "occasion": o["name"], "occasion_date": o["date"], "days_until": o["days"], "last_day": o["date"],
            "status": status, "status_zh": topics.STATUS_ZH[status], "rejected_reason": reason, "review_reasons": [],
            "items": [], "item_titles": [], "method": topics.METHOD, "category": category(least, "occasion"),
            "newest": o["date"], "evidence": {"usable": 0, "strength": "不需要", "publishers": []},
            "explain": {"goal": f"{o['name']}在 {o['days']} 天後；配上最久沒寫的主軸「{least}」（這是規則組合，適不適合要你看）",
                        "audience": f"寫給你設定的讀者「{profile.get('audience') or '—'}」；適不適合，規則無法確認",
                        "boundaries": reason if hit else "沒有碰到你說要避開的字詞",
                        "history": used or "最近沒寫過這個節日",
                        "evidence": "節日日期來自這台電腦的內建日曆（國曆節日與農曆表）；文中不寫其他事實"}})
    return out
