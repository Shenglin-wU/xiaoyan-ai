"""What 小言 remembers about ONE account's content (Phase 2, owner 2026-11-16).

One file per assignment (DATA_ROOT/assignments/editorial/<id>.json) - an account's memory
is never read for another account. It keeps:

  published   the subjects (topic + angle), opening lines and media of posts that went out;
  rejected    drafts the owner sent back, with the reason - a rejected subject is not
              planned again for `REJECT_REST_DAYS`, and a new draft too close to a
              rejected one is held: a rejected draft is NEVER published later;
  edited      what the owner changed in a draft before approving it, and what that says
              about their taste (shorter, no emoji, no hashtags, fewer exclamation marks);
  feedback    what the owner said about the writing (「少用驚嘆號」「多講社區」);
  avoid       topics the owner said never to write about (on top of the assignment's rules);
  media_used  how often each approved file was used, and for which subject.

`for_writer` turns it into the short brief a writer gets; `view` is what the page shows.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Optional

from app import paths
from app.files import atomic

KEEP = 200
REJECT_REST_DAYS = 30
_LOCK = threading.RLock()
_EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF☀-➿]")
_HASHTAG_RE = re.compile(r"(?<![\w#])#[^\s#]+")


def _path(assignment_id: int) -> Path:
    return Path(paths.DATA_ROOT) / "assignments" / "editorial" / f"{int(assignment_id)}.json"


def _empty() -> dict[str, Any]:
    return {"published": [], "rejected": [], "edited": [], "feedback": [], "avoid": [],
            "media_used": {}, "styles": [], "approved_categories": []}


def load(assignment_id: int) -> dict[str, Any]:
    with _LOCK:
        try:
            data = json.loads(_path(assignment_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        return {**_empty(), **data}


def _save(assignment_id: int, data: dict[str, Any]) -> None:
    for key in ("published", "rejected", "edited", "feedback"):
        data[key] = data[key][-KEEP:]
    atomic.write_text(_path(assignment_id), json.dumps(data, ensure_ascii=False, indent=1))


def _subject(draft: dict) -> dict[str, Any]:
    plan = draft.get("plan") or {}
    out: dict[str, Any] = {"topic": str(plan.get("topic") or ""), "angle": str(plan.get("angle") or "")}
    research = plan.get("research") or {}
    if research.get("items"):               # which collected items it used: never written twice
        out["research_topic"] = research.get("topic_id") or ""
        out["research_items"] = list(research["items"])
    cal = plan.get("calendar") or {}
    pillar = cal.get("pillar") or research.get("pillar")
    if pillar:                              # which pillar it served: the account's gaps are counted by it
        out["pillar"] = pillar
    return out


def approve_category(assignment_id: int, category: str, *, simulated: bool = False) -> None:
    """The owner agreed to a kind of topic for a pillar (「居家節能|時事」). Kept with the
    account's permissions (M6), with who agreed and when; a simulation's agreement is
    marked as one and never counts as the owner's."""
    from app.assignments import permissions

    category = (category or "").strip()
    if category:
        permissions.grant(assignment_id, "category", category, source="simulation" if simulated else "owner")


def withdraw_category(assignment_id: int, category: str, *, by: str = "owner", reason: str = "") -> None:
    from app.assignments import permissions

    permissions.revoke(assignment_id, "category", category, by=by, reason=reason)


def approved_categories(assignment_id: int) -> set[str]:
    from app.assignments import permissions

    return permissions.granted_scopes(assignment_id, "category")


def first_line(text: str) -> str:
    """The opening, as compared between posts: emoji and spacing do not make it new."""
    for line in (text or "").splitlines():
        bare = re.sub(r"\s+", "", _EMOJI_RE.sub("", line))
        if bare:
            return bare[:40]
    return ""


# ── what happened to a draft ─────────────────────────────────────────────────────
def note_published(assignment_id: int, draft: dict) -> None:
    with _LOCK:
        data = load(assignment_id)
        data["published"].append({**_subject(draft), "slot": draft.get("slot"), "opening": first_line(draft.get("text") or ""),
                                  "text": (draft.get("text") or "")[:600], "media": draft.get("media") or [],
                                  "post_id": draft.get("post_id") or "", "at": time.time()})
        for m in draft.get("media") or []:
            entry = data["media_used"].setdefault(m, {"count": 0, "subjects": []})
            entry["count"] += 1
            entry["subjects"] = (entry["subjects"] + [_subject(draft)["topic"]])[-10:]
            entry["last_slot"] = draft.get("slot")
        _save(assignment_id, data)


def note_rejected(assignment_id: int, draft: dict, reason: str = "") -> None:
    with _LOCK:
        data = load(assignment_id)
        data["rejected"].append({**_subject(draft), "slot": draft.get("slot"), "reason": (reason or "")[:200],
                                 "text": (draft.get("text") or "")[:600], "at": time.time()})
        _save(assignment_id, data)


def _taste(before: str, after: str) -> list[str]:
    """What an edit says about how the owner likes it written."""
    out = []
    if len(after) < len(before) * 0.75:
        out.append("寫短一點")
    if _EMOJI_RE.search(before) and not _EMOJI_RE.search(after):
        out.append("不要用表情符號")
    if _HASHTAG_RE.search(before) and not _HASHTAG_RE.search(after):
        out.append("不要加 hashtag")
    if before.count("！") + before.count("!") > after.count("！") + after.count("!"):
        out.append("少用驚嘆號")
    return out


def note_edited(assignment_id: int, draft: dict, before: str, after: str) -> list[str]:
    with _LOCK:
        data = load(assignment_id)
        taste = _taste(before or "", after or "")
        data["edited"].append({**_subject(draft), "slot": draft.get("slot"), "before": (before or "")[:600],
                               "after": (after or "")[:600], "taste": taste, "at": time.time()})
        for t in taste:
            if t not in data["styles"]:
                data["styles"].append(t)
        _save(assignment_id, data)
        return taste


def add_feedback(assignment_id: int, text: str) -> None:
    text = (text or "").strip()
    if not text:
        return
    with _LOCK:
        data = load(assignment_id)
        data["feedback"].append({"text": text[:200], "at": time.time()})
        _save(assignment_id, data)


def add_avoid(assignment_id: int, topic: str) -> None:
    topic = (topic or "").strip()
    if not topic:
        return
    with _LOCK:
        data = load(assignment_id)
        if topic not in data["avoid"]:
            data["avoid"].append(topic[:40])
        _save(assignment_id, data)


def remove_style(assignment_id: int, style: str) -> None:
    with _LOCK:
        data = load(assignment_id)
        data["styles"] = [s for s in data["styles"] if s != style]
        _save(assignment_id, data)


# ── what the planner and the writer read ─────────────────────────────────────────
def _within(entry: dict, days: float, now_slot: Optional[str]) -> bool:
    """Is the entry within `days` of the slot being planned? Slots, not wall time, so a
    simulated week reads the same as a real one."""
    try:
        ref = _as_local(now_slot) if now_slot else None
        at = _as_local(entry.get("slot"))
    except (TypeError, ValueError):
        return True
    if ref is None:
        return True
    return abs((ref - at).total_seconds()) <= days * 86400


def _as_local(text):
    """A stored time as an aware datetime. A time written without a zone (a demo script's
    `datetime.now()`) is the assignment's own local time - mixed with a zoned slot it raised
    TypeError, and the whole assignment's tick failed every minute (2026-11-18)."""
    from datetime import datetime

    from app.assignments import engine

    at = datetime.fromisoformat(str(text))
    return at.replace(tzinfo=engine.tz()) if at.tzinfo is None else at


def recent_subjects(assignment_id: int, *, days: float, slot: Optional[str] = None) -> list[dict]:
    return [e for e in load(assignment_id)["published"] if _within(e, days, slot)]


def rejected_subjects(assignment_id: int, *, slot: Optional[str] = None) -> list[dict]:
    return [e for e in load(assignment_id)["rejected"] if _within(e, REJECT_REST_DAYS, slot)]


def for_writer(assignment_id: int, *, slot: Optional[str] = None) -> dict[str, Any]:
    data = load(assignment_id)
    approved = [e for e in data["published"]][-3:]
    edits = [e for e in data["edited"]][-2:]
    return {
        "recent_openings": [e["opening"] for e in data["published"][-6:] if e.get("opening")],
        "recent_subjects": [f"{e['topic']}（{e['angle']}）" for e in data["published"][-8:]],
        "approved_examples": [e["text"] for e in approved],
        "owner_edits": [{"before": e["before"], "after": e["after"]} for e in edits],
        "styles": list(data["styles"]),
        "feedback": [f["text"] for f in data["feedback"][-5:]],
        "avoid": list(data["avoid"]),
        "rejected": [{"subject": f"{e['topic']}（{e['angle']}）", "reason": e.get("reason") or ""}
                     for e in data["rejected"][-5:]],
    }


def view(assignment_id: int) -> dict[str, Any]:
    data = load(assignment_id)
    return {
        "published": [{k: e.get(k) for k in ("slot", "topic", "angle", "opening", "media")} for e in data["published"][-20:]][::-1],
        "rejected": [{k: e.get(k) for k in ("slot", "topic", "angle", "reason")} for e in data["rejected"][-20:]][::-1],
        "edited": [{k: e.get(k) for k in ("slot", "topic", "taste")} for e in data["edited"][-10:]][::-1],
        "feedback": data["feedback"][-10:][::-1], "avoid": data["avoid"], "styles": data["styles"],
        "media_used": data["media_used"], "approved_categories": data.get("approved_categories") or [],
        "simulated_categories": data.get("simulated_categories") or [],
    }


def forget(assignment_id: int) -> None:
    try:
        _path(assignment_id).unlink()
    except Exception:  # noqa: BLE001
        pass


def forget_all() -> None:
    try:
        folder = Path(paths.DATA_ROOT) / "assignments" / "editorial"
        for p in folder.glob("*.json"):
            p.unlink()
    except Exception:  # noqa: BLE001
        pass
