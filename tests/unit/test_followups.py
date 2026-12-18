"""The morning briefing follows up on half-done jobs and suggests skills, once each
(2026-10-22, GitHub item 8)."""

from __future__ import annotations

import time

import pytest

from app.agent import briefing, followups, work_notes


@pytest.fixture(autouse=True)
def _own_store(tmp_path, monkeypatch):
    monkeypatch.setattr(followups, "_path", lambda: tmp_path / "unfinished.json")
    monkeypatch.setattr(work_notes, "_path", lambda: tmp_path / "work_notes.json")


def test_a_half_done_job_is_offered_once_and_cleared_when_done():
    followups.note_unfinished("幫我設個GOOGLE表單 收集社區派對名單", where="還差備註欄")
    assert len(followups.pending()) == 1
    lines = followups.summary_lines(followups.section())
    assert any("只做到一半" in ln and "還差備註欄" in ln for ln in lines)
    followups.mark_offered(followups.pending(), [])
    assert followups.pending() == []                       # once
    followups.note_unfinished("幫我設個GOOGLE表單 收集社區派對名單")
    followups.note_finished("幫我設個GOOGLE表單 收集社區派對名單")
    assert followups.pending() == []


def test_an_old_one_is_dropped():
    followups.note_unfinished("整理桌面")
    items = followups._load()
    items[0]["at"] = time.time() - 3 * 86400
    followups._save(items)
    assert followups.pending() == []


def test_a_long_job_used_again_is_suggested_as_a_skill():
    work_notes._save([{"key": "n1", "request": "每週報表填到公司表單", "rounds": 12, "used": 1, "steps": []},
                      {"key": "n2", "request": "查天氣", "rounds": 2, "used": 3, "steps": []}])
    got = followups.skill_suggestions()
    assert [s["key"] for s in got] == ["n1"]
    followups.mark_offered([], got)
    assert followups.skill_suggestions() == []


def test_the_briefing_carries_them():
    followups.note_unfinished("把發票照片做成記帳表")
    found = briefing.gather(("followups",))
    assert found["followups"]["unfinished"]
    assert "把發票照片做成記帳表" in briefing.summary(found)
