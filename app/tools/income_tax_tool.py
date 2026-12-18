"""income_tax_estimate — Taiwan income tax from the published figures, computed locally."""

from __future__ import annotations

from app.agent import income_tax
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    return True


def _num(value) -> int:
    if value is None or value == "":
        return 0
    try:
        return max(0, int(round(float(str(value).replace(",", "").strip() or 0))))
    except (TypeError, ValueError):
        return -1


def _estimate(payload: dict) -> ToolResult:
    year = payload.get("year") or income_tax.current_tax_year()
    if year not in income_tax.YEARS:
        known = "、".join(f"{y}年度" for y in sorted(income_tax.YEARS))
        return results.fail("unknown_tax_year",
                            f"{year}年度的稅額標準我沒有，目前有的是{known}。")
    fields = {k: _num(payload.get(k)) for k in
              ("annual_salary", "monthly_salary", "months", "other_income",
               "spouse_annual_salary", "dependents", "elderly")}
    bad = [k for k, v in fields.items() if v < 0]
    if bad:
        return results.fail("bad_number", f"這些欄位不是數字：{'、'.join(bad)}。")
    months = fields["months"] or 12
    salary = fields["annual_salary"] or fields["monthly_salary"] * months
    if not salary and not fields["other_income"]:
        return results.fail("no_income", "沒有收入金額（monthly_salary 或 annual_salary）。")
    r = income_tax.estimate(year=year, salary=salary, other_income=fields["other_income"],
                            married=bool(payload.get("married")),
                            spouse_salary=fields["spouse_annual_salary"],
                            dependents=fields["dependents"], elderly=fields["elderly"])
    basis = (f"月薪 {fields['monthly_salary']:,} 元 × {months} 個月"
             if not fields["annual_salary"] and fields["monthly_salary"] else "")
    lines = [
        f"{year}年度（{r['income_year']} 年的所得，{r['filed_in']} 年 5 月申報）",
        f"全年所得 {r['total_income']:,} 元" + (f"（{basis}）" if basis else ""),
        f"減：免稅額 {r['exemption']:,}、標準扣除額 {r['standard_deduction']:,}、"
        f"薪資扣除額 {r['salary_deduction']:,}"
        + (f"、基本生活費差額 {r['basic_living_difference']:,}" if r["basic_living_difference"] else ""),
        f"所得淨額 {r['net_income']:,} 元，最高稅率 {round(r['rate'] * 100)}%，"
        f"應納稅額約 {r['tax']:,} 元" + (f"（{r['method']}）" if payload.get("married") else ""),
    ]
    notes = [f"沒算進：{income_tax.NOT_COUNTED}"]
    # The basic living cost only changes the result for a household it can exceed.
    if r["basic_living_estimated"] and (r["basic_living_difference"] or payload.get("married")
                                        or fields["dependents"]):
        notes.append(f"{year}年度的基本生活費還沒公告，先用上一年度的金額")
    r["notes"] = notes
    return results.ok("；".join(lines) + "。" + "；".join(notes) + "。", r,
                      executed=True, verified=True,
                      verification_evidence=["computed_locally", f"tax_year:{year}"])


def _map(args: dict) -> dict:
    out = {k: args.get(k) for k in
           ("annual_salary", "monthly_salary", "months", "other_income",
            "spouse_annual_salary", "dependents", "elderly", "married")}
    year = args.get("year")
    try:
        out["year"] = int(year) if year not in (None, "") else None
        if out["year"] and out["year"] > 1911:      # 2026 → 115: a Western year said
            out["year"] -= 1911
    except (TypeError, ValueError):
        out["year"] = -1
    return out


_SPECS = [
    ToolSpec(
        name="income_tax_estimate",
        description=("用財政部公告的數字在本機估台灣綜合所得稅：免稅額、標準扣除額、"
                     "薪資扣除額、基本生活費、累進稅率，已婚會比較合併與薪資分開計稅取較低的。"
                     "問所得稅、要繳多少稅、會不會被課稅都用這個，不要上網查級距、也不要心算。"
                     "只填使用者說過的：沒說年終就用 12 個月，沒說結婚、扶養就不填；"
                     "回答先講照他說的條件算出的數字，有年終的情況最多當一句補充。"
                     "year 是民國年度（所得發生的那一年），不填就用今年的所得。"),
        parameters_schema={"type": "object", "properties": {
            "monthly_salary": {"type": "number", "description": "月薪（元）"},
            "months": {"type": "number", "description": "一年領幾個月，含年終；沒說就不填（12）"},
            "annual_salary": {"type": "number", "description": "年薪（元），有說年薪才填"},
            "other_income": {"type": "number", "description": "薪資以外的年所得（利息、租金、執行業務）"},
            "married": {"type": "boolean", "description": "已婚合併申報"},
            "spouse_annual_salary": {"type": "number", "description": "配偶年薪"},
            "dependents": {"type": "number", "description": "受扶養人數（不含本人、配偶）"},
            "elderly": {"type": "number", "description": "全戶年滿 70 歲的人數"},
            "year": {"type": "integer", "description": "民國年度，例如 114、115"}}},
        handler=_estimate, capability=_available, payload_mapper=_map,
        risk_level="low", state=STABLE, has_integration_test=True, domain="analysis",
        capability_category="query",
    ),
]

for _spec in _SPECS:
    register(_spec)
