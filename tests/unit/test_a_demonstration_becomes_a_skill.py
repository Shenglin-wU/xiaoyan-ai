"""「我操作一次給他看，以後他就會做」 — the watching has to reach the skill store.

A recorder that only describes what it saw is a nicer log. The steps go through
the same path a spoken lesson takes: a draft, a name, permissions read from what
was actually done, and the owner's confirmation before anything is saved. A second
learning system would be a second place to get consent wrong.
"""

from __future__ import annotations

import pytest

from app.desktop import demonstration


def _remove(kept: dict) -> None:
    """Take the installed skill back out; a test must not leave one behind."""
    import shutil

    from app import paths

    shutil.rmtree(kept.get("candidate_dir", ""), ignore_errors=True)
    skill_id = (kept.get("skill") or {}).get("id") or ""
    if skill_id:
        shutil.rmtree(paths.SKILLS_PATH / skill_id, ignore_errors=True)


STEPS = [
    {"app": "chrome.exe", "title": "實價登錄 - Google Chrome", "seconds": 12.0},
    {"app": "EXCEL.EXE", "title": "成交比較.xlsx - Excel", "seconds": 12.0},
]


@pytest.fixture(autouse=True)
def _clean():
    demonstration._PENDING_SKILL.clear()
    yield
    demonstration._PENDING_SKILL.clear()


def test_the_steps_read_as_instructions_a_person_would_give():
    written = demonstration.as_instruction(STEPS)
    assert "1. 打開 Chrome，實價登錄" in written
    assert "2. 打開 Excel，成交比較.xlsx" in written
    assert "EXCEL.EXE" not in written, "an executable name is not an instruction"


def test_nothing_is_kept_until_it_is_named():
    demonstration.offer_to_keep("c1", STEPS)
    assert demonstration.has_pending("c1") is True
    assert demonstration.awaiting_name("c1") is False

    demonstration.ask_for_name("c1")
    assert demonstration.awaiting_name("c1") is True


def test_the_name_becomes_the_trigger_and_the_skill_is_actually_installed():
    """The reply says 「以後你說這個名字，我就照這個順序做」, so it has to be true.

    The first version wrote a draft and stopped. A draft is not in
    store.list_skills(), so it is never selected for a later turn — the sentence
    would have been false, which is the one thing this codebase is built not to do.
    """
    demonstration.offer_to_keep("c2", STEPS)
    demonstration.ask_for_name("c2")

    kept = demonstration.keep_as_skill("c2", "實價比對")
    try:
        assert kept["ok"] is True and kept["installed"] is True
        assert kept["skill"]["triggers"] == ["實價比對"]

        from app.skills import runtime as skill_runtime

        chosen = [s for s in skill_runtime.select_for_task("實價比對") if s.get("installed")]
        assert any(s.get("name") == "實價比對" for s in chosen), "saying the name must find it"
    finally:
        _remove(kept)


def test_permissions_come_from_what_was_actually_done():
    demonstration.offer_to_keep("c3", STEPS)
    demonstration.ask_for_name("c3")
    kept = demonstration.keep_as_skill("c3", "實價比對權限")
    try:
        permissions = set(kept["skill"]["permissions"])
        assert "desktop" in permissions, "the demonstration opened applications"
        assert "external_publish" not in permissions, "opening two apps is not publishing"
    finally:
        _remove(kept)


def test_declining_keeps_nothing():
    demonstration.offer_to_keep("c4", STEPS)
    demonstration.drop("c4")
    assert demonstration.has_pending("c4") is False
    assert demonstration.keep_as_skill("c4", "任何名字")["reason"] == "nothing_watched"


def test_a_nameless_answer_saves_nothing():
    demonstration.offer_to_keep("c5", STEPS)
    demonstration.ask_for_name("c5")
    assert demonstration.keep_as_skill("c5", "   ")["reason"] == "no_name"
