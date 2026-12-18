"""It asked which city, was told, and asked again in the next conversation.

「幫我查中正路的行情」 → 「你說的中正路是指哪個縣市呢？」 → 「楊梅」 → the lookup worked,
and user_default_region was still None. A new conversation asking 「行情」 asked a
房仲 whether he meant property, stock, used-car or gold. The friction repeated
forever because the answer was used once and thrown away.

The flag the clarification writes (awaiting_clarification, into context_update)
never survives the turn — the conversation state keeps three keys and that is not
one of them. So this reads the question 小言 actually asked, which is in the
history either way.

With the region known, one word works: 「行情」 returns 楊梅 figures, and 「這邊」
means the owner's own patch instead of reaching the weather tool as the location
「邊」.
"""
from __future__ import annotations

import pytest

from app.agent import entity_resolution, understanding, user_memory
from app.db import database
from app.tools import weather

ASKED = [{"role": "user", "content": "幫我查中正路的行情"},
         {"role": "assistant", "content": "你說的中正路是指哪個縣市呢？"}]


@pytest.fixture(autouse=True)
def _clean_region():
    database.set_setting("user_default_region", None)
    yield
    database.set_setting("user_default_region", None)


def test_the_answer_to_which_city_is_kept():
    assert user_memory.remember_answered_region("楊梅", ASKED) == "楊梅"
    assert database.get_setting("user_default_region", None) == "楊梅"


def test_only_when_a_place_was_being_asked_for():
    other = [{"role": "assistant", "content": "請問要哪一種格式？"}]
    assert user_memory.remember_answered_region("楊梅", other) == ""
    assert user_memory.remember_answered_region("楊梅", []) == ""


def test_it_does_not_overwrite_what_is_already_known():
    database.set_setting("user_default_region", "桃園市楊梅區")
    assert user_memory.remember_answered_region("台中", ASKED) == ""
    assert database.get_setting("user_default_region", None) == "桃園市楊梅區"


def test_here_means_the_region_it_was_told():
    context = {"user_default_region": "桃園市楊梅區"}
    for message in ("這邊天氣", "這邊最近成交怎麼樣", "附近有什麼"):
        entities = understanding.understand(message, context)["entities"]
        assert entities.get("district") == "楊梅區", message


def test_a_named_place_is_not_overridden():
    context = {"user_default_region": "桃園市楊梅區"}
    entities = understanding.understand("幫我查台北市大安區的行情", context)["entities"]
    assert entities.get("city") == "台北市"
    assert entities.get("district") == "大安區"


def test_a_fragment_is_not_a_place():
    """The model strips the pointing word and passes what is left: 「這邊天氣」 arrived
    at the weather tool as the location 「邊」, answered 「我找不到「邊」這個地點」."""
    assert weather._resolve_pointing("邊") == ""
    database.set_setting("user_default_region", "桃園市楊梅區")
    assert weather._resolve_pointing("邊") == "桃園市楊梅區"
    assert weather._resolve_pointing("這邊") == "桃園市楊梅區"
    assert weather._resolve_pointing("台北市") == "台北市"


def test_here_is_recognised_in_one_place():
    assert entity_resolution.means_here("這邊天氣") is True
    assert entity_resolution.means_here("附近有什麼") is True
    assert entity_resolution.means_here("台北天氣") is False
