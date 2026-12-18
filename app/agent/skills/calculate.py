"""SKILL: calculate — compute aggregate statistics over a list of numbers the
user gave in the message, IN LOCAL PYTHON (Phase 4, general tool-type skill).

General capability (anyone can use), tool-type (kind="tool"): it does NOT seize
the computer, opens no browser, needs no API key. It wraps the existing,
already-qualified `data_analyze` computation (`app/agent/data_analysis.py`) — the
model never hand-calculates (§6). So this skill is the SELECTION + presentation
layer over a ready-made tool; the arithmetic stays in data_analysis.

Scope (conservative, documented): AGGREGATE statistics on a number list —
總和 / 平均 / 中位數 / 最小 / 最大. It is deliberately NOT a general expression
calculator (1+2×3) nor a domain calculator (房仲稅費 — that is a deferred domain
pack). Eligibility therefore requires an explicit aggregation cue AND ≥2 parseable
numbers, so a bare 「算稅費 1500萬」 (one number, no aggregation term) is left to
the general loop rather than averaging nonsense.

Mutual exclusivity (the architecture's anti-intent-fight rule): the precondition
excludes a paste-style-learning blob and a routine command (defense in depth), and
its aggregation-cue + ≥2-numbers gate cannot co-fire with the image / draft /
real-price skills (none of their trigger phrases carry an aggregation term with two
bare numbers). It is tier-2 (dispatched after the conversation-control
interceptors, before provider selection — like social_image_asset), so a pending
confirmation / interrupt is never preempted.
"""

from __future__ import annotations

import re
from typing import Optional

from app.agent import data_analysis as da
from app.agent.skills.spec import Preconditions, Safety, SkillSpec, Steps

HANDLER = "run_calculate"

# Explicit AGGREGATION terms only — NOT a bare 「算」 (which would hijack domain
# math like 算稅費). 「均值/平均」 but not bare 「均」 (so 均價 / real-price never matches).
_STATS_CUES = (
    "平均", "均值", "中位數", "中位", "總和", "加總", "總計", "合計",
    "統計", "最大值", "最小值", "算平均", "幾筆", "加起來",
)
_MIN_NUMBERS = 2


def _has_stats_cue(message: str) -> bool:
    return any(cue in (message or "") for cue in _STATS_CUES)


def _eligible(message: str, context: Optional[dict] = None) -> bool:
    from app.agent.skills import routine_reminder as routine
    from app.agent.skills import style_learning_from_paste as paste

    msg = message or ""
    # Mutual exclusion at the precondition layer: a pasted-posts style-learning blob
    # or a routine command is never a calculation, even if its content carries digits.
    if paste._eligible(msg, context):
        return False
    if routine._eligible(msg, context):
        return False
    if arithmetic(msg) is not None:
        return True
    if not _has_stats_cue(msg):
        return False
    if da.mentions_a_range(msg):
        # A range gives endpoints, not samples. Summing 1 and 100 for 「1 到 100 的總和」
        # produced 101 and presented it as the answer.
        return False
    return len(da.sample_numbers(msg)["values"]) >= _MIN_NUMBERS


# Only the everyday verb. 總和/加總 are the statistics words and keep the full report.
_SUM_CUES = ("加起來",)
_OTHER_STATS = ("平均", "均值", "中位", "最大", "最小", "統計")


def _asks_only_for_the_sum(message: str) -> bool:
    msg = message or ""
    return any(c in msg for c in _SUM_CUES) and not any(c in msg for c in _OTHER_STATS)


def _fmt(n: float) -> str:
    """Trim a trailing .0 so an integer result reads as an integer."""
    if n is None:
        return "—"
    return str(int(n)) if float(n).is_integer() else str(round(n, 2))


# 「這五筆成交價 980萬、1250萬…，幫我看看平均落在哪、有沒有偏離很大的」 was answered
# 「總和 57600000、平均 11520000…」 and the question about the odd one out was not
# answered at all (installed log, 2026-11-03). Numbers come back in the unit they were
# said in, with thousands marks, and a question about outliers gets an answer.
_SAID_IN_WAN_RE = re.compile(r"\d\s*萬")
_ASKS_OUTLIER_RE = re.compile(r"偏離|離群|異常|特別(?:高|低|多|少)|差(?:很多|太多|最多)|落差|有沒有.{0,4}(?:怪|奇怪|離譜)")


def _say(n: float, wan: bool) -> str:
    """How a person would say the number: 1152 萬 for money said in 萬, 1,505 otherwise."""
    if n is None:
        return "—"
    if wan and abs(n) >= 10000:
        v = n / 10000
        return (f"{int(v):,}" if float(v).is_integer() else f"{round(v, 1):,}") + " 萬"
    if abs(n) >= 10000:
        return f"{int(n):,}" if float(n).is_integer() else f"{round(n, 2):,}"
    return _fmt(n)


def _outliers(nums: list[float], median: float) -> list[float]:
    """Values more than a quarter away from the middle value."""
    if not median:
        return []
    return [n for n in nums if abs(n - median) / abs(median) > 0.25]


def run(message: str, conversation_id: str) -> Optional[dict]:
    """Compute the stats locally and return a finished-content envelope, or None
    (so the caller falls back) if no usable numbers are present after all."""
    from app.agent import progress

    summed = arithmetic(message)
    if summed is not None:
        from app.agent import persona

        shown, answer, exact = summed
        return {"status": progress.DONE,
                "friendly_message": persona.current_address_prefix()
                + f"{shown} {'=' if exact else '≈'} {answer}",
                "steps": [], "confirmation": None, "context_update": {},
                "metrics": {"llm_rounds": 0, "tool_calls": 0},
                "meta": {"reason": "local_calculation", "tool_loop": False,
                         "calculation": {"expression": shown, "result": answer}}}

    # The DATA of the sentence: 「這 3 個」 is how many there are, not one of them.
    sample = da.sample_numbers(message or "")
    nums = sample["values"]
    if len(nums) < _MIN_NUMBERS:
        return None
    a = da.analyze(nums)
    total = round(sum(nums), 2)
    stats = {"count": a["count"], "sum": total, "mean": a["mean"],
             "median": a["median"], "min": a["min"], "max": a["max"]}
    from app.agent import persona

    # Only when every number was said in 萬: 「35、42、50.5萬」 mixes units.
    wan = len(_SAID_IN_WAN_RE.findall(message or "")) >= len(nums)
    if _asks_only_for_the_sum(message):
        # 「幫我把 1200、850、2300 加起來」 wants one number, not a table of statistics.
        shown = " + ".join(_say(n, wan) for n in nums[:12]) + (" + …" if len(nums) > 12 else "")
        friendly = persona.current_address_prefix() + f"總共 {_say(total, wan)}（{shown}）。"
    else:
        friendly = (
            persona.current_address_prefix()
            + f"這 {a['count']} 筆平均 {_say(a['mean'], wan)}，中位數 {_say(a['median'], wan)}；"
            f"最低 {_say(a['min'], wan)}、最高 {_say(a['max'], wan)}，總和 {_say(total, wan)}。"
        )
        if _ASKS_OUTLIER_RE.search(message or ""):
            odd = _outliers(nums, a["median"])
            stats["outliers"] = odd
            if odd:
                friendly += ("比較偏離的是 " + "、".join(_say(n, wan) for n in odd)
                             + f"（跟中位數差超過四分之一），其他都落在 {_say(a['median'], wan)}附近。")
            else:
                friendly += f"沒有特別偏離的，每一筆跟中位數 {_say(a['median'], wan)} 都差不到四分之一。"
    stated = sample.get("stated_count")
    if stated and stated != a["count"]:
        friendly += f"（你說有 {stated} 筆，我在訊息裡讀到的是 {a['count']} 筆，上面是照這 {a['count']} 筆算的。）"
        stats["stated_count"] = stated
    return {
        "status": progress.DONE,
        "friendly_message": friendly,
        "steps": [],
        "confirmation": None,
        "context_update": {},
        "metrics": {"llm_rounds": 0, "tool_calls": 0},
        "meta": {"reason": "local_calculation", "tool_loop": False, "calculation": stats},
    }



# --- a plain sum said in words -------------------------------------------------------
# 「1200乘以12再扣掉3000是多少」 took two model rounds and 5 s (2026-10-22) for what is
# one line of arithmetic. Only a sentence that is NOTHING BUT numbers and operators once
# the ask around it is taken off: any other word left over, a Chinese numeral, 萬, a date
# or a phone number goes to the model. The answer shows how the sum was read.
_ARITH_HEAD_RE = re.compile(r"^(?:請|麻煩|幫我|小言)*\s*(?:幫我)?(?:算一下|算算|計算一下|計算|算)?\s*[：:]?\s*")
_ARITH_TAIL_RE = re.compile(r"\s*(?:的)?(?:答案|結果)?\s*(?:是|等於|=|＝)?\s*(?:多少|幾)?\s*(?:錢|元)?\s*"
                            r"(?:呢|啊|呀)?\s*[？?。!！]*\s*$")
_ARITH_WORDS = (("乘以", "*"), ("乘上", "*"), ("乘", "*"), ("×", "*"), ("＊", "*"), ("x", "*"), ("X", "*"),
                ("除以", "/"), ("除", "/"), ("÷", "/"), ("／", "/"),
                ("加上", "+"), ("加", "+"), ("＋", "+"),
                ("減掉", "-"), ("減去", "-"), ("扣掉", "-"), ("扣除", "-"), ("扣", "-"), ("減", "-"),
                ("－", "-"), ("−", "-"), ("（", "("), ("）", ")"), ("再", ""), ("然後", ""))
_ARITH_SAID_RE = re.compile(r"乘|除|加|減|扣|[×÷＋+*]")
_ARITH_ASKED_RE = re.compile(r"多少|等於|[=＝]|算|幾")
_DATE_OR_PHONE_RE = re.compile(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{2,4}-\d{3,4}-\d{3,4}")
_ARITH_ONLY_RE = re.compile(r"^[\d.+\-*/() ]+$")
_SHOWN_OP = {"*": " × ", "/": " ÷ ", "+": " + ", "-": " − "}


# 「3600 的百分之十五是多少」「3600 的 15%」「1200 打八折」 went to the model (3.4 s live,
# 2026-11-07); they are a sum like any other.
_PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:元|塊)?\s*的\s*(?:百分之\s*([0-9.]+|[零一二兩三四五六七八九十百]+)"
                         r"|([0-9.]+)\s*(?:%|趴|percent))")
_DISCOUNT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:元|塊)?\s*打\s*([0-9]{1,2}|[一二三四五六七八九]{1,2})\s*折")
_ZH_DIGIT = {c: str(i) for i, c in enumerate("零一二三四五六七八九")}


def _pct_said(said: str) -> str:
    from app.agent import zh_numbers

    if re.fullmatch(r"[0-9.]+", said or ""):
        return said
    n = zh_numbers.to_int((said or "").replace("兩", "二"))
    return str(n) if n is not None else said


def _off(said: str) -> str:
    said = "".join(_ZH_DIGIT.get(c, c) for c in said)
    return f"*{said}/{100 if len(said) == 2 else 10}"


def _percent_and_discount(text: str) -> str:
    from app.agent import zh_numbers

    def pct(m: re.Match) -> str:
        said = m.group(2) or m.group(3) or ""
        if not re.fullmatch(r"[0-9.]+", said):
            try:
                said = str(zh_numbers.to_int(said.replace("兩", "二")))
            except Exception:  # noqa: BLE001 - not a number: the sentence stays as it was
                return m.group(0)
        return f"{m.group(1)}*{said}/100"

    def off(m: re.Match) -> str:
        said = "".join(_ZH_DIGIT.get(c, c) for c in m.group(2))
        return f"{m.group(1)}*{said}/{100 if len(said) == 2 else 10}"

    return _DISCOUNT_RE.sub(off, _PERCENT_RE.sub(pct, text))


# Amounts as people say them: 「一萬二加三千」, 「3.5萬乘以12」, 「兩千五乘以四」, 「8萬5千」, 「三加五
# 乘二」 all went to the model (2026-11-09) - slower, and a sum is exactly what it can slip on.
_ZH_VALUE = {"零": 0, "〇": 0, "一": 1, "二": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7,
             "八": 8, "九": 9}
_SMALL_UNITS = {"十": 10, "百": 100, "千": 1000}
_BIG_UNITS = {"萬": 10_000, "億": 100_000_000}
_AMOUNT_RUN_RE = re.compile(r"[0-9.零〇一二兩三四五六七八九十百千萬億]+")


def _amount_value(run: str):
    """The value of 「一萬二」「1萬2千」「3.5萬」「兩千五」「一百二十」, or None."""
    from decimal import Decimal, InvalidOperation

    total = section = Decimal(0)
    number: Optional[Decimal] = None
    last_unit = 0
    zero_gap = False
    one_digit = False                           # the number in hand was written as ONE digit
    i = 0
    while i < len(run):
        ch = run[i]
        if ch.isdigit() or ch == ".":
            j = i
            while j < len(run) and (run[j].isdigit() or run[j] == "."):
                j += 1
            try:
                number = Decimal(run[i:j])
            except InvalidOperation:
                return None
            one_digit = len(run[i:j].rstrip(".")) == 1     # 「3萬5.」: the full stop is the sentence's
            i = j
            continue
        if ch in ("零", "〇"):
            zero_gap = True                     # 「一千零五」: a place skipped, the 五 is five
            i += 1
            continue
        if ch in _ZH_VALUE:
            if i and run[i - 1] in _ZH_VALUE and run[i - 1] not in ("零", "〇"):
                return None                     # 「九五」「一二三」: digits read out, not an amount
            number = Decimal(_ZH_VALUE[ch])
            one_digit = True
        elif ch in _SMALL_UNITS:
            section += (number if number is not None else Decimal(1)) * _SMALL_UNITS[ch]
            number, last_unit = None, _SMALL_UNITS[ch]
        elif ch in _BIG_UNITS:
            total += (section + (number or 0)) * _BIG_UNITS[ch]
            section, number, last_unit = Decimal(0), None, _BIG_UNITS[ch]
        else:
            return None
        i += 1
    if number is not None:
        # 「一萬二」 is 12,000 and 「兩千五」 2,500: one digit after a unit is the next place down.
        # Typed with figures too: 「3萬5」 is 35,000 - it was read 30,005 and 「3萬5打9折」
        # answered 27,004.5 (accuracy benchmark, 2026-11-13). 「3萬500」 stays 30,500.
        if (last_unit and not zero_gap and one_digit and number < 10
                and number == number.to_integral_value()):
            number *= Decimal(last_unit) / 10
        section += number
    return total + section


def _amounts_to_digits(text: str) -> str:
    """Every spoken amount in a sum as digits; runs of plain digits are left as they are."""
    def swap(m: re.Match) -> str:
        run = m.group(0)
        if re.fullmatch(r"[0-9.]+", run):
            return run
        value = _amount_value(run)
        if value is None:
            return run
        value = value.normalize()
        return format(value, "f")

    text = re.sub(r"(?<=[0-9零一二兩三四五六七八九十百千萬億])\s*(?:塊錢|元|塊)", "", text)
    return _AMOUNT_RUN_RE.sub(swap, text)


_POWER_RE = re.compile(r"(\d+(?:\.\d+)?|\([^()]*\))\s*的\s*(?:(平方)|(立方)|(\d{1,2})\s*次方)")
_ROOT_RE = re.compile(r"(?:根號|開根號|√)\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:的)?\s*(?:開根號|平方根)")
_CHAINED_DISCOUNT_RE = re.compile(r"(?<=[\d)])\s*(?:再)?\s*打\s*([0-9]{1,2}|[一二三四五六七八九]{1,2})\s*折")
_PERCENT_FIRST_RE = re.compile(r"(?:百分之\s*([0-9.]+|[零一二兩三四五六七八九十百]+)|([0-9.]+)\s*(?:%|趴))\s*的\s*(\d[0-9.]*[0-9零一二兩三四五六七八九十百千萬億]*)")


def _powers_and_roots(text: str) -> str:
    def power(m: re.Match) -> str:
        exp = "2" if m.group(2) else "3" if m.group(3) else m.group(4)
        return f"{m.group(1)}**{exp}"

    text = _POWER_RE.sub(power, text)
    return _ROOT_RE.sub(lambda m: f"{m.group(1) or m.group(2)}**0.5", text)


def arithmetic(message: str) -> Optional[tuple[str, str, bool]]:
    """(the sum as read, the answer, exact?) for a sentence that is only a sum, else None.
    Not exact = rounded to four decimals (100 ÷ 3), said with 「≈」."""
    import ast
    import unicodedata
    from decimal import Decimal, DivisionByZero, InvalidOperation

    text = unicodedata.normalize("NFKC", str(message or "")).strip()
    if not text or len(text) > 60 or _DATE_OR_PHONE_RE.search(text):
        return None
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text)
    # Percent and discount words first: 百分之 / 九五折 hold numerals that are not amounts.
    # The amount is read whole first: 「百分之十的3萬」 took the 3 and left the 萬 on the 100
    # (3 × 10 ÷ 1,000,000 ≈ 0, said as the answer).
    text = _PERCENT_FIRST_RE.sub(
        lambda m: f"{_amounts_to_digits(m.group(3))}*{_pct_said(m.group(1) or m.group(2))}/100", text)
    text = _percent_and_discount(text)
    text = _CHAINED_DISCOUNT_RE.sub(lambda m: _off(m.group(1)), text)
    asked = bool(_ARITH_SAID_RE.search(text) or _ARITH_ASKED_RE.search(text)
                 or _POWER_RE.search(_amounts_to_digits(text)) or _ROOT_RE.search(text))
    if not asked:
        return None
    body = _ARITH_TAIL_RE.sub("", _ARITH_HEAD_RE.sub("", text, count=1), count=1)
    for word, op in _ARITH_WORDS:
        body = body.replace(word, op)
    body = _powers_and_roots(_amounts_to_digits(body))
    body = body.replace("，", "").replace(",", "").strip()
    if not body or not _ARITH_ONLY_RE.match(body) or not re.search(r"[\d)]\s*(?:[+\-*/]|\*\*)\s*[\d(]", body):
        return None
    try:
        tree = ast.parse(body, mode="eval")
    except SyntaxError:
        return None

    def value(node):
        if isinstance(node, ast.Expression):
            return value(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return Decimal(str(node.value))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -value(node.operand)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
            base, exp = value(node.left), value(node.right)
            if abs(exp) > 12 or (base < 0 and exp != exp.to_integral_value()):
                raise ValueError("not a sum")          # no huge or imaginary numbers
            return base ** exp
        if isinstance(node, ast.BinOp) and type(node.op) in (ast.Add, ast.Sub, ast.Mult, ast.Div):
            a, b = value(node.left), value(node.right)
            return {ast.Add: a + b, ast.Sub: a - b, ast.Mult: a * b}.get(type(node.op)) \
                if not isinstance(node.op, ast.Div) else a / b
        raise ValueError("not a sum")

    try:
        result = value(tree)
    except (ValueError, DivisionByZero, InvalidOperation, ZeroDivisionError):
        return None
    shown = re.sub(r"\d+(?:\.\d+)?", lambda m: _grouped(Decimal(m.group(0))), body.replace(" ", ""))
    shown = shown.replace("**0.5", " 開根號").replace("**", "^")
    for op, sign in _SHOWN_OP.items():
        shown = shown.replace(op, sign)
    return shown, _grouped(result), result == result.quantize(Decimal("0.0001"))


def _grouped(n) -> str:
    """1234567.5 -> 1,234,567.5; a whole number has no decimals, others at most four."""
    from decimal import Decimal

    n = Decimal(n).quantize(Decimal("0.0001")).normalize()
    whole = n == n.to_integral_value()
    return f"{int(n):,}" if whole else f"{n:,.4f}".rstrip("0").rstrip(".")

SKILL = SkillSpec(
    name="calculate",
    intent_description=(
        "使用者給了一串數字,要小言『算總和/平均/中位數/最大最小』這類統計。"
        "在本機計算,不開瀏覽器、不搶電腦、不需金鑰。只算這串數字的彙總統計,"
        "不是一般算式計算機,也不是某行業專屬的稅費試算。"
    ),
    trigger_examples={
        "positive": ["幫我算這幾個的平均:35 42 50 28", "這幾筆的中位數和總和 12,000 8,500 9,300",
                     "算一下平均 3.5 4.2 5.1"],
        "negative": ["幫我寫一篇貼文", "查台北市大安區實價登錄均價", "每天提醒我", "幫我配一張圖"],
    },
    preconditions=Preconditions(custom=_eligible),
    required_tools=("data_analyze",),
    steps=Steps.deterministic(HANDLER),
    output_contract="calculation_result",
    safety=Safety(risk="low", external_side_effect=False),
    priority_hint=60,
    enabled=True,
    kind="tool",
    tier=2,
    intent_key="calculation",
    requested_actions=("calculate",),
)
# Eligibility lives here; execution is this module's `run` (self-contained, local).
# The router calls it on a tier-2 gate. Registered by registry.ensure_loaded().
