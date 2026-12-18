"""Read-only team responsibility and work-order API."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.team import roles, service

api = APIRouter(prefix="/api/team")


@api.get("/roles")
def team_roles() -> dict:
    return {"ok": True, "roles": roles.list_roles()}


@api.get("/work-orders")
def work_orders(conversation_id: str = "", status: str = "", limit: int = 30) -> dict:
    return {
        "ok": True,
        "summary": service.summary(),
        "work_orders": service.list_work_orders(
            conversation_id=conversation_id,
            status=status,
            limit=limit,
        ),
    }


@api.get("/work-orders/{work_order_id}")
def work_order(work_order_id: str) -> dict:
    item = service.get_work_order(work_order_id)
    if item is None:
        raise HTTPException(status_code=404, detail="work_order_not_found")
    return {"ok": True, "work_order": item}
