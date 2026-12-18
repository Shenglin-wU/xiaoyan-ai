"""One Chinese-numeral parser, and every former copy still behaves as its caller needs."""

from __future__ import annotations

from app.agent import zh_numbers


def test_the_numbers_people_say():
    cases = {"一": 1, "兩": 2, "十": 10, "十二": 12, "二十": 20, "二十五": 25, "九十九": 99,
             "零": 0, "12": 12, "８": 8}
    for text, want in cases.items():
        assert zh_numbers.to_int(text) == want, text
    for not_a_number in ("", "幾", "半", "十幾", "①", "abc"):
        assert zh_numbers.to_int(not_a_number) is None, not_a_number


def test_each_former_copy_keeps_its_own_default():
    from app.agent import one_off_time, routine_intent
    from app.agent.skills import file_browse, loan_calc, youtube_play

    assert routine_intent._zh_num("十五") == 15
    assert one_off_time._lead_amount("半") == 0.5 and one_off_time._lead_amount("十五") == 15.0
    assert one_off_time._lead_amount("幾") == 0.0, "lead time: not a number is no lead"
    assert youtube_play._to_int("第") is None and youtube_play._to_int("二十三") == 23
    assert loan_calc._zh_int("三十") == 30 and loan_calc._zh_int("二十五") == 25
    assert file_browse._number("幾") == 10, "a listing with an unreadable count shows ten"
    assert file_browse._number("三") == 3


def test_news_and_ordinals_read_teens_as_teens():
    from app.agent import router_news, understanding

    assert router_news._parse_news_count("幫我找十五則新聞") == 15
    assert understanding.parse_ordinal("第十二個") == 12, "was 2: 第十二個 picked the second item"
    assert understanding.parse_ordinal("第三個是什麼") == 3
