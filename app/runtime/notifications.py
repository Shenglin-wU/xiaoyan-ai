"""Notification store — the channel 小言 uses to proactively reach the owner.

A notification is a passive notice (a routine fired, a background task finished,
or something needs attention). It is NOT an external side effect by itself —
surfacing a notice never publishes/sends anything. Due routines run through the
normal agent path after the owner creates the standing order; only the agent's
ordinary safety gate may stop a risky side effect for confirmation.

Self-contained DB I/O (mirrors app.routines.store) so it stays easy to test.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlmodel import select

from app.db import database

# What a notice's status means (2026-12-07): putting a notice in the store is NOT delivering it.
UNREAD = "unread"               # waiting to be delivered: no client has said it received it
ACKNOWLEDGED = "acknowledged"   # a client (the orb, the web page) received it and showed it
RECEIVED = ACKNOWLEDGED
READ = "read"                   # the owner opened it - set only by an explicit event (mark_read)

# The delivery state a caller sees (`delivery`), derived from the status and the offers:
PENDING = "pending"             # waiting, never handed to a client yet
RETRYING = "retrying"           # handed to a client that has not said it received it: offered again
DELIVERED = "received"
OPENED = "read"


def delivery_of(row) -> str:
    if row.status == READ:
        return OPENED
    if row.status == ACKNOWLEDGED:
        return DELIVERED
    return RETRYING if int(getattr(row, "delivery_attempts", 0) or 0) > 0 else PENDING


def _public(row) -> dict[str, Any]:
    return {
        "id": row.id, "kind": row.kind, "title": row.title, "body": row.body,
        "routine_id": row.routine_id, "conversation_id": row.conversation_id,
        "action": row.action, "status": row.status, "delivery": delivery_of(row),
        "key": getattr(row, "notice_key", "") or "",
        "delivery_attempts": int(getattr(row, "delivery_attempts", 0) or 0),
        "created_at": row.created_at.isoformat() if row.created_at else "",
    }


def add(kind: str, title: str, body: str = "", *, routine_id: Optional[int] = None,
        conversation_id: str = "", action: str = "", key: str = "") -> dict[str, Any]:
    """Store a notice to be delivered. With a `key`, a notice of that key already stored is
    returned instead of a second one (`existing: True`): a delivery done again after a restart
    never adds the same notice twice."""
    from app.db.models import Notification

    database.init_db()
    with database.get_session() as session:
        if key:
            found = session.exec(select(Notification).where(Notification.notice_key == key)).first()
            if found is not None:
                return {**_public(found), "existing": True}
        row = Notification(kind=kind, title=title, body=body, routine_id=routine_id,
                           conversation_id=conversation_id, action=action, status=UNREAD,
                           notice_key=key or "")
        session.add(row)
        session.commit()
        session.refresh(row)
        return _public(row)


def by_key(key: str) -> Optional[dict[str, Any]]:
    from app.db.models import Notification

    if not key:
        return None
    database.init_db()
    with database.get_session() as session:
        row = session.exec(select(Notification).where(Notification.notice_key == key)).first()
        return _public(row) if row is not None else None


def list_notifications(*, status: Optional[str] = None, limit: int = 50,
                       offer: bool = False) -> list[dict[str, Any]]:
    """`offer`: a client is fetching these to deliver them - each unread one handed out is
    counted (it stays unread until the client says it received it, and is offered again)."""
    from app.db.models import Notification

    database.init_db()
    with database.get_session() as session:
        stmt = select(Notification)
        if status:
            stmt = stmt.where(Notification.status == status)
        rows = session.exec(stmt).all()
        rows.sort(key=lambda r: r.created_at or datetime.now(timezone.utc), reverse=True)
        rows = rows[:max(1, limit)]
        if offer:
            now = datetime.now(timezone.utc)
            for r in rows:
                if r.status == UNREAD:
                    r.delivery_attempts = int(r.delivery_attempts or 0) + 1
                    r.offered_at = now
                    session.add(r)
            session.commit()
            for r in rows:
                session.refresh(r)
        return [_public(r) for r in rows]


def unread_count() -> int:
    from app.db.models import Notification

    database.init_db()
    with database.get_session() as session:
        return len(session.exec(select(Notification).where(
            Notification.status == UNREAD)).all())


def acknowledge(notification_id: int) -> bool:
    """A client received the notice (it is on the owner's screen). Never takes a notice the
    owner already opened back to merely received. Saying it twice is harmless."""
    from app.db.models import Notification

    database.init_db()
    with database.get_session() as session:
        row = session.get(Notification, notification_id)
        if row is None:
            return False
        if row.status != READ:
            row.status = ACKNOWLEDGED
        row.received_at = row.received_at or datetime.now(timezone.utc)
        session.add(row)
        session.commit()
        return True


def mark_read(notification_id: int) -> bool:
    """The owner opened it - only for an explicit event (the owner opened the panel that shows
    it, or answered in it). Reading implies it was received."""
    from app.db.models import Notification

    database.init_db()
    with database.get_session() as session:
        row = session.get(Notification, notification_id)
        if row is None:
            return False
        now = datetime.now(timezone.utc)
        row.status = READ
        row.received_at = row.received_at or now
        row.read_at = row.read_at or now
        session.add(row)
        session.commit()
        return True


def acknowledge_all() -> int:
    from app.db.models import Notification

    database.init_db()
    with database.get_session() as session:
        rows = session.exec(select(Notification).where(
            Notification.status == UNREAD)).all()
        for r in rows:
            r.status = ACKNOWLEDGED
            r.received_at = r.received_at or datetime.now(timezone.utc)
            session.add(r)
        if rows:
            session.commit()
        return len(rows)


def clear() -> int:
    from app.db.models import Notification

    database.init_db()
    with database.get_session() as session:
        rows = session.exec(select(Notification)).all()
        for r in rows:
            session.delete(r)
        if rows:
            session.commit()
        return len(rows)
