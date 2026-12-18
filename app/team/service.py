"""Durable work orders layered over Xiaoyan's single execution path."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlmodel import select

from app.agent import progress
from app.db import database
from app.team import dispatcher, roles

ACTIVE = {"queued", "running", "waiting_confirmation"}
TERMINAL = {"completed", "partial", "failed", "cancelled"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _decode_roles(raw: str) -> list[str]:
    try:
        value = json.loads(raw or "[]")
        return [str(item) for item in value] if isinstance(value, list) else []
    except (TypeError, ValueError, json.JSONDecodeError):
        return []


def _public(row, *, include_instruction: bool = True) -> dict[str, Any]:
    primary = roles.get(row.primary_role)
    supporting_ids = _decode_roles(row.supporting_roles_json)
    out = {
        "id": row.id,
        "conversation_id": row.conversation_id,
        "request_id": row.request_id,
        "task_id": row.task_id,
        "source": row.source,
        "title": row.title,
        "task_type": row.task_type,
        "primary_role": primary.public_dict(),
        "supporting_roles": [roles.get(role_id).public_dict() for role_id in supporting_ids],
        "status": row.status,
        "approval_state": row.approval_state,
        "result_summary": row.result_summary,
        "result_reason": row.result_reason,
        "created_at": row.created_at.isoformat() if row.created_at else "",
        "updated_at": row.updated_at.isoformat() if row.updated_at else "",
        "completed_at": row.completed_at.isoformat() if row.completed_at else "",
    }
    if include_instruction:
        out["instruction"] = row.instruction
    return out


def _event(session, work_order_id: str, event_type: str, role_id: str, detail: str = "") -> None:
    from app.db.models import TeamWorkOrderEvent

    session.add(TeamWorkOrderEvent(
        work_order_id=work_order_id,
        event_type=event_type,
        role_id=role_id,
        detail=(detail or "")[:500],
    ))


def start(message: str, conversation_id: str, *, source: str = "local",
          request_id: str = "", understanding: dict | None = None) -> dict | None:
    """Create one responsibility record, or reuse the request-id match."""
    if not dispatcher.should_track(message):
        return None
    from app.db.models import TeamWorkOrder

    database.init_db()
    plan = dispatcher.assign(message, understanding)
    with database.get_session() as session:
        if request_id:
            existing = session.exec(
                select(TeamWorkOrder)
                .where(TeamWorkOrder.request_id == request_id)
                .where(TeamWorkOrder.conversation_id == conversation_id)
            ).first()
            if existing is not None:
                out = _public(existing)
                out["_request_reused"] = True
                # An instruction blanked because it was never 小言's (said to someone
                # else) is not 「another instruction」: a replay gets its quiet result.
                out["_request_conflict"] = bool((existing.instruction or "").strip()) and (
                    " ".join((existing.instruction or "").split())
                    != " ".join((message or "").split())
                )
                return out
        row = TeamWorkOrder(
            id=uuid.uuid4().hex,
            conversation_id=conversation_id,
            request_id=request_id,
            source=source or "local",
            instruction=(message or "").strip(),
            title=_title(message),
            task_type=str((understanding or {}).get("intent") or "general"),
            primary_role=plan["primary_role"],
            supporting_roles_json=json.dumps(plan["supporting_roles"], ensure_ascii=False),
            status="running",
            approval_state="required" if plan["requires_approval"] else "not_required",
        )
        session.add(row)
        _event(session, row.id, "assigned", row.primary_role)
        _event(session, row.id, "started", row.primary_role)
        session.commit()
        session.refresh(row)
        out = _public(row)
        out["_request_reused"] = False
        out["_request_conflict"] = False
        return out


def finish(work_order_id: str, result: dict) -> dict | None:
    from app.db.models import TeamWorkOrder

    if not work_order_id:
        return None
    database.init_db()
    with database.get_session() as session:
        row = session.get(TeamWorkOrder, work_order_id)
        if row is None:
            return None
        status = _result_status(result)
        row.status = status
        row.result_summary = _summary(result)
        row.result_reason = str((result.get("meta") or {}).get("reason") or "")[:160]
        if (result.get("meta") or {}).get("not_for_me"):
            # The sentence was said to someone else in the room (a phone call): it was
            # written here before anyone could know that, and it is not kept.
            row.instruction = ""
            row.title = "（不是對小言說的話，未保存）"
        row.updated_at = _now()
        if status in TERMINAL:
            row.completed_at = row.updated_at
        if status == "waiting_confirmation":
            row.approval_state = "required"
        _event(session, row.id, status, row.primary_role, row.result_reason)
        session.add(row)
        session.commit()
        session.refresh(row)
        return _public(row)


def get_work_order(work_order_id: str) -> dict | None:
    from app.db.models import TeamWorkOrder, TeamWorkOrderEvent

    database.init_db()
    with database.get_session() as session:
        row = session.get(TeamWorkOrder, work_order_id)
        if row is None:
            return None
        events = session.exec(
            select(TeamWorkOrderEvent)
            .where(TeamWorkOrderEvent.work_order_id == work_order_id)
            .order_by(TeamWorkOrderEvent.id)
        ).all()
        out = _public(row)
        out["events"] = [
            {
                "event_type": event.event_type,
                "role_id": event.role_id,
                "detail": event.detail,
                "created_at": event.created_at.isoformat() if event.created_at else "",
            }
            for event in events
        ]
        return out


def list_work_orders(*, conversation_id: str = "", status: str = "",
                     limit: int = 30) -> list[dict]:
    from app.db.models import TeamWorkOrder

    database.init_db()
    with database.get_session() as session:
        stmt = select(TeamWorkOrder)
        if conversation_id:
            stmt = stmt.where(TeamWorkOrder.conversation_id == conversation_id)
        if status:
            stmt = stmt.where(TeamWorkOrder.status == status)
        rows = session.exec(stmt).all()
        rows.sort(key=lambda row: row.updated_at or row.created_at, reverse=True)
        return [_public(row, include_instruction=False) for row in rows[:max(1, min(limit, 100))]]


def summary() -> dict:
    orders = list_work_orders(limit=100)
    counts: dict[str, int] = {}
    for order in orders:
        counts[order["status"]] = counts.get(order["status"], 0) + 1
    return {
        "active": sum(counts.get(status, 0) for status in ACTIVE),
        "total": len(orders),
        "by_status": counts,
    }


def _title(message: str) -> str:
    compact = " ".join((message or "").split())
    return compact if len(compact) <= 42 else compact[:39] + "..."


def _summary(result: dict) -> str:
    text = str(result.get("friendly_message") or result.get("display_text") or "")
    compact = " ".join(text.split())
    return compact[:500]


def _result_status(result: dict) -> str:
    status = result.get("status")
    meta = result.get("meta") or {}
    if status == progress.WAITING_CONFIRMATION or meta.get("confirmation_required"):
        return "waiting_confirmation"
    if status == progress.DONE:
        return "completed"
    if status == progress.PARTIAL:
        return "partial"
    if status == progress.CANCELLED:
        return "cancelled"
    return "failed"
