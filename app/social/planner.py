"""The day's content plan for one account (Phase 2, owner 2026-11-16).

Before anything is written the planner looks at:
  * the assignment's goal, topics, audience and style, and its rules (topics to avoid);
  * what this account already published (editorial memory) and what is already prepared
    and waiting for another time;
  * what the owner rejected (not planned again for 30 days) and asked to avoid.

It picks a SUBJECT - a topic and an angle on it - that was not used recently, explains
why, and lists what it left out and why (shown on the page). It never invents a topic:
topics come from the owner. When every subject is used up recently, it says so and
the draft is held asking for new topics, rather than repeating one.

It also decides the media: whether this platform / account needs a picture or video,
and which approved file fits the subject best (file name words, least used, not the
same file as the last posts) - never a generated one.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from app.social import editorial_memory as memory
from app.social import platforms

# Ways into a topic. Generic on purpose: no trade, place or brand is assumed.
ANGLES = ("實用小技巧", "常見迷思", "怎麼一步步做", "常見問題", "小情境", "清單整理", "經驗分享", "新手提醒")
RECENT_DAYS = 14             # a subject published in the last two weeks is not planned again
SIMILAR = 0.6                # bigram Jaccard at which two texts count as the same post


def _bigrams(text: str) -> set[str]:
    t = re.sub(r"[\s\W_]+", "", text or "")
    return {t[i:i + 2] for i in range(len(t) - 1)} or ({t} if t else set())


def similarity(a: str, b: str) -> float:
    x, y = _bigrams(a), _bigrams(b)
    if not x or not y:
        return 0.0
    return len(x & y) / len(x | y)


def _label(topic: str, angle: str) -> str:
    return f"{topic}（{angle}）"


def _waiting_subjects(assignment: dict, slot: datetime) -> list[dict]:
    from app.assignments import engine

    out = []
    for d in engine.store.drafts(assignment["id"]):
        if d.get("status") in engine.WAITING and d.get("slot") != slot.isoformat() and d.get("plan"):
            out.append({**d["plan"], "slot": d.get("slot")})
    return out


def _prepared_lately(assignment: dict, slot: datetime, days: float = 3) -> list[dict]:
    """Drafts of the last few days that never went out (expired, failed): planned again
    every day they would repeat one subject while nobody approves. Rejected ones are
    remembered apart (30 days)."""
    from app.assignments import engine

    out = []
    for d in engine.store.drafts(assignment["id"]):
        if d.get("status") not in (engine.EXPIRED, engine.FAILED, engine.UNCERTAIN) or not d.get("plan"):
            continue
        try:
            gap = (slot - datetime.fromisoformat(str(d.get("slot")))).total_seconds()
        except (TypeError, ValueError):
            continue
        if 0 < gap <= days * 86400:
            out.append({**d["plan"], "slot": d.get("slot"), "media": d.get("media") or []})
    return out


def _research_plan(assignment: dict, slot: datetime) -> tuple[Optional[dict], str]:
    """(a plan from the research desk, or None; a note on why it was not used)."""
    from app.social import research_link

    if not research_link.enabled(assignment):
        return None, ""
    try:
        research_link.collect_if_due(assignment, now=slot.timestamp() - 3600)
        entry = research_link.calendar_entry(assignment, slot)
    except Exception as exc:  # noqa: BLE001 - research trouble never stops the day's post
        return None, f"研究台這次出錯（{type(exc).__name__}），改用你給的主題"
    if not entry or entry.get("state") == "empty" or not entry.get("title"):
        return None, "一週行事曆這個時段沒有合適的主題，改用你給的主題輪替"
    profile = platforms.profile(str((assignment.get("spec") or {}).get("platform") or ""))
    cal = {k: entry.get(k) for k in ("topic_id", "title", "kind", "pillar", "category", "proposal", "score",
                                     "state", "parts", "last_day", "published_at")}
    score_line = ("分數 " + f"{entry.get('score')}/100：" + "、".join(f"{p['name']} {p['points']:g}" for p in entry.get("parts") or [])
                  if entry.get("parts") else "")
    base = {"excluded": [], "platform": profile["key"], "calendar": cal}
    if entry.get("kind") == "owner":
        return {**base, "topic": entry["title"], "angle": "你指定的主題", "subject": _label(entry["title"], "你指定的主題"),
                "reasons": ["你在一週行事曆指定的主題", f"平台：{profile['name']}，{profile['shape']}"]}, ""
    common = [f"來自一週行事曆（{entry.get('state_zh') or entry.get('state')}）：{entry.get('why') or ''}",
              *([score_line] if score_line else []), f"判斷方式：{research_link.topics.METHOD_NOTE}"]
    if entry.get("kind") == "evergreen":
        return {**base, "topic": entry["pillar"], "angle": entry.get("angle") or ANGLES[0],
                "subject": _label(entry["pillar"], entry.get("angle") or ANGLES[0]),
                "reasons": common + [f"常青題：主軸「{entry['pillar']}」", f"平台：{profile['name']}，{profile['shape']}"]}, ""
    if entry.get("kind") == "occasion":
        return {**base, "topic": entry["title"], "angle": "節日", "subject": _label(entry["title"], "節日"),
                "reasons": common + [f"平台：{profile['name']}，{profile['shape']}"]}, ""
    found = research_link.evidence_for(assignment, str(entry.get("topic_id")), now=slot.timestamp() - 3600)
    if not found:
        return None, f"行事曆上的「{entry['title'][:20]}」現在不能用了（資料過期或不再可信），改用你給的主題輪替"
    t = found["topic"]
    ex = t["explain"]
    reasons = common + [f"為什麼適合這個帳號：{ex['goal']}", f"讀者：{ex['audience']}", f"界線：{ex['boundaries']}",
                        f"發文紀錄：{ex['history']}", f"證據：{ex['evidence']}", f"平台：{profile['name']}，{profile['shape']}"]
    srcs = research_link.as_sources(found.get("evidence") or [])
    research = {"topic_id": t["id"], "items": t["items"], "method": t["method"], "pillar": t["pillar"], "sources": srcs}
    angle = research_link.ANGLE
    try:                                    # M8-A: the editor's reading of this topic, if it is on
        from app.social import ai_editor

        ai = ai_editor.annotations_for(assignment, t["id"])
    except Exception:  # noqa: BLE001 - never stops the day's plan
        ai = {}
    if ai:
        s_of = {s["item_id"]: s["id"] for s in srcs}
        research["facts"] = [{"text": f["text"], "sources": [s_of[i] for i in f.get("items") or [] if i in s_of]}
                             for f in ai.get("facts") or []]
        research["facts"] = [f for f in research["facts"] if f["sources"]]      # only facts whose source the writer has
        research["interpretations"] = ([s["text"] for s in ai.get("interpretations") or []]
                                       + [f"{s['text']}{s.get('label') or ''}（未證實的傳聞）" for s in ai.get("rumours") or []]
                                       + [f"{s['text']}（這是某人的說法）" for s in ai.get("attributed") or []])[:6]
        research["editor"] = ai.get("label") or ""
        if ai.get("angles"):
            angle = ai["angles"][0]
        reasons = reasons + [f"{ai.get('label')}：相關程度 {ai.get('relevance')}/10，{ai.get('why') or ''}"
                             + (f"；切入角度「{angle}」" if ai.get("angles") else "")]
    return {**base, "topic": t["title"], "angle": angle, "subject": _label(t["title"], angle),
            "reasons": reasons, "research": research}, ""


def plan(assignment: dict, slot: datetime) -> dict[str, Any]:
    spec = assignment.get("spec") or {}
    aid = assignment["id"]
    when = slot.isoformat()
    researched, research_note = _research_plan(assignment, slot)
    if researched:
        return researched
    result = _rotation_plan(assignment, slot, spec, aid, when)
    if research_note:
        result["research_note"] = research_note
        if result.get("reasons") is not None:
            result["reasons"] = [research_note, *result["reasons"]]
        elif result.get("why"):
            result["why"] = f"{research_note}。{result['why']}"
    return result


def _rotation_plan(assignment: dict, slot: datetime, spec: dict, aid: int, when: str) -> dict[str, Any]:
    topics = [t for t in (spec.get("topics") or []) if t] or ([spec["goal"]] if spec.get("goal") else [])
    avoid = [w for w in (spec.get("avoid") or []) + memory.load(aid)["avoid"] if w]
    recent = memory.recent_subjects(aid, days=RECENT_DAYS, slot=when)
    rejected = memory.rejected_subjects(aid, slot=when)
    waiting = _waiting_subjects(assignment, slot)
    profile = platforms.profile(str(spec.get("platform") or ""))
    excluded: list[dict[str, str]] = []
    if not topics:
        return {"topic": "", "angle": "", "why": "這個帳號還沒有設定主題，請先告訴我要寫哪些主題", "excluded": []}

    usable = []
    for t in topics:
        hit = next((w for w in avoid if w in t), "")
        if hit:
            excluded.append({"subject": t, "why": f"你說要避開「{hit}」"})
        else:
            usable.append(t)
    if not usable:
        return {"topic": "", "angle": "", "why": "設定的主題都碰到你說要避開的內容，請換主題", "excluded": excluded}

    lately = _prepared_lately(assignment, slot)

    def last_used(topic: str) -> str:
        """When the topic last went out - or was prepared and never went out."""
        return max([str(e.get("slot") or "") for e in recent + lately if e.get("topic") == topic] or [""])

    # Least recently used topic first; the order of the owner's list breaks ties.
    ordered = sorted(usable, key=lambda t: (last_used(t), usable.index(t)))
    taken = [(e.get("topic"), e.get("angle"), "最近 14 天發過") for e in recent]
    taken += [(e.get("topic"), e.get("angle"), "你退回過") for e in rejected]
    taken += [(e.get("topic"), e.get("angle"), f"已經排在 {str(e.get('slot'))[5:16].replace('T', ' ')}") for e in waiting]
    taken += [(e.get("topic"), e.get("angle"), "最近準備過但沒有發出") for e in lately]
    start = len(memory.load(aid)["published"]) + len(rejected) + len(lately)
    for topic in ordered:
        angles = list(ANGLES[start % len(ANGLES):]) + list(ANGLES[:start % len(ANGLES)])
        for angle in angles:
            label = _label(topic, angle)
            clash = next((why for (t2, a2, why) in taken
                          if t2 and a2 and (similarity(label, _label(t2, a2)) >= 0.85)), "")
            if clash:
                if len(excluded) < 12:
                    excluded.append({"subject": label, "why": clash})
                continue
            reasons = [f"主題「{topic}」" + (f"上次用在 {last_used(topic)[5:10]}" if last_used(topic) else "最近還沒寫過"),
                       f"切入角度「{angle}」最近沒用過",
                       f"平台：{profile['name']}，{profile['shape']}"]
            if spec.get("audience"):
                reasons.append(f"寫給：{spec['audience']}")
            return {"topic": topic, "angle": angle, "subject": label, "reasons": reasons,
                    "excluded": excluded, "platform": profile["key"]}
    return {"topic": "", "angle": "", "excluded": excluded,
            "why": "這些主題最近都寫過或排過了，不想重複；請加幾個新主題，或等過幾天"}


def too_close(assignment_id: int, text: str, *, slot: str) -> str:
    """'' or why this text repeats a recent post or a rejected draft."""
    for e in memory.recent_subjects(assignment_id, days=RECENT_DAYS, slot=slot):
        if similarity(text, e.get("text") or "") >= SIMILAR:
            return f"和 {str(e.get('slot'))[5:10]} 發過的那篇內容太像"
    for e in memory.rejected_subjects(assignment_id, slot=slot):
        if similarity(text, e.get("text") or "") >= SIMILAR:
            return f"和你 {str(e.get('slot'))[5:10]} 退回的那篇太像（退回的內容不會再發）"
    return ""


# ── media ────────────────────────────────────────────────────────────────────────
def pick_media(assignment: dict, chosen: dict[str, Any]) -> dict[str, Any]:
    """{'needed', 'kinds', 'files': [path] or [], 'why', ...}: the authorised media library
    (M5, app/media_library/match.py) - folders this account may use, every file's facts,
    copies, reuse, the platform's reference requirements, with the reasons."""
    from app.media_library import match

    spec = assignment.get("spec") or {}
    platform = str(spec.get("platform") or "")
    kind = str(spec.get("media_kind") or "")
    needed = platforms.needs_media(platform, kind)
    kinds = platforms.media_kinds(platform, kind)
    return match.choose(assignment, chosen, platform=platform, kinds=kinds, needed=needed)


def may_show(assignment: dict, path: str) -> Optional[Path]:
    """The file, when it sits in a folder this account may use (for the preview) - or the
    thumbnail 小言 made of one."""
    from app.assignments import permissions
    from app.media_library import index

    try:
        p = Path(path).resolve()
    except OSError:
        return None
    if p.parent == index.thumbs_dir().resolve() and p.suffix == ".jpg":
        row = None
        with index.connect() as con:
            row = con.execute("SELECT folder FROM files WHERE thumb=?", (str(p),)).fetchone() \
                or con.execute("SELECT folder FROM files WHERE hash=?", (p.stem,)).fetchone()
        allowed = permissions.granted_scopes(int(assignment["id"]), "media_folder")
        return p if row and p.is_file() and row["folder"] in allowed else None
    folders = set(permissions.granted_scopes(int(assignment["id"]), "media_folder"))
    for folder in folders:
        try:
            root = Path(folder).resolve()
        except OSError:
            continue
        if p.is_file() and root in p.parents and p.suffix.lower() in index.IMAGE_EXTS + index.VIDEO_EXTS:
            return p
    return None
