"""It knew the owner's region and asked anyway.

Two failures in the same chain, both invisible from either end alone.

understanding._known_districts already read long-term memory — guarded by
``hasattr(user_memory, "load")``, and there was no such function, so the guard was
always False and the block never ran. A guard that tolerates a missing function
tolerates the feature being off.

And the place ladder does not read the memory table at all: capture() mirrors
home_region / work_region into the ``user_default_region`` SETTING, and that copy
is what everything downstream reads. The invented work_region=「一張」 had overwritten
it, so every location question defaulted to 「一張」 while the real 桃園市楊梅區 sat in
memory unread. Cleaning the facts and leaving the copy behind is a half-fix.
"""

from __future__ import annotations

import pytest

from app.agent import understanding, user_memory
from app.db import database


@pytest.fixture(autouse=True)
def _own_memory():
    """These assert what is remembered, so they cannot share the store.

    Passing alone and failing in the suite was exactly that: another file's
    work_region outranks home_region in the mirror, so the setting under test was
    already something else before the test began.
    """
    database.clear_user_memories()
    database.set_setting("user_default_region", None)
    yield
    database.clear_user_memories()
    database.set_setting("user_default_region", None)


def _remember(key: str, value: str, source: str = "stated") -> None:
    database.upsert_user_memory("profile", key, value, confidence=0.85, source=source)


def test_the_memory_store_has_a_read_side():
    """The caller asked for user_memory.load(); it did not exist."""
    assert hasattr(user_memory, "load")
    _remember("home_region", "桃園市楊梅區")
    assert any(f["key"] == "home_region" for f in user_memory.load())


def test_no_caller_guards_against_that_function_being_missing():
    import inspect

    src = inspect.getsource(understanding._known_districts)
    assert 'hasattr(user_memory' not in src, (
        "a guard that tolerates the function being absent hides the feature being off")


def test_a_remembered_home_region_names_a_district_with_no_other_context():
    _remember("home_region", "桃園市楊梅區")
    assert "楊梅區" in understanding._known_districts({})


def test_a_road_with_no_city_resolves_to_the_remembered_one():
    _remember("home_region", "桃園市楊梅區")
    user_memory.drop_unsupported_profile_facts()      # mirrors the setting
    context = {"user_default_region": database.get_setting("user_default_region", None)}
    result = understanding.understand("查中正路的大樓均價", context)
    entities = result.get("entities") or {}
    assert entities.get("city") == "桃園市"
    assert entities.get("district") == "楊梅區"
    assert "縣市" not in (result.get("missing_information") or []), (
        "asking which city of someone whose city is on file is what this fixes")


def test_a_poisoned_region_setting_is_repaired_from_what_is_still_remembered():
    database.set_setting("user_default_region", "一張")
    _remember("home_region", "桃園市楊梅區")
    user_memory.drop_unsupported_profile_facts()
    assert database.get_setting("user_default_region", None) == "桃園市楊梅區"


def test_the_work_area_wins_because_that_is_what_the_questions_are_about():
    _remember("home_region", "桃園市楊梅區")
    _remember("work_region", "新竹縣竹北市")
    user_memory.drop_unsupported_profile_facts()
    assert database.get_setting("user_default_region", None) == "新竹縣竹北市"


def test_a_setting_with_nothing_left_to_support_it_is_cleared():
    database.clear_user_memories()
    database.set_setting("user_default_region", "一張")
    user_memory.drop_unsupported_profile_facts()
    assert not database.get_setting("user_default_region", None)
