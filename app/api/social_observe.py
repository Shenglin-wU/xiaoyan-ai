"""The read-only observation checklist (M9-C): the owner's checkpoint for observing ONE
social destination for ONE session, and the user-guided way of recognising a screenshot
the owner took. Local only (127.0.0.1). Real sites stay refused until the owner allows
real observation (XIAOYAN_REAL_OBSERVATION=1)."""

from __future__ import annotations

import threading
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app import paths
from app.social import observation, observation_plan

router = APIRouter()


class ConsentRequest(BaseModel):
    platform: str
    kind: str
    destination_name: str = ""
    url: str
    identity: str
    identity_aliases: list[str] = []
    group_name: str = ""
    minutes: int = 15
    level: str = "look"
    acknowledged: list[str] = []
    confirm: bool = False
    account_kind: str = "test"
    look_for_pages: list[str] = []
    where: str = "own_profile"
    manager_account: str = ""
    draft_text: str = ""


class StartRequest(BaseModel):
    consent_id: str


class ScreenshotRequest(BaseModel):
    path: str
    platform: Optional[str] = None
    kind: Optional[str] = None
    identity: Optional[str] = None


@router.get("/social-observe", response_class=HTMLResponse)
def page() -> str:
    return (paths.WEB_STATIC_PATH / "social_observe.html").read_text(encoding="utf-8")


@router.get("/api/social/observe/plan")
def plan() -> dict[str, Any]:
    return {**observation_plan.plan(), "sessions": observation.sessions()}


@router.post("/api/social/observe/consent")
def consent(req: ConsentRequest) -> dict[str, Any]:
    if not req.confirm:
        raise HTTPException(400, "要你按下「我同意這一次」才算數")
    try:
        c = observation.grant(platform=req.platform, kind=req.kind, destination_name=req.destination_name,
                              url=req.url, identity=req.identity, identity_aliases=req.identity_aliases,
                              group_name=req.group_name, minutes=req.minutes, level=req.level,
                              acknowledged=req.acknowledged, by="owner",
                              account_kind=req.account_kind, look_for_pages=req.look_for_pages,
                              where=req.where, manager_account=req.manager_account, draft_text=req.draft_text)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "consent": c, "can_start": observation.consent_problem(c) or "可以開始"}


@router.post("/api/social/observe/start")
def start(req: StartRequest) -> dict[str, Any]:
    try:
        s = observation.start(req.consent_id)
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    threading.Thread(target=observation.run, args=(s["id"],), name="xiaoyan-observe", daemon=True).start()
    return {"ok": True, "session": s}


class PlatformRequest(BaseModel):
    platform: str


@router.post("/api/social/observe/sign-in-window")
def sign_in_window(req: PlatformRequest) -> dict[str, Any]:
    try:
        return observation.open_for_sign_in(req.platform)
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(400, str(exc))


@router.post("/api/social/observe/forget-profile")
def forget_profile() -> dict[str, Any]:
    return observation.forget_profile()


@router.post("/api/social/observe/{session_id}/{action}")
def act(session_id: str, action: str) -> dict[str, Any]:
    if action == "stop":
        s = observation.stop(session_id)
    elif action == "resume":
        s = observation.get_session(session_id)
        if s and s["state"] == "stopped":
            why = observation.consent_problem(observation.get_consent(s["consent_id"]), session_id=session_id)
            if why:
                raise HTTPException(403, why)
            threading.Thread(target=observation.resume, args=(session_id,), daemon=True).start()
    elif action == "confirm_pages":
        # The owner looked at the account this look found and says it is theirs.
        try:
            observation.confirm_pages(session_id, account_confirmed=True, by="owner")
        except PermissionError as exc:
            raise HTTPException(403, str(exc))
        except KeyError:
            raise HTTPException(404, "沒有這次觀察")
        s = observation.get_session(session_id)
    elif action == "revoke":
        s = observation.get_session(session_id)
        if s:
            observation.revoke(s["consent_id"])
            observation.stop(session_id)
    else:
        raise HTTPException(400, "不認得的動作")
    if not s:
        raise HTTPException(404, "沒有這次觀察")
    return {"ok": True, "session": observation.get_session(session_id)}


@router.post("/api/social/observe/screenshot")
def screenshot(req: ScreenshotRequest) -> dict[str, Any]:
    expected = {k: v for k, v in {"platform": req.platform, "kind": req.kind, "identity": req.identity}.items() if v}
    try:
        return {"ok": True, "recognition": observation.recognize_screenshot(req.path, expected or None)}
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
