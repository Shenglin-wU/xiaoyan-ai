"""The items a request lists, and which of them the turn has not typed yet.

A Google Form asked for 「社區名子、戶別、參加小朋友姓名、家長姓名、家長電話、備註等」 ended
five times with two or four of them done and a reply that left the rest to the owner,
each time in new words (「接著補上」「建議直接由您接續」「建議您依照規劃的欄位順序直接在畫面上
建立」). Reading the reply's wording never kept up. What was asked for is in the owner's
own sentence, and what was done is in what the turn typed, so the check compares those.
"""

from __future__ import annotations

import re

_SPLIT_RE = re.compile(r"[\s。！？!?；;]+")
_LEAD_RE = re.compile(r"^(?:.*?(?:輸入|填寫|填入|填|包含|包括|要有|需要|欄位有|欄位|有|:|：))")
_TAIL_RE = re.compile(r"(?:等等|等|之類的?|這些|欄位)+$")
_MAX_ITEM = 12
# A sentence said aloud arrives with commas between its clauses, and three clauses are
# not three things to fill in. 「你幫我開個粉專吧，這專業有你，你自己設定，本市專業，名字你自己
# 設定」 and the yes that followed - 「對，我確定，決定建立，可以的」 - were both read as
# lists; the turn typed a page name, so the model was told that 「對」「我確定」「決定建立」
# 「可以的」 had not been filled in yet, spent rounds on it and explained to the owner why
# their words were not contact details (installed log, 2026-11-10). A clause speaks -
# someone does or decides something in it; an item only names something.
_A_CLAUSE_RE = re.compile(
    r"(?:我們?|你們?|妳|您|他們?|她)(?!的)"                    # somebody doing something (「你的名字」 is a name)
    r"|[吧嗎呢啊喔囉啦]$|了$"                                   # how a sentence ends
    r"|可以|確定|決定|自己|幫我|就好|不要|不用|應該|要不要|是不是|怎麼|什麼|為什麼|謝謝|好的?$|^對$|^是$|^嗯$")


def listed_items(message: str) -> list[str]:
    """The longest run of three or more short items joined by 、 (or ，) in the message.
    Clauses of a sentence are not items: a run in which one part (after the first, which
    may carry the request's own words) speaks rather than names is not a list."""
    best: list[str] = []
    for clause in _SPLIT_RE.split(message or ""):
        for sep in ("、", "，", ","):
            parts = [p.strip() for p in clause.split(sep)]
            if len(parts) < 3:
                continue
            parts[0] = _LEAD_RE.sub("", parts[0]) or parts[0]
            if sep == "、":
                # A comma ends a list joined by 、: 「…姓名、電話、參加人數，最後按建立表單」
                # made the third item 「參加人數，最後按建立表單」, which nothing typed could
                # cover - a finished form was sent back twice and its button pressed again
                # (live, 2026-11-12).
                parts[-1] = re.split(r"[，,]", parts[-1])[0].strip()
            parts[-1] = _TAIL_RE.sub("", parts[-1]) or parts[-1]
            parts = [p for p in parts if p]
            if any(_A_CLAUSE_RE.search(p) for p in parts[1:]):
                continue
            if len(parts) >= 3 and all(len(p) <= _MAX_ITEM for p in parts) and len(parts) > len(best):
                best = parts
    return best


def _bigrams(s: str) -> set[str]:
    return {s[i:i + 2] for i in range(len(s) - 1)}


def _covered(item: str, typed: str) -> bool:
    if item in typed:
        return True
    grams = _bigrams(item)
    # 社區名子 typed as 社區名稱 (the model corrects a typo): most of its pairs are there
    return len(grams) >= 2 and len(grams & _bigrams(typed)) * 3 >= len(grams) * 2


# 「類別選房地產經紀人」「城市選楊梅」「名稱「楊梅好宅指南」」: the item names a field AND what goes
# in it. What is provided is the value - 「桃園市楊梅區」 was chosen for 城市選楊梅 and the item
# counted as not done, so a finished form ended 「部分完成」 (live, 2026-11-10).
_FIELD_VALUE_RE = re.compile(r"^.{1,8}?(?:選擇|選|填寫|填入|填|寫|是|為|用|改成|設成|設定為|設為)(.{2,})$")
_QUOTED_RE = re.compile(r"[「『\"“]([^」』\"”]{1,30})[」』\"”]")
# Something to DO, not something to put in: 「然後按建立」「最後送出」.
_AN_ACTION_RE = re.compile(r"^(?:然後|接著|再|最後|之後|完成後|填完後?)*(?:幫我)?"
                           r"(?:按下?|點擊?|點選|送出|提交|儲存|存檔|發布|發佈|關閉|關掉|打開|開啟|截圖|告訴我|跟我說"
                           # Where the result goes and what it is called: 「然後存到桌面」「檔名叫…」.
                           r"|存到|存在|存成|另存|檔名|命名)")


def _value_given(item: str, typed: str) -> bool:
    quoted = _QUOTED_RE.findall(item)
    if quoted:
        return all(q in typed or _covered(q, typed) for q in quoted)
    m = _FIELD_VALUE_RE.match(item)
    return bool(m and (m.group(1) in typed or _covered(m.group(1), typed)))


def missing(items: list[str], typed_texts: list[str]) -> list[str]:
    typed = " ".join(t for t in typed_texts if t)
    out = []
    for i, it in enumerate(items):
        if _covered(it, typed) or _value_given(it, typed) or _AN_ACTION_RE.match(it):
            continue
        # The first item may still carry the request's own words (「幫我買牛奶」): its
        # tail counts. Only the first - 「姓名」 alone would let 家長姓名 pass on 小朋友姓名.
        if i == 0 and any(it[-k:] in typed for k in (4, 3, 2) if len(it) > k):
            continue
        out.append(it)
    return out


def _texts(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [t for v in value for t in _texts(v)]
    if isinstance(value, dict):
        if isinstance(value.get("text"), str):
            return [value["text"]]
        return _texts(value.get("parts") or value.get("content") or [])
    return []


def typed_in(messages: list, typing_tools) -> list[str]:
    """The text of every typing call already made in a saved conversation."""
    import json

    out: list[str] = []

    def walk(v) -> None:
        if isinstance(v, list):
            for x in v:
                walk(x)
            return
        if not isinstance(v, dict):
            return
        fn = v.get("functionCall") or v.get("function") or v
        name = fn.get("name") if isinstance(fn, dict) else None
        if name in typing_tools:
            args = fn.get("args") or fn.get("input") or fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            if isinstance(args, dict) and args.get("text"):
                out.append(str(args["text"]))
            elif isinstance(args, dict) and isinstance(args.get("steps"), list):
                out.extend(str(s["text"]) for s in args["steps"]
                           if isinstance(s, dict) and s.get("do") == "type" and s.get("text"))
            return
        for x in v.values():
            if isinstance(x, (list, dict)):
                walk(x)

    walk(messages or [])
    return out
