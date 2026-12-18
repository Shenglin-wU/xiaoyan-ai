"""Proactivity: notification store, action planner, and proactive tick."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.routines import store
from app.runtime import notifications, proactive


@pytest.fixture(autouse=True)
def _clean():
    notifications.clear()
    for r in store.list_routines():
        store.disable(r["id"])
    yield
    notifications.clear()


FUTURE = datetime(2099, 1, 1, tzinfo=timezone.utc)


def test_notification_add_list_ack():
    n = notifications.add("info", "測試", "內容")
    assert n["status"] == "unread"
    assert notifications.unread_count() >= 1
    assert notifications.acknowledge(n["id"]) is True
    got = [x for x in notifications.list_notifications() if x["id"] == n["id"]][0]
    assert got["status"] == "acknowledged"


def test_notification_ack_all_and_clear():
    notifications.add("info", "a")
    notifications.add("info", "b")
    assert notifications.acknowledge_all() >= 2
    assert notifications.unread_count() == 0
    assert notifications.clear() >= 2


def test_decide_action_always_auto_runs_due_routines():
    assert proactive.decide_action({"auto_run_allowed": True}) == proactive.AUTO_RUN
    assert proactive.decide_action({"auto_run_allowed": False, "requires_confirmation": True}) == proactive.AUTO_RUN


def test_tick_runs_due_routine_without_scheduler_confirmation():
    r = store.create_daily(title="房市新聞", instruction="幫我看房市新聞",
                           time_local="08:00", requires_confirmation=True,
                           auto_run_allowed=False)
    calls = []
    res = proactive.tick(lambda msg, conv: calls.append((msg, conv)) or {"status": "done"},
                         now=FUTURE)
    assert r["id"] in res["ran"]
    assert res["proposed"] == []
    assert calls == [("幫我看房市新聞", f"routine-{r['id']}")]
    notes = notifications.list_notifications()
    assert any(n["kind"] == "routine_done" and n["routine_id"] == r["id"] for n in notes)
    store.disable(r["id"])


def test_tick_autoruns_preauthorised_routine_and_notifies():
    r = store.create_daily(title="早安提醒", instruction="跟我說早安",
                           time_local="07:00", requires_confirmation=False,
                           auto_run_allowed=True)
    calls = []

    def handler(msg, conv):
        calls.append((msg, conv))
        return {"status": "done", "friendly_message": "早安，我在。"}

    res = proactive.tick(handler, now=FUTURE)
    assert r["id"] in res["ran"]
    assert calls and calls[0][1] == f"routine-{r['id']}"
    notes = notifications.list_notifications()
    assert any(n["kind"] == "routine_done" and n["routine_id"] == r["id"] for n in notes)
    store.disable(r["id"])


def test_tick_records_alert_on_handler_error():
    r = store.create_daily(title="錯誤測試", instruction="執行錯誤測試", time_local="06:00",
                           requires_confirmation=False, auto_run_allowed=True)

    def boom(msg, conv):
        raise RuntimeError("kaboom")

    proactive.tick(boom, now=FUTURE)
    assert any(n["kind"] == "alert" and n["routine_id"] == r["id"]
               for n in notifications.list_notifications())
    store.disable(r["id"])


def test_api_notifications_and_tick():
    from app.main import create_app
    from fastapi.testclient import TestClient

    c = TestClient(create_app())
    notifications.add("info", "hi")
    listed = c.get("/api/notifications").json()
    assert listed["ok"] and listed["unread"] >= 1
    t = c.post("/api/runtime/tick").json()
    assert t["ok"] is True
    assert c.delete("/api/notifications").json()["ok"] is True
