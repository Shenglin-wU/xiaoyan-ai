"""The unified social management view (M9-B): one ongoing assignment across several
destinations, each with its own plan, what 小言 can complete and what needs the owner,
the visible operation in progress, errors and recovery. Local only (127.0.0.1).

Read-mostly: the owner's decisions (approve a draft, pause / resume a destination or the
whole group, run the scheduler as if it were a given time) go through the same engine
functions as the /assignments page.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from app import paths
from app.assignments import engine, store

router = APIRouter()


@router.get("/social-manage", response_class=HTMLResponse)
def page() -> str:
    return (paths.WEB_STATIC_PATH / "social_manage.html").read_text(encoding="utf-8")


def _destination_view(a: dict, local: datetime) -> dict[str, Any]:
    from app.social import account_guard, destinations
    from app.social.assignment import SocialHandler

    dest = SocialHandler.destination(a)
    info = destinations.describe(dest)
    drafts = sorted(store.drafts(a["id"]), key=lambda d: (d.get("slot") or "", d.get("updated_at") or 0), reverse=True)
    latest = drafts[0] if drafts else None
    paused = account_guard.paused(str(dest.get("platform") or ""))
    waiting = [d for d in drafts if d.get("status") in (engine.NEEDS_APPROVAL, engine.HELD)]
    return {
        "id": a["id"], "title": a.get("title"), "status": a.get("status"), "paused_reason": a.get("paused_reason", ""),
        "destination": {**info, "identity": dest.get("identity") or dest.get("name"), "entry_url": dest.get("entry_url", "")},
        "schedule": a.get("schedule") or {}, "upcoming": [s.isoformat() for s in engine.upcoming(a, now=local)]
        if a.get("status") == store.ACTIVE else [],
        "style": (a.get("spec") or {}).get("style", ""), "topics": (a.get("spec") or {}).get("topics") or [],
        "auto_publish": bool((a.get("approval") or {}).get("auto_publish")),
        "identity_confirmed": _identity_confirmed(a, dest),
        "platform_paused": paused or None,
        "latest": _draft_view(latest) if latest else None,
        "waiting_for_you": [_draft_view(d) for d in waiting[:3]],
        "history": [{"at": h.get("at"), "kind": h.get("kind"), "message": h.get("message")}
                    for h in store.history(a["id"], limit=8)],
    }


def _identity_confirmed(a: dict, dest: dict) -> bool:
    from app.assignments import permissions
    from app.social import visible_publisher

    who = str(dest.get("identity") or dest.get("name") or "")
    return permissions.identity_confirmed(a["id"], who,
                                          real_platform=not visible_publisher.is_local(str(dest.get("entry_url") or "")))


def _draft_view(d: dict) -> dict[str, Any]:
    plan = d.get("plan") or {}
    return {"id": d.get("id"), "slot": d.get("slot"), "status": d.get("status"),
            "status_zh": engine.status_zh(str(d.get("status") or "")), "subject": plan.get("subject") or plan.get("topic") or "",
            "text": (d.get("text") or "")[:400], "hold_reason": d.get("hold_reason") or "", "result": d.get("result") or "",
            "handoff": bool(d.get("handoff")), "retries": int(d.get("retries") or 0),
            "media": [Path(m).name for m in d.get("media") or []], "has_facts": bool(d.get("has_facts")),
            "screens": [str(x) for x in (d.get("screen") or {}).get("screens") or []][-6:],
            "needs_identity": str((d.get("screen") or {}).get("stage") or "") == "identity_unconfirmed",
            "recovered": bool(d.get("recovered_after_restart") or d.get("interrupted_before_press"))}


@router.get("/api/social/overview")
def overview(at: Optional[str] = None) -> dict[str, Any]:
    from app.runtime import run_ledger
    from app.social import visible_publisher

    local = engine.now_local(datetime.fromisoformat(at).replace(tzinfo=engine.tz()) if at else None)
    groups = []
    for g in store.groups():
        members = [store.get(i) for i in g.get("members") or []]
        groups.append({"id": g["id"], "title": g.get("title"), "said": g.get("said", ""),
                       "destinations": [_destination_view(a, local) for a in members if a]})
    runs = [{"key": r.get("key"), "title": r.get("title"), "platform": r.get("platform"), "status": r.get("status"),
             "note": r.get("note"), "scheduled_at": r.get("scheduled_at")} for r in run_ledger.recent(30, kind="post")]
    return {"now": local.isoformat(), "groups": groups, "live": visible_publisher.live_operation(), "runs": runs}


@router.get("/api/social/live")
def live() -> dict[str, Any]:
    from app.social import visible_publisher

    return visible_publisher.live_operation()


@router.get("/api/social/screen")
def screen(path: str) -> FileResponse:
    """A screenshot the visible publisher took of its OWN window (only from its evidence
    folder - never any other file)."""
    root = (Path(paths.DATA_ROOT) / "assignments" / "screen_evidence").resolve()
    p = Path(path).resolve()
    if not p.is_relative_to(root) or p.suffix.lower() != ".png" or not p.is_file():
        raise HTTPException(404, "沒有這張畫面")
    return FileResponse(str(p))


@router.post("/api/social/destinations/{assignment_id}/identity/{action}")
def identity_action(assignment_id: int, action: str) -> dict[str, Any]:
    """The owner looked at the destination and confirms (or withdraws) which account it is
    signed in as. Only this page, only the owner: 小言 never confirms an identity itself."""
    from app.assignments import permissions
    from app.social.assignment import SocialHandler

    a = store.get(assignment_id)
    if not a or a.get("kind") != "social":
        raise HTTPException(404, "沒有這個目的地")
    who = str(SocialHandler.destination(a).get("identity") or SocialHandler.destination(a).get("name") or "")
    if action == "confirm":
        permissions.grant(assignment_id, "identity", who, source="owner",
                          note_text=f"你確認這個目的地登入的是「{who}」（{permissions.IDENTITY_CONFIRM_DAYS} 天內有效）")
    elif action == "withdraw":
        permissions.revoke(assignment_id, "identity", who, by="owner", reason="你收回了身分確認")
    else:
        raise HTTPException(400, "不認得的動作")
    return {"ok": True, **overview()}


@router.post("/api/social/groups/{group_id}/{action}")
def group_action(group_id: int, action: str) -> dict[str, Any]:
    if not store.get_group(group_id):
        raise HTTPException(404, "沒有這個長期任務")
    if action == "pause":
        engine.pause_group(group_id)
    elif action == "resume":
        engine.resume_group(group_id)
    else:
        raise HTTPException(400, "不認得的動作（整組只能暫停或恢復；核准一律逐個目的地）")
    return {"ok": True, **overview()}
