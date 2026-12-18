"""income_tax_estimate through the real executor, against hand-worked figures."""

from __future__ import annotations

from app.agent import executor, income_tax
from app.tools import manifest


def _run(args):
    return executor.run_tool("income_tax_estimate", args, confirmed=False)


def test_a_single_salary_is_taxed_by_the_announced_figures():
    # 115年度: 600,000 - 101,000 - 136,000 - 227,000 = 136,000 net, 5% = 6,800
    r = _run({"monthly_salary": 50000, "year": 115})
    assert r.success and r.verified and "computed_locally" in r.verification_evidence
    assert r.data["net_income"] == 136_000 and r.data["tax"] == 6_800
    assert "月薪 50,000 元 × 12 個月" in r.summary and "2027 年 5 月申報" in r.summary
    assert "基本生活費還沒公告" not in r.summary and "沒算進" in r.summary  # cannot matter here
    family = _run({"monthly_salary": 40000, "married": True, "dependents": 2, "year": 115})
    assert "基本生活費還沒公告" in family.summary and family.data["basic_living_difference"] > 0
    # 114年度: 600,000 - 97,000 - 131,000 - 218,000 = 154,000 net, 5% = 7,700
    old = _run({"monthly_salary": 50000, "year": 114})
    assert old.data["tax"] == 7_700 and "基本生活費還沒公告" not in old.summary
    # A year-end bonus is only counted when it was said.
    assert _run({"monthly_salary": 50000, "months": 14, "year": 115}).data["total_income"] == 700_000

    manifest.record([{"tool_name": "income_tax_estimate",
                      "test_name": "test_a_single_salary_is_taxed_by_the_announced_figures",
                      "passed": True}])


def test_brackets_and_progressive_difference():
    y = income_tax.YEARS[115]
    assert income_tax.bracket_tax(610_000, y) == (30_500, 0.05)
    assert income_tax.bracket_tax(1_000_000, y)[0] == 120_000 - 42_700
    assert income_tax.bracket_tax(6_000_000, y)[0] == 2_400_000 - 949_100
    # Each 累進差額 makes the tax continuous at the bracket bound.
    for (bound, rate, diff), (_, next_rate, next_diff) in zip(y.brackets, y.brackets[1:]):
        assert round(bound * rate - diff) == round(bound * next_rate - next_diff)


def test_a_married_couple_pays_the_cheaper_method():
    r = _run({"annual_salary": 2_000_000, "married": True,
              "spouse_annual_salary": 1_200_000, "year": 115})
    joint = income_tax.estimate(year=115, salary=2_000_000, married=True, spouse_salary=0)
    assert r.success and r.data["tax"] > 0
    assert r.data["method"] in ("合併計稅", "配偶薪資分開計稅", "本人薪資分開計稅")
    # Separate taxation never costs more than joint filing.
    all_joint_net = max(0, 3_200_000 - 202_000 - 272_000 - 454_000)
    assert r.data["tax"] <= income_tax.bracket_tax(all_joint_net, income_tax.YEARS[115])[0]
    assert joint["tax"] < r.data["tax"]


def test_what_it_cannot_estimate_is_said():
    assert _run({"monthly_salary": 50000, "year": 99}).error_type == "unknown_tax_year"
    assert _run({"monthly_salary": 50000, "year": 2026}).data["year"] == 115
    assert _run({}).error_type == "no_income"
    assert _run({"monthly_salary": "很多"}).error_type == "bad_number"
    # Low income: nothing is owed, and that is a real answer, not a failure.
    assert _run({"monthly_salary": 28000, "year": 115}).data["tax"] == 0
