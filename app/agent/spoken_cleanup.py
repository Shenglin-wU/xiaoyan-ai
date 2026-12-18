"""A sentence with the speaker's own correction applied.

People change their mind mid-sentence. The model reads through that; the fixed routes do
not. Probed 2026-11-12: 「明天下午三點，不對，四點提醒我開會」 went to the reminder route as
it stood, and 「…提醒我開會，啊不是，是後天」 was a reminder NAMED 「開會，啊不是，是」.
(Idea after the open-source dictation tool Umless, Apache-2.0: rules first, and a guard
that the result holds nothing the speaker did not say. None of its code is used.)
Hesitation sounds (嗯 / 呃 / 那個…) are taken out before this, by `spoken_fillers` - the
one copy of that job.

By rule, no model - and only where the place is certain (a review before 0.1.92 found
the first version booking wrong reminders: 「提醒我下週三開會，不對，下週五」 became
「提醒我下週五」, 「六點去接小孩，不對，六點半」 lost the errand, 「三月五號…，不對，六號」
lost the month):
- **A correction the speaker made** - a clause that is only 不對 / 不是 / 啊不是 / 說錯了 /
  更正 / 我是說, with words of this sentence before it.
- **A time, a day or an amount** (first): what follows starts with a day, a clock, a part
  of the day or an amount, and each of those was said before - the old one is replaced
  WHERE IT STOOD and everything else stays (「下週三開會…下週五」 keeps 開會; 「下午三點…四點」
  stays the afternoon; 「三月五號…六號」 stays March; 「今天晚上九點…明天早上九點」 changes
  both). Words after it are kept only when nothing stood after the old one, or they say
  again what stood there.
  Only when ONE such word was said before (「明天…週五的簡報，不對，後天」 and
  「三加五，不對，四加五」 are not placed), the result is a time anyone means, and nothing
  after the correcting clause goes on correcting. A bare number is placed only in digits.
- **Starting over**: what follows begins with two or more characters already said
  (「打開 Excel，啊不對，打開 Word」), is at least as long as what it throws away, and
  ends the sentence. One repeated verb (「…給陳小姐，不對，給李小姐」) is not enough.
- A result that changes nothing (「先不要寄，不對，寄」) is not a placement.
- **The guard**: the result may only hold characters that were said, and no more of any
  than were said. A result that fails it is thrown away and the sentence is left as it
  came.
- What follows a colon, stands in quotes or runs over several lines is material (a line to
  translate, a message to send, a pasted post), not the speaker talking to 小言: such a
  sentence is left alone.
- 「不對，我是說高雄」 - nothing of this sentence before the mark - answers what 小言 said
  last. It is not a slip and is not touched (lessons / interrupts read it).

A correction the rules cannot place is NOT guessed: `has_open_correction` says so, and no
fixed route may answer such a sentence (claim_gate) - the model reads it whole.
"""
from __future__ import annotations

import re
from collections import Counter

_SEP = "，,、；;。.!！?？…~～"
# A comma or a point between two digits is part of the number (3,000 / 3.5), not a pause.
_SPLIT_RE = re.compile(r"((?:[，、；;。!！?？…~～]|(?<!\d)[,.]|[,.](?!\d))+)")
# What may stand before a mark without being 「words of this sentence」.
_NOT_WORDS = frozenset({"那個", "這個", "就是", "欸", "誒", "啊", "喔", "哦", "嗯", "呃", "好", "對"})

# A clause that only says 「that was wrong」. 是 after it belongs to the correction
# (「不是，是後天」). 「應該是」 is not one: 「我覺得應該是四點」 is an opinion.
_MARK = r"(?:啊|喔|欸|哦|哎呀?)?(?:不對|不是|說錯了?|講錯了?|更正|錯了|我是說|我的意思是)(?:啦|喔|啊|欸)?"
_MARK_CLAUSE_RE = re.compile(r"^" + _MARK + r"$")
# ...or begins the clause that corrects (「，不對是四點」): only the unmistakable ones
# (「不對勁」, 「不對吧」 are words of their own).
_MARK_LEAD_RE = re.compile(r"^(?:啊|喔|欸|哦)?(?:不對(?![勁稱等盤味頭吧嗎的])|啊不是|說錯了?|講錯了?|更正|我是說|我的意思是)"
                           r"(?:啦|喔|啊)?(?=.)")
# Said with no pause at all (「三點不對四點」), between two times or days. 「不是」 is not
# read this way: 「是三點不是四點」 KEEPS three.
_INLINE_MARK_RE = re.compile(r"\s*(?:啊)?(?:不對|說錯了?|講錯了?|我是說)\s*是?\s*")
_SPACED_MARK_RE = re.compile(r"\s+(" + _MARK + r")\s+")
# A colon that is not a clock (3:30), a quotation, several lines: what is there is material.
_MATERIAL_RE = re.compile(r"[：「」『』“”\"\n]|(?<!\d):|:(?!\d)")

_DIGITS = r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
_NUM = r"(?:" + _DIGITS + r"|[零一二兩三四五六七八九十百千萬半]+)"
_DIGITS_RE = re.compile(_DIGITS + r"$")
# The hours each part of the day can hold (on a 12-hour face): 「晚上三點」 is not a time
# anyone means, so 「下午三點，不對，晚上」 is not placed.
_PERIOD_HOURS = {
    "凌晨": {12, 1, 2, 3, 4, 5}, "半夜": {11, 12, 1, 2, 3}, "清晨": {4, 5, 6, 7}, "一早": {5, 6, 7, 8, 9},
    "早上": {5, 6, 7, 8, 9, 10, 11}, "上午": {6, 7, 8, 9, 10, 11, 12}, "中午": {11, 12, 1},
    "下午": {12, 1, 2, 3, 4, 5, 6}, "傍晚": {4, 5, 6, 7}, "晚上": {5, 6, 7, 8, 9, 10, 11, 12},
}
_PERIOD = r"(?:凌晨|清晨|一早|早上|上午|中午|下午|傍晚|晚上|半夜)"
_PERIOD_RE = re.compile(_PERIOD)
_CLOCK_RE = re.compile(r"(" + _PERIOD + r")?\s*(" + _NUM + r"\s*點(?:半|\s*" + _NUM + r"\s*分)?|\d{1,2}[:：]\d{2})")
_MONTH = r"(?:\d{1,2}|[一二三四五六七八九十]+)\s*月\s*"
_DAY_RE = re.compile(r"大後天|後天|明天|今天|昨天|前天|(?:下下|下|這|本|上)?(?:週|周|星期|禮拜)[一二三四五六日天]|"
                     r"(" + _MONTH + r")?(?:\d{1,2}|[一二三四五六七八九十]+)\s*[日號]")
_AMOUNT_RE = re.compile(r"(" + _NUM + r")\s*(個人|個|位|張|份|支|台|間|元|塊|萬|億|%|趴|公斤|公里|分鐘|小時|秒|天|次|人|歲|折|倍)?")
# 「早一點」「快一點」「大一點」: a degree, not one o'clock.
_DEGREE_BEFORE = frozenset("早晚快慢多少大小高低長短好差有遠近輕重亮暗再")
# One-character anchors: a verb said again is where the speaker starts over.
_ANCHOR_VERBS = frozenset("播開查寄傳找買訂算寫給到去改換裝關刪存約")
_MAX_ANCHOR = 6
_MIN_ANCHOR = 2
_UNIT_RE = re.compile(r"[A-Za-z0-9]+|[^A-Za-z0-9]")
_MAX_ROUNDS = 3


def _with_pauses(text: str) -> str:
    """The sentence with a pause put around a mark that was said without one - between
    spaces (「打開 Excel 不對 打開 Word」) or straight between two times / days
    (「三點不對四點」)."""
    out = _SPACED_MARK_RE.sub(lambda m: "，" + m.group(1) + "，", text or "")
    for m in _INLINE_MARK_RE.finditer(out):
        left, right = out[:m.start()], out[m.end():]
        if not left or not right or left[-1] in _SEP or right[0] in _SEP:
            continue
        for pattern in (_DAY_RE, _CLOCK_RE):
            ends = any(old.end() == len(left) and old.group(0).strip() for old in pattern.finditer(left))
            starts = pattern.match(right)
            if ends and starts and starts.group(0).strip():
                return left + "，不對，" + right
    return out


def _clauses(text: str) -> list[list[str]]:
    """[[words, separator-after], …] - split at punctuation only (a space inside 「明天 3 點」
    is not a pause); separators are kept so the sentence can be put back."""
    pieces = _SPLIT_RE.split(_with_pauses(text))
    parts: list[list[str]] = []
    for i in range(0, len(pieces), 2):
        words = pieces[i].strip()
        sep = pieces[i + 1] if i + 1 < len(pieces) else ""
        if words:
            parts.append([words, sep])
        elif parts:
            parts[-1][1] += sep
    return parts


def _join(parts: list[list[str]]) -> str:
    return "".join(words + sep for words, sep in parts).rstrip(" ，,、；;")


def _bare(text: str) -> str:
    return re.sub(r"[\s" + re.escape(_SEP) + r"]", "", text or "")


def _only_what_was_said(result: str, said: str) -> bool:
    """`result` holds only characters of `said`, and no more of any (spaces and marks aside)."""
    want, have = Counter(_bare(result)), Counter(_bare(said))
    return all(have[ch] >= n for ch, n in want.items())


def _correction_at(parts: list[list[str]]) -> tuple[int, str]:
    """(index of the clause that corrects, its words without the mark), or (-1, "")."""
    for i, (words, _sep) in enumerate(parts):
        # Nothing of this sentence before it (「不對，我是說高雄」): that answers what 小言
        # said last, it does not take back part of this sentence.
        if not any(not _MARK_CLAUSE_RE.match(w) and w not in _NOT_WORDS for w, _ in parts[:i]):
            continue
        if _MARK_CLAUSE_RE.match(words):
            if i + 1 < len(parts):
                return i + 1, re.sub(r"^是(?=.)", "", parts[i + 1][0]).strip()
            return -1, ""
        lead = _MARK_LEAD_RE.match(words)
        if lead:
            return i, re.sub(r"^是(?=.)", "", words[lead.end():].strip()).strip()
    return -1, ""


def _anchored(before: str, after: str) -> str:
    """`after` starts with two or more characters already said and is at least as long as
    what it throws away: the sentence starts over from there. (One repeated verb - 給 / 到 /
    播 - is not enough to know where: 「…到公司開會，不對，到客戶那邊」 lost 開會.)"""
    for size in range(min(_MAX_ANCHOR, len(after)), _MIN_ANCHOR - 1, -1):
        anchor = after[:size]
        at = before.rfind(anchor)
        if at >= 0 and len(_bare(anchor)) >= _MIN_ANCHOR:
            if _units(after) < _units(before[at:]):
                return ""                            # a short restart would throw the tail away
            return before[:at] + after
    return ""


def _units(text: str) -> int:
    """How much was said: a character each, an English word or a number as one."""
    return len(_UNIT_RE.findall(_bare(text)))


def _days(text: str) -> list:
    return [m for m in _DAY_RE.finditer(text) if m.group(0).strip()]


def _clocks(text: str) -> list:
    """Clock times in `text` (「早一點」 is a degree, not one o'clock)."""
    found = []
    for m in _CLOCK_RE.finditer(text):
        if not m.group(0).strip():
            continue
        hour_at = m.start(2)
        if (m.group(2) in ("一點", "半點") and not m.group(1) and hour_at > 0
                and text[hour_at - 1] in _DEGREE_BEFORE):
            continue
        found.append(m)
    return found


def _hour(clock: str):
    """The hour a clock says, 1-12 (「三點半」 → 3); None when it is not on a 12-hour face."""
    m = re.match(r"\s*(\d{1,2}|[零一二兩三四五六七八九十]+)", clock or "")
    if not m:
        return None
    if m.group(1).isdigit():
        hour = int(m.group(1))
    else:
        from app.agent import zh_numbers

        hour = zh_numbers.to_int(m.group(1))
    return hour if hour is not None and 1 <= hour <= 12 else None


def _fits(period: str, clock: str) -> bool:
    hour = _hour(clock)
    return hour is not None and hour in _PERIOD_HOURS.get(period, ())


def _leading_kinds(after: str) -> tuple[list[tuple[str, "re.Match"]], int]:
    """The run of day / clock / part-of-day words `after` starts with (one of each at
    most), or one amount; and how many characters they take."""
    found: list[tuple[str, re.Match]] = []
    kinds: set[str] = set()
    pos = 0
    while pos < len(after):
        seg = after[pos:]
        hit = None
        for kind, pattern in (("day", _DAY_RE), ("clock", _CLOCK_RE), ("period", _PERIOD_RE)):
            m = pattern.match(seg)
            if m and m.group(0).strip():
                hit = (kind, m)
                break
        if hit is None or hit[0] in kinds or (hit[0] == "period" and "clock" in kinds) \
                or (hit[0] == "clock" and "period" in kinds):
            break
        kinds.add(hit[0])
        found.append(hit)
        pos += hit[1].end()
        pos += len(after[pos:]) - len(after[pos:].lstrip())
    if found:
        return found, pos
    m = _AMOUNT_RE.match(after)
    if m and m.group(0).strip():
        return [("amount", m)], m.end()
    return [], 0


def _amounts(before: str) -> list:
    """Amounts that stand by themselves: not part of a day or a time, not a piece of a
    date or a ratio (12/25, 3:30)."""
    taken = [(m.start(), m.end()) for m in _days(before) + _clocks(before)]
    found = []
    for m in _AMOUNT_RE.finditer(before):
        if not m.group(0).strip() or any(m.start() < e and s < m.end() for s, e in taken):
            continue
        start, end = m.start(1), m.end(1)
        if start and (before[start - 1].isdigit() or before[start - 1] in "/.:：-"):
            continue
        if end < len(before) and before[end] in "/:：-":
            continue
        found.append(m)
    return found


def _swap_for(kind: str, new: "re.Match", before: str):
    """(start, end, words) - the ONE old word of that kind in `before` and what stands
    there instead. None when none was said, or more than one (which of 「明天…週五」 or
    「三點到五點」 is meant is not for a rule), or the result is not a time anyone means."""
    said = new.group(0).strip()
    if kind == "day":
        olds = _days(before)
        if len(olds) != 1:
            return None
        old = olds[0]
        if old.group(1) and not new.group(1) and re.search(r"[日號]$", said):
            said = old.group(1) + said               # 「三月五號，不對，六號」 is still March
        return old.start(), old.end(), said
    if kind == "clock":
        olds = _clocks(before)
        if len(olds) != 1:
            return None
        old = olds[0]
        if not new.group(1) and old.group(1):
            if not _fits(old.group(1), new.group(2)):
                return None                          # 「晚上十一點，不對，一點」: no longer the evening
            said = old.group(1) + said               # 「下午三點，不對，四點」 is still the afternoon
        return old.end() - len(old.group(0).lstrip()), old.end(), said
    if kind == "period":
        olds = list(_PERIOD_RE.finditer(before))
        if len(olds) != 1:
            return None
        old = olds[0]
        clocks = _clocks(before)
        if len(clocks) > 1 or (clocks and not _fits(said, clocks[0].group(2))):
            return None                              # 「下午三點，不對，晚上」: 晚上三點 is not meant
        return old.start(), old.end(), said
    # An amount. With its unit: the one amount of that unit. A bare number in digits: the
    # one number in digits (its unit stays). A bare Chinese numeral is part of too many
    # words (一下 / 一樣 / 百分之) to be placed.
    unit = new.group(2) or ""
    olds = _amounts(before)
    if unit:
        olds = [m for m in olds if (m.group(2) or "") == unit]
        if len(olds) != 1:
            return None
        return olds[0].start(), olds[0].start() + len(olds[0].group(0).rstrip()), said
    if not _DIGITS_RE.match(new.group(1)):
        return None
    olds = [m for m in olds if _DIGITS_RE.match(m.group(1))]
    if len(olds) != 1:
        return None
    return olds[0].start(1), olds[0].end(1), new.group(1)


def _starts_with_a_kind(words: str) -> bool:
    return bool(_leading_kinds(words)[0])


def _same_kind(before: str, after: str) -> tuple[str, bool]:
    """(`before` with each time / day / amount `after` starts with put where the old one
    stood, did `after` start with one). ("", True): it did, and it could not be placed."""
    kinds, used = _leading_kinds(after)
    if not kinds:
        return "", False
    swaps = []
    for kind, new in kinds:
        swap = _swap_for(kind, new, before)
        if swap is None:
            return "", True                          # none said, or more than one: not for a rule
        swaps.append(swap)
    swaps.sort()
    if any(swaps[i][1] > swaps[i + 1][0] for i in range(len(swaps) - 1)):
        return "", True
    if all(before[start:end].strip() == said for start, end, said in swaps):
        # The same day or time said again and then something else (「六點起床，不對，六點
        # 太早了」): the speaker is thinking aloud, not replacing a word.
        return "", True
    tail = before[swaps[-1][1]:]
    rest = after[used:]
    if rest:
        named = {kind for kind, _ in kinds}
        if (("clock" in named or "period" in named) and (_clocks(rest) or _PERIOD_RE.search(rest))) \
                or ("day" in named and _days(rest)):
            return "", True                          # 「四點到六點」: more times follow
        if tail.startswith(rest):
            pass                                     # 「訂明天的票，我是說後天的」: said again
        elif rest.startswith(tail):
            tail = rest                              # nothing stood there, or it is said again and goes on
        else:
            return "", True                          # two different endings: not for a rule
    out, pos = "", 0
    for start, end, said in swaps:
        out += before[pos:start] + said
        pos = end
    return out + tail, True


def _apply_one(text: str) -> tuple[str, bool]:
    """(the sentence with its first correction applied, was there one that could NOT be placed)."""
    parts = _clauses(text)
    at, after = _correction_at(parts)
    if at < 0:
        return text, False
    mark = at - 1 if _MARK_CLAUSE_RE.match(parts[at - 1][0]) else at
    before = _join(parts[:mark])
    if not before or not after:
        return text, True
    tail = parts[at + 1:]
    # What comes after the correcting clause goes on correcting (「…不對，六點太早了，七點」):
    # the whole thought is for the model.
    if any(_starts_with_a_kind(words) for words, _ in tail if not _MARK_CLAUSE_RE.match(words)):
        return text, True
    fixed, a_kind = _same_kind(before, after)
    if not fixed and not a_kind and not tail:
        fixed = _anchored(before, after)
    if not fixed or _bare(fixed) == _bare(before):
        return text, True                            # nothing placed, or nothing changed
    return (fixed + (parts[at][1] if tail else "") + _join(tail)).rstrip(" ，,、；;"), False


def _talks_to_xiaoyan(raw: str) -> bool:
    return bool(raw) and len(raw) <= 400 and not _MATERIAL_RE.search(raw)


def clean(text: str) -> str:
    """The sentence as the speaker meant it: their own corrections applied where a rule can
    place them. Anything else comes back exactly as it was said."""
    raw = (text or "").strip()
    if not _talks_to_xiaoyan(raw):
        return raw
    out = raw
    for _ in range(_MAX_ROUNDS):
        fixed, open_one = _apply_one(out)
        if open_one or fixed == out:
            break
        out = fixed
    if out == raw or not out.strip() or not _only_what_was_said(out, raw):
        return raw                                   # the guard: nothing the speaker did not say
    return out


def has_open_correction(text: str) -> bool:
    """The speaker corrected themselves and no rule here could place it: the sentence is
    for the model to read whole, never for a fixed route to take as it stands."""
    out = (text or "").strip()
    if not _talks_to_xiaoyan(out):
        return False
    for _ in range(_MAX_ROUNDS):
        fixed, open_one = _apply_one(out)
        if open_one:
            return True
        if fixed == out:
            return False
        out = fixed
    return False
