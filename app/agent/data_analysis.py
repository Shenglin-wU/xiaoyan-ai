"""Data analysis layer (開發指令 §6) — turn raw collected data into a verified
answer, not just a list of search results.

Generic numeric analysis: parse messy numbers (thousands separators, full-width
digits, units like 萬/億/坪/元/%), drop empties and obvious invalids, compute
count / mean / median / min / max, and group by a caller-supplied key (e.g. by
transaction type for real-estate: 每坪單價 vs 總價). The computation is done HERE
in local Python — the model never hand-calculates. No per-site logic.
"""

from __future__ import annotations

import re
import statistics
from typing import Any, Callable, Iterable, Optional

# full-width digits → ASCII; every minus sign people type → "-"
_FULLWIDTH = {ord("０") + i: ord("0") + i for i in range(10)}
_FULLWIDTH[ord("．")] = ord(".")
_FULLWIDTH[ord("，")] = ord(",")
_FULLWIDTH[ord("－")] = ord("-")      # full-width hyphen-minus
_FULLWIDTH[ord("−")] = ord("-")      # U+2212 minus sign

# multiplier units (Chinese)
_UNITS = (("億", 100_000_000), ("万", 10_000), ("萬", 10_000), ("千", 1_000))
_UNIT_VALUE = {token: mult for token, mult in _UNITS}

# A numeric token: an optional sign, then a thousands-grouped number (1,234 /
# 1,234,567), a plain integer/decimal, or a bare decimal (.5). A lone comma that is
# NOT a thousands group (the list separator in "35,42") splits the two numbers.
#
# The sign was dropped: 「支出 -200」 counted as +200 and a mean of -3%, 5%, -1.5% came
# out 3.17 instead of 0.17. A "-" is a sign only where it cannot be a dash between two
# numbers (2024-05, 35-42): at the start, or after a space, punctuation or a word. 負 in
# front of a number says the same.
_NUMBER_TOKEN = re.compile(
    r"(?P<sign>(?<![0-9A-Za-z.,])-|負)?"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|(?<![0-9])\.\d+)")
# The next part of a compound amount: 1億2000萬, 3萬5千.
_NEXT_PART = re.compile(r"\s*((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(億|萬|万|千)")


def _scan(s: str):
    """(start, end, value) for every number in `s`, compound amounts kept whole.

    「1億2000萬」 is one amount, 120,000,000: the 2000萬 part was dropped by
    parse_number and counted as a second sample by extract_numbers."""
    pos = 0
    while True:
        m = _NUMBER_TOKEN.search(s, pos)
        if not m:
            return
        try:
            value = float(m.group("num").replace(",", ""))
        except ValueError:  # pragma: no cover - the regex guarantees a number
            pos = m.end()
            continue
        end = m.end()
        rest = s[end:]
        stripped = rest.lstrip()
        unit = next((tok for tok, _ in _UNITS if stripped.startswith(tok)), None)
        if unit:
            value *= _UNIT_VALUE[unit]
            end += (len(rest) - len(stripped)) + len(unit)
            last = _UNIT_VALUE[unit]
            while True:
                nxt = _NEXT_PART.match(s, end)
                if not nxt or _UNIT_VALUE[nxt.group(2)] >= last:
                    break
                last = _UNIT_VALUE[nxt.group(2)]
                value += float(nxt.group(1).replace(",", "")) * last
                end = nxt.end()
        if m.group("sign"):
            value = -value
        pos = end
        yield m.start(), end, value


def _prepare(value: Any) -> str:
    return str(value).translate(_FULLWIDTH)


def parse_number(value: Any) -> Optional[float]:
    """Parse one messy value into a float, or None if it has no usable number.

    Handles '1,234.5', '３５.２', '35.2萬', '1.2億', '1億2000萬', '$1,200',
    '12.5%'(→12.5), '-3%'/'−3.2'/'－12'(negative), '.5'(→0.5),
    '約 3,500 元/坪'(→3500). Returns the first numeric token, applying a trailing
    Chinese multiplier unit if present right after it.
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = _prepare(value).strip()
    if not s:
        return None
    for _, _, number in _scan(s):
        return number
    return None


def extract_numbers(text: Any) -> list[float]:
    """Pull EVERY numeric token out of a free-text string into floats.

    Unlike `parse_number` (which reads the first number of ONE value), this scans
    a whole sentence — '35、42 和 50.5萬' → [35.0, 42.0, 505000.0] — applying a
    trailing Chinese multiplier unit (萬/億/千) when it immediately follows a
    number. Thousands separators are preserved ('1,234' → 1234.0); a non-grouping
    comma splits a list ('35,42' → [35.0, 42.0]); a sign is kept ('支出 -200' →
    -200.0) and a compound amount is one number ('1億2000萬' → 120000000.0).
    """
    return [number for _, _, number in _scan(_prepare(text or ""))]


# 「這 3 個」「以下 5 筆」「共 4 項」「3 個數字」: a COUNT of the data, not a datum.
_COUNT_PHRASE = re.compile(
    r"(?:這|這些|以下|下列|下面|底下|共|總共|一共)\s*"
    r"(?P<n>\d{1,3}|[一二兩三四五六七八九十]{1,3})\s*(?:個|筆|項|組|組數字|個數字|個數值|個數)"
    r"|(?P<n2>\d{1,3}|[一二兩三四五六七八九十]{1,3})\s*(?:個|筆|項|組)\s*(?:數字|數值|數據|資料)")
# A colon that introduces the data (not the one inside a clock time like 10:30).
_DATA_COLON = re.compile(r"(?<![0-9])[:：]")


def sample_numbers(text: Any) -> dict[str, Any]:
    """The numbers that are the DATA of 「算這 3 個的平均：35 42 50」, and the count the
    sentence stated, if any: {"values": [...], "stated_count": int | None}.

    extract_numbers takes every number in the sentence, so the 3 of 「這 3 個」 was
    averaged in with the data (4 筆, 平均 32.5 instead of 42.33). When a colon
    introduces the data, only the numbers after it are data; a stated count is never
    a datum wherever it stands.
    """
    from app.agent import zh_numbers

    s = _prepare(text or "")
    count = _COUNT_PHRASE.search(s)
    stated = None
    if count:
        stated = zh_numbers.to_int(count.group("n") or count.group("n2"))
    colon = _DATA_COLON.search(s)
    start = colon.end() if colon else 0
    values = [v for a, _, v in _scan(s)
              if a >= start and not (count and count.start() <= a < count.end())]
    return {"values": values, "stated_count": stated}


def to_numbers(values: Iterable[Any], *, drop_zero: bool = False) -> list[float]:
    """Parse + clean an iterable into valid floats (drops None/NaN; optional 0)."""
    out: list[float] = []
    for v in values or []:
        n = parse_number(v)
        if n is None:
            continue
        if n != n:  # NaN
            continue
        if drop_zero and n == 0:
            continue
        out.append(n)
    return out


def analyze(values: Iterable[Any], *, drop_zero: bool = False) -> dict[str, Any]:
    """Return {count, mean, median, min, max, sample}. count=0 when no valid data."""
    nums = to_numbers(values, drop_zero=drop_zero)
    if not nums:
        return {"count": 0, "mean": None, "median": None, "min": None, "max": None,
                "sample": []}
    return {
        "count": len(nums),
        "sum": round(sum(nums), 2),
        "mean": round(statistics.fmean(nums), 2),
        "median": round(statistics.median(nums), 2),
        "min": round(min(nums), 2),
        "max": round(max(nums), 2),
        "sample": nums[:50],
    }


def group_by(records: Iterable[dict], key: Callable[[dict], Any]) -> dict[Any, list[dict]]:
    groups: dict[Any, list[dict]] = {}
    for rec in records or []:
        groups.setdefault(key(rec), []).append(rec)
    return groups


def grouped_analyze(records: Iterable[dict], *, group_key: Callable[[dict], Any],
                    value_key: Callable[[dict], Any]) -> dict[Any, dict]:
    """Group records, then analyze each group's values. For real estate, group by
    transaction type so 每坪單價 and 總價 are never averaged together (§6)."""
    groups = group_by(records, group_key)
    return {g: analyze([value_key(r) for r in recs]) for g, recs in groups.items()}


def default_average_report(values: Iterable[Any]) -> dict[str, Any]:
    """When the user just says 「均價」 (§6 default): per-unit mean + median +
    sample size, computed locally. The label is generic; the caller attaches the
    real unit and source from the collected evidence."""
    a = analyze(values, drop_zero=True)
    return {
        "primary_metric": "mean",
        "mean": a["mean"],
        "median": a["median"],
        "sample_count": a["count"],
        "min": a["min"],
        "max": a["max"],
        "has_data": a["count"] > 0,
    }

def ratio_series(numerator: Iterable[Any], denominator: Iterable[Any]) -> dict[str, Any]:
    """Element-wise numerator/denominator, plus the usual statistics over the result.

    A derived column is where most real analysis starts — 每坪單價 is 總價 ÷ 坪數 — and
    there was no way to compute one without confirmation: the model reached for
    run_python, which is gated, so the task stopped mid-chain asking permission to do
    arithmetic. This is the same local, unprivileged computation `analyze` already does.

    Pairs are matched by position and a pair is dropped when either side is unparseable
    or the denominator is zero; `pairs` reports how many survived so a partial result is
    never mistaken for a complete one.
    """
    # Pair BEFORE parsing. Cleaning each column on its own removes invalid entries and
    # shifts everything after them up, so a bad value anywhere but the end silently
    # divides the wrong rows: ["bad","200"] over ["2","4"] gave 100 instead of 50. A
    # wrong number that looks right is the worst thing this tool could produce.
    raw_pairs = list(zip(list(numerator), list(denominator)))
    ratios: list[float] = []
    for top_raw, bottom_raw in raw_pairs:
        top, bottom = parse_number(top_raw), parse_number(bottom_raw)
        if top is None or bottom is None or not bottom:
            continue
        ratios.append(top / bottom)
    stats = analyze(ratios)
    return {
        "values": [round(value, 2) for value in ratios],
        "pairs": len(ratios),
        "dropped": max(len(list(numerator)), len(list(denominator))) - len(ratios),
        **stats,
    }

_RANGE_RE = re.compile(
    r"(?:從\s*)?[0-9０-９]+\s*(?:到|至|~|～|-|—)\s*[0-9０-９]+")


def mentions_a_range(text: str) -> bool:
    """True when the numbers describe a RANGE rather than a list of samples.

    「算 1 到 100 的總和」 parsed as the two numbers 1 and 100 and was answered 「總和
    101」 — confidently, and wrong by a factor of fifty. A range names its endpoints,
    not its members, so the aggregate tools must decline it and let the loop answer.

    Shared by the calculate skill and by task_complexity, which mirrors that skill's
    precondition: two copies of this would disagree the first time either changed.
    """
    return bool(_RANGE_RE.search(text or ""))


# ── Arithmetic on one expression ─────────────────────────────────────────────
# The tools above aggregate a LIST of numbers; nothing evaluated a single sum.
# 「1200 元打 85 折是多少」 took five model rounds: the model is told never to do
# arithmetic in its head, so it tried data_analyze four times with 1200*0.85 in
# the values list and then answered anyway. A calculator is what was missing.
_EXPR_CHARS = str.maketrans({"×": "*", "✕": "*", "x": "*", "X": "*", "÷": "/",
                             "＋": "+", "－": "-", "−": "-", "＊": "*", "／": "/",
                             "（": "(", "）": ")", "，": ",", "．": ".", "＾": "**",
                             "^": "**", "％": "%"})
_EXPR_UNIT = re.compile(r"(\d+(?:\.\d+)?)\s*(億|萬|万|千)")
_EXPR_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_EXPR_ALLOWED = re.compile(r"^[0-9.+\-*/() ]+$")
_MAX_EXPONENT = 1000
_MAX_MAGNITUDE = 1e30


def evaluate_expression(expr: Any) -> Optional[float]:
    """The value of one arithmetic expression, or None when it is not one.

    + - * / ** and parentheses over numbers; 1,200 and full-width digits read as
    numbers, 萬/億/千 multiply, 15% is 0.15. Walks the AST itself - never eval - and
    refuses an exponent or a result too large to mean anything, so a pasted
    9**9**9 cannot hang the process."""
    import ast
    import operator

    text = str(expr or "").translate(_FULLWIDTH).translate(_EXPR_CHARS)
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    text = _EXPR_UNIT.sub(lambda m: f"({m.group(1)}*{_UNIT_VALUE[m.group(2)]})", text)
    text = _EXPR_PERCENT.sub(lambda m: f"({m.group(1)}/100)", text)
    text = text.replace("=", "").strip()
    if not text or len(text) > 500 or not _EXPR_ALLOWED.match(text):
        return None
    try:
        tree = ast.parse(text, mode="eval")
    except (SyntaxError, RecursionError, MemoryError, ValueError):
        return None
    binops = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
              ast.Div: operator.truediv, ast.Pow: operator.pow}

    def walk(node):
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) \
                and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            v = walk(node.operand)
            return -v if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.BinOp) and type(node.op) in binops:
            left, right = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Pow) and (abs(right) > _MAX_EXPONENT or abs(left) > _MAX_MAGNITUDE):
                raise ValueError("exponent out of range")
            out = binops[type(node.op)](left, right)
            if isinstance(out, complex) or abs(out) > _MAX_MAGNITUDE:
                raise ValueError("result out of range")
            return out
        raise ValueError("not arithmetic")

    try:
        value = walk(tree)
    except (ValueError, ZeroDivisionError, OverflowError, TypeError, RecursionError):
        return None
    return round(value, 10)
