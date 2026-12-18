"""Mortgage arithmetic, done in Python.

「1250萬的房子，貸八成、利率2.1%、30年，月付多少？」 is the single most common sum in
this owner's day, and it came back as 「隨時聽候您的吩咐」 — a non-answer. The next
question, 自備款, was answered by the model doing the arithmetic in its head, which
this project forbids for the same reason it forbids faking success: a number nobody
computed is a number nobody can stand behind.

Pure and offline. Amortisation is the standard level-payment formula, with the
interest-only 寬限期 that Taiwanese mortgages actually offer, so the two payment
figures a buyer needs — during the grace period and after it — are both real.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

MAX_YEARS = 40
MAX_RATE = 0.30


@dataclass(frozen=True)
class LoanTerms:
    price: float                 # 總價, in TWD
    ratio: float                 # 貸款成數, 0-1
    annual_rate: float           # 年利率, 0-1
    years: int                   # 年限
    grace_years: int = 0         # 寬限期（只繳息）

    @property
    def principal(self) -> float:
        return self.price * self.ratio

    @property
    def down_payment(self) -> float:
        return self.price - self.principal


@dataclass
class LoanResult:
    terms: LoanTerms
    monthly_payment: float = 0.0            # after the grace period
    grace_monthly_payment: float = 0.0      # during it (interest only)
    total_interest: float = 0.0
    total_paid: float = 0.0
    notes: list[str] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        t = self.terms
        return {
            "price": round(t.price),
            "loan_ratio": round(t.ratio * 100),
            "principal": round(t.principal),
            "down_payment": round(t.down_payment),
            "annual_rate_percent": round(t.annual_rate * 100, 4),
            "years": t.years,
            "grace_years": t.grace_years,
            "monthly_payment": round(self.monthly_payment),
            "grace_monthly_payment": round(self.grace_monthly_payment),
            "total_interest": round(self.total_interest),
            "total_paid": round(self.total_paid),
            "notes": list(self.notes),
        }


def level_payment(principal: float, monthly_rate: float, months: int) -> float:
    """The equal instalment that clears ``principal`` in ``months``.

    A zero rate is not a special case anyone should have to remember: it is the
    principal spread evenly, and the standard formula divides by zero there.
    """
    if months <= 0:
        return 0.0
    if monthly_rate <= 0:
        return principal / months
    factor = (1 + monthly_rate) ** -months
    return principal * monthly_rate / (1 - factor)


def compute(terms: LoanTerms) -> LoanResult:
    """Monthly payment, grace-period payment, and what the interest adds up to."""
    result = LoanResult(terms=terms)
    principal = terms.principal
    if principal <= 0 or terms.years <= 0:
        return result
    monthly_rate = terms.annual_rate / 12.0
    grace_months = max(0, min(terms.grace_years, terms.years - 1)) * 12
    repay_months = terms.years * 12 - grace_months

    result.grace_monthly_payment = principal * monthly_rate if grace_months else 0.0
    result.monthly_payment = level_payment(principal, monthly_rate, repay_months)
    result.total_paid = (result.grace_monthly_payment * grace_months
                         + result.monthly_payment * repay_months)
    result.total_interest = result.total_paid - principal
    if grace_months:
        result.notes.append(
            "寬限期只繳利息，本金一毛沒還，期滿後月付會跳上去")
    return result


def in_wan(amount: float) -> str:
    """Money the way people say it here: 萬 for anything over ten thousand."""
    if abs(amount) >= 10000:
        wan = amount / 10000.0
        return f"{wan:,.1f} 萬" if abs(wan) < 100 else f"{wan:,.0f} 萬"
    return f"{amount:,.0f} 元"
