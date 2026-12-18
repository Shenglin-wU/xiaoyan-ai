"""房貸試算：用 Python 算，不是用嘴巴算。

「1250萬的房子，貸八成、利率2.1%、30年，月付多少？」 — the most ordinary sum in this
owner's day — came back as 「隨時聽候您的吩咐，BOSS」. The follow-up, 自備款, was answered
by the model doing the arithmetic in its head, which this project forbids for the
same reason it forbids faking success: a number nobody computed is a number nobody
can stand behind.
"""

from __future__ import annotations

import pytest

from app.agent import loan_math
from app.agent.skills import loan_calc


def _say(message: str) -> str:
    envelope = loan_calc.run(message, "c1")
    assert envelope is not None, message
    return envelope["friendly_message"]


# ------------------------------------------------------------------ the arithmetic

def test_the_level_payment_is_the_standard_formula():
    """1,000萬 at 2.1% over 30 years is about 37,469 a month."""
    monthly = loan_math.level_payment(10_000_000, 0.021 / 12, 360)
    assert 37_400 <= monthly <= 37_540


def test_a_zero_rate_is_not_a_division_by_zero():
    assert loan_math.level_payment(1_200_000, 0.0, 120) == 10_000


def test_the_grace_period_pays_interest_only_and_costs_more_overall():
    plain = loan_math.compute(loan_math.LoanTerms(12_500_000, 0.8, 0.021, 30))
    graced = loan_math.compute(loan_math.LoanTerms(12_500_000, 0.8, 0.021, 30, grace_years=3))
    assert graced.grace_monthly_payment == pytest.approx(10_000_000 * 0.021 / 12, rel=1e-6)
    assert graced.monthly_payment > plain.monthly_payment, "the rest is repaid in fewer years"
    assert graced.total_interest > plain.total_interest, "nothing is free"


def test_the_principal_is_never_reported_as_repaid_during_the_grace_period():
    graced = loan_math.compute(loan_math.LoanTerms(10_000_000, 1.0, 0.02, 20, grace_years=3))
    assert any("本金" in note for note in graced.notes)


# ------------------------------------------------------------------ reading it

@pytest.mark.parametrize("message, field, value", [
    ("1250萬的房子，貸八成、利率2.1%、30年，月付多少？", "price", 12_500_000),
    ("1250萬的房子，貸八成、利率2.1%、30年，月付多少？", "ratio", 0.8),
    ("1250萬的房子，貸八成、利率2.1%、30年，月付多少？", "annual_rate", 0.021),
    ("1250萬的房子，貸八成、利率2.1%、30年，月付多少？", "years", 30),
    ("1.25億貸七成利率2.3趴 30年月付", "price", 125_000_000),
    ("貸1000萬，利率2%，20年，寬限3年，月付多少", "grace_years", 3),
])
def test_the_terms_are_read_out_of_the_sentence(message, field, value):
    assert loan_calc.parse(message)[field] == value


def test_a_named_loan_is_the_loan_not_the_price():
    """「貸1000萬」 read as a price and multiplied by the default 80% quoted payments
    on 800萬 — a wrong answer to a fully specified question."""
    terms = loan_calc.parse("貸1000萬，利率2%，20年")
    assert terms["loan_amount"] == 10_000_000
    assert terms["price"] is None
    said = _say("貸1000萬，利率2%，20年，月付多少")
    assert "1,000 萬" in said
    assert "800 萬" not in said


def test_a_share_is_arithmetic_when_both_were_said():
    said = _say("總價1250萬貸1000萬，利率2.1%，30年")
    assert "自備款 250 萬" in said
    assert "用一般的八成" not in said, "that is a derived share, not an assumption"


# ------------------------------------------------------------------ answering it

def test_the_question_that_used_to_get_no_answer():
    said = _say("1250萬的房子，貸八成、利率2.1%、30年，月付多少？")
    assert "每月本息 37,464 元" in said, "the monthly payment is the answer, to the dollar"
    assert "自備款 250 萬" in said


def test_the_share_is_said_in_tenths():
    """成 is a tenth; round(ratio * 100) printed 「貸 80 成」."""
    assert "貸 8 成" in _say("1250萬的房子，貸八成、利率2.1%、30年，月付多少？")


def test_a_missing_rate_is_asked_for_rather_than_invented():
    """The rate is the number the bank gives you and the one a customer repeats
    back, so a made-up one makes every figure under it wrong."""
    said = _say("1250萬的房子貸八成，月付多少")
    assert "利率" in said
    assert "萬" in said, "what IS known is still answered"
    assert "每月本息" not in said


def test_a_down_payment_question_needs_no_rate_at_all():
    said = _say("總價1250萬，自備款要準備多少？")
    assert "自備款 250 萬" in said
    assert "利率" not in said


def test_a_default_is_always_labelled_as_one():
    assert "一般的八成" in _say("總價1250萬，自備款要準備多少？")


def test_an_impossible_term_is_refused():
    assert "超出" in _say("1250萬貸八成，利率90%，30年，月付多少")


# ------------------------------------------------------------------ whose turn it is

@pytest.mark.parametrize("message", [
    "1250萬的房子，仲介費 2% 是多少",   # a commission, not a mortgage
    "幫我查楊梅的行情",
    "每天九點提醒我吃藥",
])
def test_it_does_not_take_turns_that_are_not_about_a_loan(message):
    assert loan_calc._eligible(message) is False


def test_it_is_registered_and_reachable():
    from app.agent.skills import registry as skill_registry

    skill_registry.ensure_loaded()
    assert skill_registry.get("loan_calc") is not None
    assert skill_registry.get_executor("run_loan_calc") is not None


def test_exactly_one_skill_claims_a_mortgage_question():
    from app.agent.skills import registry as skill_registry

    skill_registry.ensure_loaded()
    eligible = [s.name for s in skill_registry.eligible_skills(
        "1250萬的房子，貸八成、利率2.1%、30年，月付多少？", {"conversation_id": "c1"})]
    assert eligible == ["loan_calc"]


def test_a_percentage_is_not_a_price():
    """「那利率變成 2.5% 呢」 was read as a price of 2.5萬 and answered
    「每月本息 79 元」 — a confident, absurd number, which is the worst kind of
    wrong. A follow-up that names one term and no money belongs to the model,
    which has the earlier turn."""
    assert loan_calc.parse("那利率變成 2.5% 呢")["price"] is None
    assert loan_calc._eligible("那利率變成 2.5% 呢") is False
    assert loan_calc._eligible("改成 20 年呢") is False
    assert loan_calc._eligible("貸八成呢") is False


def test_a_real_price_is_still_read():
    assert loan_calc.parse("1250萬的房子，貸八成、利率2.1%、30年")["price"] == 12_500_000
    assert loan_calc.parse("貸1000萬，利率2%，20年")["loan_amount"] == 10_000_000


def test_a_loan_balance_told_in_a_story_is_not_a_question():
    """2026-11-05: 「…他原本的貸款還有600多萬」 was answered 「總價 600 萬、貸 8 成」."""
    from app.agent.skills import loan_calc

    assert not loan_calc._eligible("你帶我，我想問一下，因為我有客戶他想要再買一間，對，那他原本的貸款還有600多萬")
    assert loan_calc._eligible("貸款600萬利率2%、30年，月付多少")
    assert loan_calc._eligible("總價1250萬，自備款要準備多少")


@pytest.mark.parametrize("said,loan,price,rate,years", [
    ("貸款八百萬三十年利率2.1%月付多少", 8_000_000, None, 0.021, 30),
    ("貸款一千二百萬 利率百分之二點一 二十年", 12_000_000, None, 0.021, 20),
    ("房貸一千兩百萬，三十年，利率二點一趴，月付多少", 12_000_000, None, 0.021, 30),
    ("借300萬 7年 利率3%月付", 3_000_000, None, 0.03, 7),
    ("總價1500萬貸八成30年利率2.185%月繳多少", None, 15_000_000, 0.02185, 30),
])
def test_amounts_and_rates_as_people_say_them(said, loan, price, rate, years):
    """2026-11-09: spoken amounts and rates were not read, 「借300萬」 was a price (80% of it
    quoted) and 「30年利率」 lost its 30 years."""
    terms = loan_calc.parse(said)
    assert terms["loan_amount"] == loan and terms["price"] == price
    assert abs(terms["annual_rate"] - rate) < 1e-9 and terms["years"] == years
