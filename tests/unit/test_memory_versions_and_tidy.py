"""Memory is tidied and versioned (owner, 2026-11-12: 「記憶整理加上版本還原」).

The integration test drives the tool; these are the rules a tidy and a version must
keep whoever calls them.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from app.agent import memory_tidy, memory_versions, user_memory
from app.db import database


@pytest.fixture(autouse=True)
def clean_memory():
    database.init_db()
    with memory_versions.bulk():
        database.clear_user_memories()
    for path in memory_versions._files():
        path.unlink()
    database.set_setting(memory_tidy.LAST_RUN_KEY, "")       # another test's weekly pass is not this one's
    yield
    with memory_versions.bulk():
        database.clear_user_memories()
    for path in memory_versions._files():
        path.unlink()


def _keep(key, value, source="stated", kind=user_memory.FACT):
    return database.upsert_user_memory(kind, key, value, confidence=0.8, source=source)


def _values():
    return sorted(m["value"] for m in database.list_user_memories())


# -- versions ------------------------------------------------------------------------
def test_the_present_is_kept_before_each_change_and_once_per_state():
    _keep("a", "我住楊梅")                         # nothing before it: an empty version
    _keep("a", "我住楊梅")                         # said again, nothing changed: no new version
    _keep("b", "我老婆喜歡芒果")
    found = memory_versions.versions()
    assert [v["count"] for v in found] == [1, 0]
    assert all(v["reason"] == "改動前" for v in found)


def test_a_mistaken_forget_is_taken_back_and_so_is_the_taking_back():
    _keep("a", "我住楊梅")
    _keep("b", "我老婆喜歡芒果")
    database.delete_user_memory(next(m["id"] for m in database.list_user_memories() if "芒果" in m["value"]))
    assert _values() == ["我住楊梅"]

    target = memory_versions.pick()
    done = memory_versions.restore(target["id"])

    assert done["ok"] and done["back"] == ["我老婆喜歡芒果"] and _values() == ["我住楊梅", "我老婆喜歡芒果"]
    again = memory_versions.restore(done["undo"]["id"])
    assert again["ok"] and _values() == ["我住楊梅"]


def test_a_restore_puts_back_who_said_it_and_when():
    row = _keep("a", "我住楊梅", source="inferred")
    version = memory_versions.snapshot("manual")
    database.upsert_user_memory(user_memory.FACT, "a", "我住台北", confidence=0.9, source="stated")

    memory_versions.restore(version["id"])

    back = database.list_user_memories()[0]
    assert (back["value"], back["source"], back["created_at"][:19]) == ("我住楊梅", "inferred", row["created_at"][:19])


def test_changes_made_together_make_one_version():
    _keep("a", "一")
    before = len(memory_versions.versions())
    memory_versions.snapshot("before_tidy")
    with memory_versions.bulk():
        _keep("b", "二")
        _keep("c", "三")
        database.delete_user_memories_where(value_contains="一")
    assert len(memory_versions.versions()) == before + 1


def test_old_versions_thin_out_to_one_a_day(monkeypatch):
    monkeypatch.setattr(memory_versions, "KEEP_RECENT", 3)
    monkeypatch.setattr(memory_versions, "KEEP_DAYS", 2)
    start = datetime(2026, 11, 1, 9, 0, tzinfo=memory_versions._TAIPEI)
    moments = [start + timedelta(days=d, hours=h) for d in range(4) for h in (0, 1, 2)]
    for n, at in enumerate(moments):
        monkeypatch.setattr(memory_versions, "_now", lambda at=at: at)
        with memory_versions.bulk():
            _keep(f"k{n}", f"第 {n} 件事")
        memory_versions.snapshot("manual")

    kept = [p.stem for p in memory_versions._files()]

    assert kept[:3] == ["20261104-110000", "20261104-100000", "20261104-090000"]      # the newest, all of them
    assert kept[3:] == ["20261103-090000", "20261102-090000"]                         # then the day's first, two days


def test_yesterday_is_the_first_version_of_today(monkeypatch):
    now = datetime(2026, 11, 12, 15, 0, tzinfo=memory_versions._TAIPEI)

    def at(moment, value):
        """As the store does it: the present is kept, THEN the change is made."""
        monkeypatch.setattr(memory_versions, "_now", lambda: moment)
        memory_versions.snapshot("before_change")
        with memory_versions.bulk():
            _keep(value, value)

    at(now - timedelta(days=2), "前天記的")
    at(now.replace(hour=3), "今天凌晨記的")                # today's first version: how yesterday ended
    at(now.replace(hour=10), "今天上午記的")
    monkeypatch.setattr(memory_versions, "_now", lambda: now)

    assert [r["value"] for r in memory_versions.pick(days_ago=1)["rows"]] == ["前天記的"]
    # No version yesterday: nothing changed that day, so the next one after it holds it -
    # never an EARLIER one, which is older than what was asked for (review before 0.1.92:
    # it undid the change made two days ago).
    assert [r["value"] for r in memory_versions.pick(days_ago=2)["rows"]] == ["前天記的"]
    assert memory_versions.pick(days_ago=3)["rows"] == []           # before anything was kept


def test_a_day_with_nothing_changed_since_is_the_present(monkeypatch):
    now = datetime(2026, 11, 12, 15, 0, tzinfo=memory_versions._TAIPEI)
    monkeypatch.setattr(memory_versions, "_now", lambda: now - timedelta(days=5))
    memory_versions.snapshot("before_change")
    with memory_versions.bulk():
        _keep("a", "五天前記的")
    monkeypatch.setattr(memory_versions, "_now", lambda: now)

    then = memory_versions.pick(days_ago=1)

    assert [r["value"] for r in then["rows"]] == ["五天前記的"]       # as it is now
    assert memory_versions.restore(then["id"]).get("unchanged") is True
    assert _values() == ["五天前記的"]


def test_a_version_that_cannot_be_kept_stops_the_restore(monkeypatch):
    _keep("a", "我住楊梅")
    version = memory_versions.snapshot("manual")
    _keep("a", "我住台北")
    real = memory_versions.snapshot
    monkeypatch.setattr(memory_versions, "snapshot", lambda reason="manual": None if reason == "before_restore" else real(reason))

    done = memory_versions.restore(version["id"])

    assert not done["ok"] and done["reason"] == "could_not_keep_the_present" and _values() == ["我住台北"]


# -- a tidy ------------------------------------------------------------------------
def _answer(**found):
    return lambda prompt: json.dumps({"same": [], "outdated": [], "not_a_fact": [], **found}, ensure_ascii=False)


def _number(prompt: str, value: str) -> int:
    import re

    return int(re.search(r"^\[(\d+)\] [^\n]*" + re.escape(value) + "$", prompt, re.M).group(1))


def test_what_the_owner_said_is_never_removed_by_a_tidy():
    _keep("a", "我的信用卡帳單每月15號繳", source="explicit")
    _keep("b", "看範例社區2", source="stated")

    def ask(prompt):
        return json.dumps({"same": [], "outdated": [{"n": _number(prompt, "我的信用卡帳單每月15號繳"), "why": "過期"}],
                           "not_a_fact": [{"n": _number(prompt, "看範例社區2"), "why": "碎片"}]}, ensure_ascii=False)

    result = memory_tidy.tidy(ask=ask)

    assert _values() == ["我的信用卡帳單每月15號繳", "看範例社區2"]
    assert result["removed"] == [] and result["version"] is None
    assert [d["value"] for d in result["doubts"]] == ["我的信用卡帳單每月15號繳", "看範例社區2"]


def test_a_guess_never_replaces_what_the_owner_said_whichever_the_model_keeps():
    _keep("a", "主人住在楊梅", source="inferred")
    _keep("b", "我住桃園楊梅", source="stated")

    def ask(prompt):
        return json.dumps({"same": [{"keep": _number(prompt, "主人住在楊梅"), "drop": [_number(prompt, "我住桃園楊梅")]}],
                           "outdated": [], "not_a_fact": []}, ensure_ascii=False)

    result = memory_tidy.tidy(ask=ask)

    assert _values() == ["我住桃園楊梅"]
    assert result["merged"] == [{"kept": "我住桃園楊梅", "dropped": "主人住在楊梅"}]


def test_two_different_things_the_owner_said_are_not_merged_on_the_models_word():
    _keep("a", "我老婆喜歡吃芒果", source="explicit")
    _keep("b", "我女兒今年讀國一", source="explicit")

    def ask(prompt):
        return json.dumps({"same": [{"keep": _number(prompt, "我老婆喜歡吃芒果"), "drop": [_number(prompt, "我女兒今年讀國一")]}],
                           "outdated": [], "not_a_fact": []}, ensure_ascii=False)

    result = memory_tidy.tidy(ask=ask)

    assert len(_values()) == 2 and result["merged"] == []
    assert result["doubts"][0]["value"] == "我女兒今年讀國一"


def test_rules_and_the_reply_style_are_not_shown_to_the_model():
    _keep("rule:excel", "以後 Excel 的檔名都加上日期", kind="preference")
    _keep("reply_style", "用英文回答", kind="preference")
    _keep("a", "我住楊梅")
    _keep("b", "我老婆喜歡芒果")
    seen = []

    memory_tidy.tidy(ask=lambda prompt: seen.append(prompt) or _answer()(prompt))

    assert "Excel" not in seen[0] and "用英文回答" not in seen[0] and "我住楊梅" in seen[0]


def test_an_answer_that_is_not_the_form_asked_for_changes_nothing():
    _keep("a", "主人住在楊梅", source="inferred")
    _keep("b", "主人喜歡芒果", source="inferred")

    for bad in ("好的，我整理好了", "[1, 2]", ""):
        result = memory_tidy.tidy(ask=lambda prompt, bad=bad: bad)
        assert result["asked"] is False and len(_values()) == 2

    out_of_range = memory_tidy.tidy(ask=_answer(outdated=[{"n": 99, "why": "?"}], same=[{"keep": 1, "drop": [1, "x"]}]))
    assert out_of_range["asked"] is True and len(_values()) == 2


def test_no_version_means_no_tidy(monkeypatch):
    _keep("a", "主人住在楊梅", source="inferred")
    _keep("b", "主人住在楊梅。", source="inferred")
    monkeypatch.setattr(memory_versions, "snapshot", lambda reason="manual": None)

    result = memory_tidy.tidy(ask=_answer())

    assert result["reason"] == "could_not_keep_a_version" and len(_values()) == 2


def test_the_weekly_pass_runs_once_a_week_and_tries_again_when_the_model_was_away(monkeypatch):
    for n in range(7):
        _keep(f"k{n}", f"主人的第 {n} 件事", source="inferred")
    told = []
    monkeypatch.setattr(memory_tidy, "_LAST_TRY", {"at": 0.0})
    now = datetime(2026, 11, 12, 3, 5, tzinfo=memory_tidy._TAIPEI)

    assert memory_tidy.run(now, ask=lambda prompt: None, tell=told.append) is None      # could not be asked
    assert memory_tidy.due(now)                                                          # so it is still due
    monkeypatch.setattr(memory_tidy, "_LAST_TRY", {"at": 0.0})

    def ask(prompt):
        return json.dumps({"same": [], "not_a_fact": [], "outdated": [{"n": 1, "why": "過期"}]}, ensure_ascii=False)

    done = memory_tidy.run(now, ask=ask, tell=told.append)
    assert done["removed"] and len(told) == 1 and "還原記憶" in memory_tidy.describe(told[0])
    assert not memory_tidy.due(now + timedelta(days=6)) and memory_tidy.due(now + timedelta(days=7))


def test_a_small_memory_is_left_alone(monkeypatch):
    _keep("a", "我住楊梅")
    monkeypatch.setattr(memory_tidy, "_LAST_TRY", {"at": 0.0})
    asked = []

    assert memory_tidy.run(ask=lambda prompt: asked.append(1) or "{}") is None
    assert asked == []
