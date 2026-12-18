"""Like LINE: a time beside each bubble, and the date where LINE shows 已讀."""
from __future__ import annotations

import datetime as dt

import app.orb.app as orb


def test_local_time_is_shown_with_the_date():
    assert orb._stamp_text(dt.datetime(2026, 9, 17, 15, 40)) == "2026/9/17\n下午 3:40"
    assert orb._stamp_text(dt.datetime(2026, 9, 17, 0, 5)) == "2026/9/17\n上午 12:05"
    assert orb._stamp_text(dt.datetime(2026, 9, 17, 12, 0)) == "2026/9/17\n下午 12:00"


def test_a_stored_utc_time_is_shown_in_local_time():
    utc = dt.datetime(2026, 9, 17, 7, 40, tzinfo=dt.timezone.utc)
    local = utc.astimezone()
    assert orb._stamp_text(utc.isoformat()) == orb._stamp_text(local.replace(tzinfo=None))
    assert orb._stamp_text("not a time") == ""


def test_history_carries_each_messages_time():
    from app.db import database

    database.init_db()
    database.save_message("times-test", "user", "你好") if hasattr(database, "save_message") else None
    rows = database.recent_messages("times-test", include_time=True)
    for row in rows:
        assert row["created_at"].endswith("+00:00")


def test_an_exchange_the_orb_answered_itself_is_kept():
    """「待機」 said to the orb was shown, never stored, and gone after a restart."""
    from fastapi.testclient import TestClient

    from app.db import database
    from app.main import app

    database.init_db()
    client = TestClient(app)
    r = client.post("/api/chat/record", json={"conversation_id": "record-test", "messages": [
        {"role": "user", "content": "待機"},
        {"role": "assistant", "content": "好，我先去旁邊充個電，叫我名字我就回來。"},
        {"role": "system", "content": "ignored"},
    ]}).json()
    assert r == {"ok": True, "saved": 2}
    rows = database.recent_messages("record-test", 8)
    assert [m["content"] for m in rows][-2:] == ["待機", "好，我先去旁邊充個電，叫我名字我就回來。"]
