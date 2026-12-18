"""「幫我查楊梅民生街的成交行情」 was asked which city it meant.

The district pattern needs a 區/鄉/鎮 suffix, so 楊梅 written bare is not seen as
a district and the road pattern swallows it whole: road=楊梅民生街, no district,
and the gate asks for a city — of someone who had just named their own district.

Splitting on length would be worse: 中山北路 would become 中山 + 北路, which is not
a street. So a road is only split against a district already known from context,
and only when what remains still looks like a road name.
"""

from __future__ import annotations

import pytest

from app.agent import understanding
from app.agent.understanding import district_of_region, extract_address


def test_a_known_district_is_split_off_the_road():
    parsed = extract_address("幫我查楊梅民生街的成交行情", ("楊梅區",))
    assert parsed["district"] == "楊梅區"
    assert parsed["road"] == "民生街"


def test_a_split_that_would_leave_a_fragment_is_refused():
    """中山北路 is one street. 中山 + 北路 is not."""
    parsed = extract_address("台北市中山北路", ("中山區",))
    assert parsed["road"] == "中山北路"
    assert parsed.get("district") in (None, "")


def test_nothing_is_split_without_context():
    parsed = extract_address("幫我查楊梅民生街的成交行情")
    assert parsed["road"] == "楊梅民生街", "guessing a district is not allowed"


@pytest.mark.parametrize("region,district", [
    ("桃園市楊梅區", "楊梅區"),
    ("新竹縣竹北市", "竹北市"),      # a county's city IS a district
    ("宜蘭縣礁溪鄉", "礁溪鄉"),
    ("台北市", ""),
])
def test_the_district_inside_a_whole_region(region, district):
    """extract_address cannot read this: its pattern refuses a match at end of
    text. Matching directly is not enough either — it took four characters before
    區 and swallowed the city, giving 桃園市園市楊梅區."""
    assert district_of_region(region) == district


def test_the_address_becomes_one_you_could_search_for():
    context = {"user_default_region": "桃園市楊梅區"}
    result = understanding.understand("幫我查楊梅民生街的成交行情", context)
    assert result["clarification_required"] is False
    assert result["entities"]["location_text"] == "桃園市楊梅區民生街"


def test_an_explicit_city_still_wins_over_the_remembered_one():
    context = {"user_default_region": "桃園市楊梅區"}
    result = understanding.understand("幫我查台中市西屯區青海路", context)
    assert result["entities"]["location_text"] == "台中市西屯區青海路"


def test_without_a_remembered_region_it_still_asks():
    result = understanding.understand("幫我查民生街均價", {})
    assert result["clarification_required"] is True
    assert "縣市" in result["clarify_question"]
