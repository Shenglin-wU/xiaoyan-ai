"""Standing-order routines API."""

from __future__ import annotations

from pydantic import BaseModel
from fastapi import APIRouter, HTTPException

from app.routines import store
from app.routines import runner

api = APIRouter(prefix="/api")


class RoutineCreateRequest(BaseModel):
    title: str = ""
    instruction: str
    time_local: str = "09:00"
    timezone: str = store.DEFAULT_TZ
    requires_confirmation: bool = False
    auto_run_allowed: bool = True


class RoutineRunDueRequest(BaseModel):
    owner_confirmed: bool = False
    limit: int = 5


@api.get("/routines")
def list_routines(include_disabled: bool = False) -> dict:
    return {"ok": True, "routines": store.list_routines(include_disabled=include_disabled)}


@api.post("/routines")
def create_routine(req: RoutineCreateRequest) -> dict:
    try:
        routine = store.create_daily(
            title=req.title,
            instruction=req.instruction,
            time_local=req.time_local,
            timezone_name=req.timezone,
            requires_confirmation=req.requires_confirmation,
            auto_run_allowed=req.auto_run_allowed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "routine": routine}


@api.get("/routines/due")
def due_routines() -> dict:
    return {"ok": True, "due": store.due_routines()}


@api.post("/routines/run-due")
def run_due_routines(req: RoutineRunDueRequest) -> dict:
    from app.agent import router

    return runner.run_due(router.handle_chat, owner_confirmed=req.owner_confirmed,
                          limit=req.limit)


_NOT_FOUND = "找不到這個例行任務，可能已經被刪除。"


@api.post("/routines/{routine_id}/complete")
def complete_routine(routine_id: int) -> dict:
    try:
        return {"ok": True, "routine": store.mark_completed(routine_id)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=_NOT_FOUND) from exc


@api.post("/routines/{routine_id}/disable")
def disable_routine(routine_id: int) -> dict:
    try:
        return {"ok": True, "routine": store.disable(routine_id)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=_NOT_FOUND) from exc


@api.delete("/routines")
def clear_routines(include_disabled: bool = True) -> dict:
    return {"ok": True, **store.clear_all(include_disabled=include_disabled)}
