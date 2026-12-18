"""Proactive notifications API — the owner's inbox for what 小言 did or proposes.

List/acknowledge/clear notifications, and trigger one proactive tick on demand
(the same cycle the background scheduler runs) so the feature is testable and the
owner can say "check now".
"""

from __future__ import annotations

from fastapi import APIRouter

from app.runtime import notifications, proactive

api = APIRouter(prefix="/api")


@api.get("/notifications")
def list_notifications(status: str = "", limit: int = 50, offer: bool = False) -> dict:
    """`offer=1`: a client fetching notices to deliver them (each handed out is counted)."""
    return {"ok": True, "unread": notifications.unread_count(),
            "notifications": notifications.list_notifications(status=status or None, limit=limit,
                                                               offer=offer)}


@api.post("/notifications/{notification_id}/ack")
def ack_notification(notification_id: int) -> dict:
    """The client received it (it is on the owner's screen)."""
    return {"ok": notifications.acknowledge(notification_id)}


@api.post("/notifications/{notification_id}/read")
def read_notification(notification_id: int) -> dict:
    """The owner opened it - sent only on an explicit event."""
    return {"ok": notifications.mark_read(notification_id)}


@api.post("/notifications/ack-all")
def ack_all() -> dict:
    return {"ok": True, "acknowledged": notifications.acknowledge_all()}


@api.delete("/notifications")
def clear_notifications() -> dict:
    return {"ok": True, "cleared": notifications.clear()}


@api.post("/runtime/tick")
def runtime_tick(limit: int = 5) -> dict:
    """Run one proactive cycle now (find due routines, auto-run or propose)."""
    return proactive.tick(limit=limit)
