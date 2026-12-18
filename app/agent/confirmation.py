"""Pending-confirmation store, persisted to the DB so a paused task survives a
restart and can resume on a later request.

Rules: the token is single-use; entries expire; resume runs the ORIGINAL tool
calls; cancel marks the entry cancelled. API keys are never stored (the provider
is rebuilt from the keystore at resume time).
"""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

from app.db import database

TTL_MINUTES = 30


@dataclass
class Pending:
    token_hash: str
    conversation_id: str
    provider_name: str
    model: str
    messages: list[dict]
    pending_calls: list[dict]
    completed_steps: list[dict] = field(default_factory=list)
    summary: str = ""
    risk: str = "medium"
    task: dict = field(default_factory=dict)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _signature(pending_calls: list[dict]) -> str:
    try:
        return json.dumps([[c.get("name"), c.get("arguments")] for c in pending_calls],
                          sort_keys=True, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        return ""


def save(conversation_id: str, provider_name: str, model: str, messages: list[dict],
         pending_calls: list[dict], completed_steps: list[dict], summary: str, risk: str,
         task: dict | None = None) -> str:
    """Persist a pending confirmation; return the single-use raw token."""
    from app.db.models import PendingConfirmation

    token = secrets.token_urlsafe(24)
    row = PendingConfirmation(
        token_hash=_hash(token),
        conversation_id=conversation_id,
        provider=provider_name,
        model=model,
        provider_messages_json=json.dumps(messages, ensure_ascii=False),
        pending_calls_json=json.dumps(pending_calls, ensure_ascii=False),
        signature=_signature(pending_calls),
        completed_steps_json=json.dumps(completed_steps, ensure_ascii=False),
        summary=summary,
        risk=risk,
        task_json=json.dumps(task or {}, ensure_ascii=False, default=str),
        status="pending",
        created_at=_now(),
        expires_at=_now() + timedelta(minutes=TTL_MINUTES),
    )
    with database.get_session() as s:
        s.add(row)
        s.commit()
    return token


def _to_pending(row) -> Pending:
    return Pending(
        token_hash=row.token_hash,
        conversation_id=row.conversation_id,
        provider_name=row.provider,
        model=row.model,
        messages=json.loads(row.provider_messages_json or "[]"),
        pending_calls=json.loads(row.pending_calls_json or "[]"),
        completed_steps=json.loads(row.completed_steps_json or "[]"),
        summary=row.summary,
        risk=row.risk,
        task=_task_of(row),
    )


def _task_of(row) -> dict:
    try:
        task = json.loads(getattr(row, "task_json", "") or "{}")
    except ValueError:
        return {}
    return task if isinstance(task, dict) else {}


def by_conversation(conversation_id: str) -> Optional[Pending]:
    """Return the active (pending, unexpired) confirmation for a conversation."""
    from sqlmodel import select

    from app.db.models import PendingConfirmation

    with database.get_session() as s:
        rows = s.exec(
            select(PendingConfirmation)
            .where(PendingConfirmation.conversation_id == conversation_id)
            .where(PendingConfirmation.status == "pending")
        ).all()
        for row in rows:
            exp = row.expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp < _now():
                row.status = "expired"
                s.add(row)
                s.commit()
                continue
            return _to_pending(row)
    return None


def _set_status(token_hash: str, status: str) -> None:
    from app.db.models import PendingConfirmation

    with database.get_session() as s:
        row = s.get(PendingConfirmation, token_hash)
        if row is not None and row.status == "pending":
            row.status = status
            row.used_at = _now()
            s.add(row)
            s.commit()


def claim(token_hash: str) -> bool:
    """Atomically claim a pending confirmation for execution.

    Flips status pending→used in a SINGLE conditional UPDATE, so when two duplicate
    「OK」 arrive concurrently only ONE wins (the DB serialises the write) and the same
    side effects can never run twice (§4 race). Returns True for the winner; False if the
    entry was already used/cancelled/expired or claimed by the other request — the caller
    must then NOT execute, and reply that it was already handled."""
    from sqlalchemy import update

    from app.db.models import PendingConfirmation

    with database.get_session() as s:
        res = s.execute(
            update(PendingConfirmation)
            .where(PendingConfirmation.token_hash == token_hash)
            .where(PendingConfirmation.status == "pending")
            .values(status="used", used_at=_now())
        )
        s.commit()
        return (res.rowcount or 0) == 1


def cancel(token_hash: str) -> None:
    _set_status(token_hash, "cancelled")
