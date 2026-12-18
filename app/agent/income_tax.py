"""Taiwan comprehensive income tax (綜合所得稅), estimated locally from the published figures.

「月薪 5 萬，一年所得稅大概要繳多少」 took three web searches and came back mixing the
2026 tax year with 114年度 and assuming a 14-month salary. The figures are public and
change once a year, so they live here, each year exactly as the Ministry of Finance
announced it, and the model only has to say what the person told it.

Only the common case is modelled: salaries plus other income, exemptions, the standard
deduction, the salary special deduction, the basic-living-cost difference, and for a
married couple the cheapest of joint filing and taxing either spouse's salary separately.
Itemised deductions and the other special deductions (rent, preschool children, long-term
care, disability, savings) are not, and every result says so rather than pretend.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional


@dataclass(frozen=True)
class TaxYear:
    exemption: int            # 免稅額, per person
    exemption_70: int         # 年滿 70 歲
    standard_single: int      # 標準扣除額
    standard_married: int
    salary_deduction: int     # 薪資所得特別扣除額, per earner, capped at the salary
    basic_living: int         # 每人基本生活費
    basic_living_announced: bool
    # (upper bound of net income, rate, 累進差額); the last bound is None
    brackets: tuple


# 財政部公告: 114年度 (filed May 2026) and 115年度 (filed May 2027).
# 115年度's 基本生活費 is announced late in the year; until then the 114年度 amount stands
# in for it and every result says so.
YEARS: dict[int, TaxYear] = {
    114: TaxYear(97_000, 145_500, 131_000, 262_000, 218_000, 213_000, True,
                 ((590_000, 0.05, 0), (1_330_000, 0.12, 41_300), (2_660_000, 0.20, 147_700),
                  (4_980_000, 0.30, 413_700), (None, 0.40, 911_700))),
    115: TaxYear(101_000, 151_500, 136_000, 272_000, 227_000, 213_000, False,
                 ((610_000, 0.05, 0), (1_380_000, 0.12, 42_700), (2_770_000, 0.20, 153_100),
                  (5_190_000, 0.30, 430_100), (None, 0.40, 949_100))),
}

NOT_COUNTED = "列舉扣除、房租、幼兒學前、長照、身障、儲蓄投資等扣除額，以及勞退自提"


def current_tax_year(today: Optional[date] = None) -> int:
    """The year whose income is being earned now (民國年), filed the following May."""
    return (today or date.today()).year - 1911


def bracket_tax(net: int, year: TaxYear) -> tuple[int, float]:
    for bound, rate, diff in year.brackets:
        if bound is None or net <= bound:
            return max(0, round(net * rate - diff)), rate
    return 0, 0.0  # unreachable: the last bracket has no bound


def estimate(*, year: int, salary: int, other_income: int = 0, married: bool = False,
             spouse_salary: int = 0, dependents: int = 0, elderly: int = 0) -> dict:
    """One household's tax for one year. Amounts are whole NT dollars per year."""
    y = YEARS[year]
    people = 1 + (1 if married else 0) + max(0, dependents)
    elderly = min(max(0, elderly), people)
    exemption = y.exemption * (people - elderly) + y.exemption_70 * elderly
    standard = y.standard_married if married else y.standard_single
    basic_diff = max(0, y.basic_living * people - (exemption + standard))
    self_ded = min(salary, y.salary_deduction)
    spouse_ded = min(spouse_salary, y.salary_deduction) if married else 0
    total_income = salary + other_income + (spouse_salary if married else 0)

    joint_net = max(0, total_income - exemption - standard - self_ded - spouse_ded - basic_diff)
    joint_tax, joint_rate = bracket_tax(joint_net, y)
    best = {"method": "合併計稅", "net_income": joint_net, "tax": joint_tax, "rate": joint_rate}

    if married and salary and spouse_salary:
        # 薪資分開計稅: one spouse's salary, less its own deduction and that spouse's
        # exemption, is taxed on its own; the rest stays joint. The system picks the cheaper.
        for who, wage, ded in (("配偶薪資分開計稅", spouse_salary, spouse_ded),
                               ("本人薪資分開計稅", salary, self_ded)):
            part_net = max(0, wage - ded - y.exemption)
            part_tax, _ = bracket_tax(part_net, y)
            rest_net = max(0, total_income - wage - (exemption - y.exemption) - standard
                           - (self_ded + spouse_ded - ded) - basic_diff)
            rest_tax, rest_rate = bracket_tax(rest_net, y)
            if part_tax + rest_tax < best["tax"]:
                best = {"method": who, "net_income": rest_net + part_net,
                        "tax": part_tax + rest_tax, "rate": rest_rate}

    return {
        "year": year, "filed_in": year + 1912, "income_year": year + 1911,
        "total_income": total_income, "exemption": exemption, "standard_deduction": standard,
        "salary_deduction": self_ded + spouse_ded, "basic_living_difference": basic_diff,
        "basic_living_estimated": not y.basic_living_announced, **best,
    }
