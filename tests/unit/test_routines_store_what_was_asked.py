"""Two different routines are two routines, and the API says what the scheduler does.

De-duplication matched on the same slot AND the same TITLE — and the default title
is the first 40 characters of the instruction — so a second routine whose
instruction differed only after 40 characters, or two different instructions both
titled 「晨報」, were silently dropped as 「already exists」.

Creating a routine IS the owner's authorization and the scheduler never asks, but
the API accepted and echoed requires_confirmation=True.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.routines import store


@pytest.fixture(autouse=True)
def _clean():
    store.clear_all()
    yield
    store.clear_all()


def test_instructions_that_differ_after_40_characters_are_two_routines():
    head = "每天早上幫我整理一份報告" * 4                      # > 40 characters
    a = store.create_daily(title="", instruction=head + "，內容是台北天氣", time_local="08:00")
    b = store.create_daily(title="", instruction=head + "，內容是股市行情", time_local="08:00")
    assert a["already_exists"] is False and b["already_exists"] is False
    assert len(store.list_routines()) == 2


def test_two_instructions_with_the_same_title_are_two_routines():
    store.create_daily(title="晨報", instruction="唸今天的天氣", time_local="07:30")
    second = store.create_daily(title="晨報", instruction="唸今天的新聞頭條", time_local="07:30")
    assert second["already_exists"] is False
    assert len(store.list_routines()) == 2


def test_the_same_instruction_is_still_deduplicated():
    store.create_daily(title="喝水", instruction="提醒我 喝水", time_local="10:00")
    again = store.create_daily(title="別的標題", instruction="  提醒我   喝水 ",
                               time_local="10:00")
    assert again["already_exists"] is True


def test_the_api_reports_the_effective_confirmation_setting():
    from app.main import app

    c = TestClient(app)
    created = c.post("/api/routines", json={"instruction": "每天提醒我伸展",
                                            "time_local": "15:00",
                                            "requires_confirmation": True,
                                            "auto_run_allowed": False}).json()["routine"]
    assert created["requires_confirmation"] is False, "the scheduler never asks"
    assert created["auto_run_allowed"] is True, "and always runs it"
    listed = c.get("/api/routines").json()["routines"]
    assert all(r["requires_confirmation"] is False for r in listed)
