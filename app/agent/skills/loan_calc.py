"""SKILL: loan_calc — 房貸試算，用 Python 算，不是用嘴巴算。

「1250萬的房子，貸八成、利率2.1%、30年，月付多少？」 came back as 「隨時聽候您的吩咐」,
and 「總價1250萬，自備款要準備多少？」 was answered by the model doing the sum in its
head. Both are wrong in the same way: the most ordinary number in this owner's day
either did not arrive or arrived with nobody behind it.

Deterministic and offline. It never invents an interest rate — that is the number the
bank gives you and the one a customer repeats back — so if the question needs a rate
and none was said, it asks for that one thing. 成數 and 年限 have ordinary defaults,
and when a default is used the answer says so.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from app.agent.skills.spec import Preconditions, Safety, SkillSpec, Steps

HANDLER = "run_loan_calc"

DEFAULT_RATIO = 0.8
DEFAULT_YEARS = 30

_ZH_UNITS = {"億": 100_000_000, "萬": 10_000, "千": 1_000}
_MONEY_RE = re.compile(r"([0-9][0-9,\.]*)\s*(億|萬|千)?")
_RATIO_RE = re.compile(r"(?:貸|貸款|房貸)?\s*(?:成數)?\s*([0-9]{1,3}|[一二兩三四五六七八九十])\s*成"
                       r"|貸\s*([0-9]{1,3})\s*%")
_RATE_RE = re.compile(r"(?:利率|年息|利息)?\s*([0-9]+(?:\.[0-9]+)?)\s*(?:%|％|趴|巴仙)"
                      r"|利率\s*([0-9]+(?:\.[0-9]+)?)")
# 「30年利率2.185%」 is thirty years, then the rate: a number right before 年 owns it, so only
# 年息 is excluded (年利率 had dropped the term, 2026-11-09).
_YEARS_RE = re.compile(r"([0-9]{1,2}|[一二兩三四五六七八九十]{1,3})\s*年(?!息)")
_GRACE_RE = re.compile(r"寬限(?:期)?\s*([0-9]{1,2}|[一二兩三四五六七八九十]{1,3})\s*年"
                       r"|寬限(?:期)?\s*([0-9]{1,2})")

_LOAN_CUES = ("房貸", "貸款", "月付", "每月要繳", "每月繳", "自備款", "頭期款", "頭期",
              "本息", "寬限", "利率", "貸幾成", "貸多少")
_PAYMENT_CUES = ("月付", "每月", "月繳", "本息", "利息", "還多少", "繳多少", "寬限")
_DOWN_CUES = ("自備款", "頭期款", "頭期", "準備多少", "要準備")


def _zh_int(text: str) -> Optional[int]:
    """八 -> 8, 三十 -> 30, 二十五 -> 25. Digits pass straight through."""
    from app.agent import zh_numbers

    return zh_numbers.to_int(text)


# A number followed by one of these is not money. 「那利率變成 2.5% 呢」 was read as a
# price of 2.5萬 and answered 「每月本息 79 元」 — a confident, absurd number, which is
# the worst kind of wrong.
_NOT_MONEY_AFTER = ("%", "％", "趴", "巴仙", "年", "成", "期", "月", "次", "個月")


def _money(text: str) -> Optional[float]:
    """The price, in TWD. 1250萬 / 1,250 萬 / 1.25億 / 1250000."""
    body = text or ""
    match = None
    for candidate in _MONEY_RE.finditer(body):
        tail = body[candidate.end():candidate.end() + 3].lstrip()
        if candidate.group(2) is None and tail.startswith(_NOT_MONEY_AFTER):
            continue
        match = candidate
        break
    if not match:
        return None
    try:
        amount = float(match.group(1).replace(",", ""))
    except ValueError:
        return None
    unit = _ZH_UNITS.get(match.group(2) or "", 1)
    value = amount * unit
    # A bare number small enough to be a 萬 figure almost always is one: nobody
    # shops for a 1,250 dollar house.
    if unit == 1 and value < 100_000:
        value *= 10_000
    return value if value > 0 else None


# Amounts and rates as people say them: 「貸款八百萬三十年」, 「一千兩百萬」, 「利率百分之二點一」,
# 「二點一趴」 were not read and the turn asked for what it had been told (2026-11-09). The
# calculator's amount reader is the one that reads them; the unit 萬 / 億 stays for _money.
_ZH_AMOUNT_BEFORE_UNIT_RE = re.compile(r"([0-9.零〇一二兩三四五六七八九十百千]+)(?=\s*(?:萬|億))")
_ZH_DECIMAL_RE = re.compile(r"([零一二兩三四五六七八九十]+)點([零一二三四五六七八九]+)")
_PERCENT_SAID_RE = re.compile(r"百分之\s*([0-9]+(?:\.[0-9]+)?)")


def _spoken_to_digits(text: str) -> str:
    from app.agent.skills import calculate

    def amount(m: re.Match) -> str:
        run = m.group(1)
        if re.fullmatch(r"[0-9.]+", run):
            return run
        value = calculate._amount_value(run)
        return format(value.normalize(), "f") if value is not None else run

    def decimal(m: re.Match) -> str:
        whole = calculate._amount_value(m.group(1))
        tail = "".join(str(calculate._ZH_VALUE[c]) for c in m.group(2))
        return f"{format(whole.normalize(), 'f')}.{tail}" if whole is not None else m.group(0)

    text = _ZH_AMOUNT_BEFORE_UNIT_RE.sub(amount, text or "")
    text = _ZH_DECIMAL_RE.sub(decimal, text)
    return _PERCENT_SAID_RE.sub(lambda m: m.group(1) + "%", text)


def parse(message: str) -> dict[str, Any]:
    """Pull the terms out of the sentence. Missing values stay missing."""
    text = _spoken_to_digits(message or "")
    out: dict[str, Any] = {"price": None, "loan_amount": None, "ratio": None,
                           "annual_rate": None, "years": None, "grace_years": 0,
                           "wants_payment": False, "wants_down_payment": False}
    # 「貸1000萬」 names the LOAN, not the price. Read as a price and multiplied by the
    # default 80%, it quoted payments on 800萬 — a wrong answer to a question that
    # was fully specified.
    # 「借300萬」 is borrowing too: read as a price, 80% of it was quoted (2026-11-09).
    named_loan = re.search(r"(?:貸(?:款)?|借(?:款|錢|了)?)\s*([0-9][0-9,\.]*)\s*(億|萬|千)", text)
    if named_loan:
        out["loan_amount"] = _money(named_loan.group(1) + (named_loan.group(2) or ""))
    # The price is read from the part of the sentence before any 貸/利率 clause, so
    # 「貸 1000 萬」 inside 「1250萬的房子，貸八成」 cannot be mistaken for the price.
    # `or text` here used to swallow the whole sentence when 貸 opens it, because an
    # empty head is falsy — so 「貸1000萬」 became the price after all.
    head = re.split(r"貸|借|利率|年息", text, maxsplit=1)[0]
    out["price"] = _money(head)
    if out["price"] is None and out["loan_amount"] is None:
        out["price"] = _money(text)

    ratio = _RATIO_RE.search(text)
    if ratio:
        if ratio.group(1):
            value = _zh_int(ratio.group(1))
            if value:
                out["ratio"] = value / 10.0 if value <= 10 else value / 100.0
        elif ratio.group(2):
            out["ratio"] = int(ratio.group(2)) / 100.0
    if out["ratio"] is None:
        percent = re.search(r"貸\s*([0-9]{2,3})\s*(?:%|％)", text)
        if percent:
            out["ratio"] = int(percent.group(1)) / 100.0

    rate = _RATE_RE.search(text)
    if rate:
        raw = rate.group(1) or rate.group(2)
        try:
            out["annual_rate"] = float(raw) / 100.0
        except (TypeError, ValueError):
            pass

    years = _YEARS_RE.search(re.sub(_GRACE_RE, " ", text))
    if years:
        out["years"] = _zh_int(years.group(1))
    grace = _GRACE_RE.search(text)
    if grace:
        out["grace_years"] = _zh_int(grace.group(1) or grace.group(2) or "") or 0

    out["wants_payment"] = any(cue in text for cue in _PAYMENT_CUES)
    out["wants_down_payment"] = any(cue in text for cue in _DOWN_CUES)
    if not out["wants_payment"] and not out["wants_down_payment"]:
        out["wants_payment"] = True
    return out


# Saving is not borrowing: 「每個月存 5000 元，年利率 2%，10 年後有多少」 (2026-10-25) was
# answered as a 5,000 萬 mortgage at 8 成 - 利率 alone had made it a loan.
_SAVING_RE = re.compile(r"存(?!款機)|儲蓄|定存|零存|複利|本利和|累積|攢")
_BORROWING_RE = re.compile(r"貸|頭期|自備款|本息|寬限|月付|繳")


# A loan figure in a story is not a question. 「我有客戶想再買一間，他原本的貸款還有600
# 多萬」 (2026-11-05, said while explaining a case) was answered 「總價 600 萬、貸 8 成 =
# 貸款 480 萬」 - nothing had been asked yet, and the 600 萬 was a balance, not a price.
_ASKS_RE = re.compile(r"多少|幾|算|怎麼|要準備|[？?]|嗎|呢")


def _eligible(message: str, context: Optional[dict] = None) -> bool:
    text = message or ""
    if not any(cue in text for cue in _LOAN_CUES):
        return False
    if _SAVING_RE.search(text) and not _BORROWING_RE.search(text):
        return False
    if not _ASKS_RE.search(text) and not any(cue in text for cue in _PAYMENT_CUES + _DOWN_CUES):
        return False
    terms = parse(text)
    return bool(terms["price"] or terms["loan_amount"])


def _reply(text: str, reason: str) -> dict:
    from app.agent import progress

    return {"status": progress.DONE, "friendly_message": text,
            "steps": [], "confirmation": None, "context_update": {},
            "metrics": {"llm_rounds": 0, "tool_calls": 0},
            "meta": {"reason": reason, "tool_loop": False}}


def _dollars(amount) -> str:
    """A monthly payment to the dollar: 「每月 3.0 萬」 hid ~700 元 either way, and the
    monthly figure is the one people budget with (2026-10-25)."""
    return f"{round(float(amount or 0)):,} 元"


def _nl() -> str:
    return chr(10)


def run(message: str, conversation_id: str) -> Optional[dict]:
    from app.agent import loan_math

    terms = parse(message or "")
    price, named_loan = terms["price"], terms["loan_amount"]
    if not price and not named_loan:
        return None
    ratio = terms["ratio"]
    if named_loan and not price:
        # The loan is known outright: there is no price to take a share of and no
        # down payment to report, so invent neither.
        principal, down, used_default_ratio = named_loan, None, False
        price, ratio = named_loan, 1.0
    elif named_loan:
        # Both were said, so the share is arithmetic, not an assumption.
        principal, down = named_loan, price - named_loan
        ratio, used_default_ratio = (named_loan / price if price else 0.0), False
    else:
        used_default_ratio = ratio is None
        ratio = DEFAULT_RATIO if used_default_ratio else ratio
        principal = price * ratio
        down = price - principal
    nl = _nl()
    wan = loan_math.in_wan
    # 成 is a tenth. round(ratio * 100) printed 「貸 80 成」.
    cheng = f"{ratio * 10:g}"

    if terms["wants_down_payment"] and not terms["wants_payment"]:
        if down is None:
            return _reply(f"貸款 {wan(principal)}。要算自備款的話，跟我說總價多少。",
                          "loan_needs_price")
        line = (f"總價 {wan(price)}，貸 {cheng} 成的話：{nl}"
                f"・自備款 {wan(down)}{nl}・貸款 {wan(principal)}")
        if used_default_ratio:
            line += nl + "（成數我用一般的八成算；你們談的成數不同就跟我說。）"
        return _reply(line, "loan_down_payment")

    rate = terms["annual_rate"]
    if rate is None:
        # Never invent a rate. It is the number the bank gives you and the one a
        # customer repeats back, so a made-up one makes every figure below it wrong.
        known = (f"總價 {wan(price)}、貸 {cheng} 成 = 貸款 {wan(principal)}，"
                 f"自備款 {wan(down)}。") if down is not None else f"貸款 {wan(principal)}。"
        return _reply(
            known + nl + "月付要算的話，跟我說利率幾趴就行（年限沒講我就用 30 年）。",
            "loan_needs_rate")

    years = terms["years"] or DEFAULT_YEARS
    used_default_years = terms["years"] is None
    grace = terms["grace_years"] or 0
    if years > loan_math.MAX_YEARS or rate > loan_math.MAX_RATE:
        return _reply("這個年限或利率超出一般房貸的範圍，你再確認一下數字。", "loan_out_of_range")

    result = loan_math.compute(loan_math.LoanTerms(
        price=price, ratio=ratio, annual_rate=rate, years=years, grace_years=grace))
    r = result.public()
    if down is None:
        lines = [f"貸款 {wan(principal)}、利率 {r['annual_rate_percent']}%、{years} 年："]
    else:
        lines = [f"總價 {wan(price)}、貸 {cheng} 成、"
                 f"利率 {r['annual_rate_percent']}%、{years} 年："]
        lines.append(f"・貸款 {wan(r['principal'])}，自備款 {wan(r['down_payment'])}")
    if grace:
        lines.append(f"・寬限期 {grace} 年：每月 {_dollars(r['grace_monthly_payment'])}（只繳息）")
        lines.append(f"・寬限期滿：每月 {_dollars(r['monthly_payment'])}")
    else:
        lines.append(f"・每月本息 {_dollars(r['monthly_payment'])}")
    lines.append(f"・{years} 年總利息 {wan(r['total_interest'])}，本息合計 {wan(r['total_paid'])}")
    for note in r["notes"]:
        lines.append("・" + note)
    tail = []
    if used_default_ratio:
        tail.append("成數用一般的八成")
    if used_default_years:
        tail.append("年限用 30 年")
    if tail:
        lines.append("（" + "、".join(tail) + "；有別的條件跟我說，我重算。）")
    return _reply(nl.join(lines), "loan_calculated")


SKILL = SkillSpec(
    name="loan_calc",
    intent_description=(
        "使用者要算房貸:月付多少、自備款多少、寬限期怎麼繳、總利息多少。"
        "純本機計算,不上網、不操作畫面。"
    ),
    trigger_examples={
        "positive": ["1250萬的房子，貸八成、利率2.1%、30年，月付多少",
                     "總價1250萬，自備款要準備多少", "貸1000萬利率2%、20年、寬限3年"],
        "negative": ["幫我查這一區的行情", "1250萬的房子仲介費2%是多少", "每天九點提醒我吃藥"],
    },
    preconditions=Preconditions(custom=_eligible),
    required_tools=(),
    steps=Steps.deterministic(HANDLER),
    output_contract="loan",
    safety=Safety(risk="low", external_side_effect=False),
    priority_hint=78,
    enabled=True,
    executor_finishes=False,
)
# Registration is performed explicitly by registry.ensure_loaded().
