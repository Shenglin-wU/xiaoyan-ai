"""reminder_create through the real executor: the reminder is stored, then disabled."""
from __future__ import annotations

from app.agent import executor
from app.routines import store
from app.tools import manifest


def test_reminder_create_stores_a_reminder_and_records_manifest():
    r = executor.run_tool("reminder_create", {"task": "帶傘 it", "when": "明天早上七點"}, confirmed=False)
    assert r.success and r.verified, (r.error_type, r.data)
    try:
        routine = store.get_routine(r.data["routine_id"])
        assert routine and routine["instruction"] == "提醒我：帶傘 it" and routine["enabled"]
        bad = executor.run_tool("reminder_create", {"task": "帶傘", "when": "某個時候"}, confirmed=False)
        assert not bad.success
    finally:
        store.disable(r.data["routine_id"])
    manifest.record([{"tool_name": "reminder_create",
                      "test_name": "test_reminder_create_stores_a_reminder_and_records_manifest",
                      "passed": True}])
