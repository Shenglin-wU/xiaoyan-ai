"""Unfinished work keeps where it got stuck (2026-11-07, owner: 「希望小言可以自己進化」).

Only finished work was kept, so a job that stalled was met the next time with the same
moves. Now the next similar request is told where the last one got stuck; a success of
the same request replaces that note, and a setback never replaces a way that worked.
"""
from __future__ import annotations

import pytest

from app.agent import work_notes


@pytest.fixture(autouse=True)
def _no_notes_from_other_tests():
    work_notes._save([])
    yield
    work_notes._save([])


def _log_stuck():
    return [
        {"tool": "browser_navigate", "what": "開網頁 forms.google.com", "ok": True, "host": "docs.google.com"},
        {"tool": "browser_click", "what": "按「新增問題」", "ok": True},
        {"tool": "browser_select_option", "what": "選「問題類型」", "ok": False, "error": "option_not_found"},
        {"tool": "browser_snapshot", "what": "看頁面", "ok": True},
        {"tool": "browser_select_option", "what": "選「問題類型」", "ok": False, "error": "option_not_found"},
    ]


def test_an_unfinished_job_keeps_where_it_got_stuck_and_the_next_one_hears_it():
    assert work_notes.remember_setback("幫我做一個 Google 表單收集烤肉報名", _log_stuck(), rounds=12)
    hint = work_notes.hint("幫我做一個Google表單讓住戶報名中秋烤肉")
    assert "沒有做完" in hint and "選「問題類型」（option_not_found）" in hint
    assert "不要照同樣的做法重試" in hint


def test_a_failure_that_was_recovered_is_not_a_setback():
    log = [{"tool": "browser_click", "what": "按「下一步」", "ok": False, "error": "stale_element_ref"},
           {"tool": "browser_click", "what": "按「下一步」", "ok": True}]
    assert not work_notes.remember_setback("幫我在網頁上按下一步", log)


def test_success_replaces_the_setback_and_a_setback_never_replaces_success():
    request = "幫我做一個 Google 表單收集烤肉報名"
    work_notes.remember_setback(request, _log_stuck())
    done = [{"tool": "browser_navigate", "what": "開網頁 forms.google.com", "ok": True},
            {"tool": "browser_steps", "what": "一次做 [輸入「問題」]", "ok": True},
            {"tool": "browser_click", "what": "按「新增問題」", "ok": True}]
    assert work_notes.remember(request, done, rounds=9)
    assert not any(n.get("setback") for n in work_notes._load())
    assert not work_notes.remember_setback(request, _log_stuck())
    assert "做成功了" in work_notes.hint(request)


def test_setbacks_are_not_suggested_as_skills():
    from app.agent import followups

    work_notes.remember_setback("幫我把月報上傳到公司的請款系統", _log_stuck(), rounds=12)
    notes = work_notes._load()
    for n in notes:
        n["used"] = 3
    work_notes._save(notes)
    suggested = {s["request"] for s in followups.skill_suggestions(limit=50)}
    assert "幫我把月報上傳到公司的請款系統" not in suggested
