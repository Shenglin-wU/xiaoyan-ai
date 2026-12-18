"""Target-specific evidence (M10-B, 2026-11-24).

M10-A's independent run asked 「幫我確認一下黃志明的健康檢查報告有沒有上傳」 on a page that also
listed 黃志銘 and 黃智明, and the answer was read from the WHOLE screen. Any status anywhere
could have answered it - another person's included. A status is evidence only for the record
it belongs to.

So:
  1. the subject: what the task names that is on the screen - a quoted / bracketed span, or a
     text of the screen that the task contains word for word (a name followed by a bracketed
     role counts by its exact name). Of several such texts the most specific one is the
     subject: the one that matches the fewest records (「黃志明」 beats 「健康檢查報告」, which
     every row shows).
  2. its record: the subject's own row (everything at the same height) together with the
     smallest container around it (a card, a list item) that holds no other record.
  3. statuses are read ONLY from that record.

States:
  bound          one record of the subject: its statuses are the evidence
  single_record  the task names nothing on the screen and the screen shows one record only:
                 the whole screen is that record
  ambiguous      the subject matches several records, or the task names none while several
                 records carry statuses - ask which one
  absent         the task names a subject (quoted) that is not on the screen - the result
                 cannot be verified (absence is never proof of failure)
"""

from __future__ import annotations

import re
from typing import Any, Optional

from app.visual_action import status

_BRACKETS_RE = re.compile(r"[「『“\"〈《【]([^」』”\"〉》】]{2,})[」』”\"〉》】]")
_PUNCT_RE = re.compile(r"[\s、，,。.：:；;！!？?「」『』“”\"〈〉《》【】（）()\-—_/|｜]+")
_CONTAINERS = ("listitem", "group", "row", "dataitem", "article", "region", "treeitem", "table", "pane")
RECORD_MAX_H = 320                       # a card or a row, not the whole list
# Controls act ON a record; they are never the record a task is about (M10-C, S02: a row's
# 「寄出」 button, named in 「…寄出去了沒」, was taken for a second record).
CONTROL_ROLES = ("button", "link", "menuitem", "tabitem", "splitbutton", "checkbox", "radio", "image",
                 "combobox", "edit", "hyperlink")


def norm(s: str) -> str:
    return _PUNCT_RE.sub("", str(s or "")).lower()


def _box(e: dict):
    b = e.get("bounds")
    return b if isinstance(b, (list, tuple)) and len(b) == 4 and b[3] > b[1] else None


def _mid(b) -> float:
    return (b[1] + b[3]) / 2


def _inside(inner, outer, pad: int = 2) -> bool:
    return outer[0] - pad <= inner[0] and outer[1] - pad <= inner[1] and inner[2] <= outer[2] + pad \
        and inner[3] <= outer[3] + pad


def quoted(task: str) -> list[str]:
    return [m.group(1).strip() for m in _BRACKETS_RE.finditer(str(task or "")) if m.group(1).strip()]


def _base(name: str) -> str:
    from app.social import recognize

    return recognize.split_role(name)[0]


def _record_of(anchor: dict, els: list[dict]) -> list[dict]:
    """The anchor's own record: its row band, plus the smallest container around it."""
    a = _box(anchor)
    if not a:
        return [anchor]
    band = [e for e in els if _box(e) and a[1] - 2 <= _mid(_box(e)) <= a[3] + 2 and e is not anchor
            and (_box(e)[3] - _box(e)[1]) <= max(80, 3 * (a[3] - a[1]))]
    cont = [e for e in els if e is not anchor and e.get("role") in _CONTAINERS and _box(e) and _inside(a, _box(e))
            and (_box(e)[3] - _box(e)[1]) <= RECORD_MAX_H]
    cont.sort(key=lambda e: (_box(e)[2] - _box(e)[0]) * (_box(e)[3] - _box(e)[1]))
    inside = [e for e in els if cont and _box(e) and _inside(_box(e), _box(cont[0]))] if cont else []
    return [anchor] + band + inside


def _statuses_of(record: list[dict]) -> dict[str, list[str]]:
    lines = []
    for e in record:
        for t in (e.get("name"), e.get("value") if isinstance(e.get("value"), str) else None):
            if t and str(t).strip():
                lines.append(str(t))
    return status.on_screen(dict.fromkeys(lines))


_ROW_ROLES = ("listitem", "dataitem", "row", "treeitem")


def _in_a_row(e: dict, els: list[dict]) -> bool:
    """Is this element part of a repeated row structure (a list item, a table row or cell)?
    Status lines scattered over ONE form (a step label, a notice, an attachment) are not."""
    if e.get("role") in _ROW_ROLES:
        return True
    b = _box(e)
    return any(o.get("role") in _ROW_ROLES and _box(o) and _inside(b, _box(o)) for o in els if o is not e)


def _status_records(els: list[dict]) -> list[list[dict]]:
    """Records on the screen that carry a status of their own: distinct rows of a list or a
    table. A single form's status lines at different heights are one record."""
    seen, out = set(), []
    for e in els:
        if _box(e) and status.says(str(e.get("name") or "")) - {status.COMPLETED} and _in_a_row(e, els):
            key = round(_mid(_box(e)) / 12)
            if key not in seen:
                seen.add(key)
                out.append(_record_of(e, els))
    return out


def _union(record: list[dict]) -> Optional[list[int]]:
    boxes = [_box(e) for e in record if _box(e)]
    if not boxes:
        return None
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


def in_record(e: dict, record_box) -> bool:
    """Does this element (a control) lie within the bound record's extent?"""
    b = _box(e)
    return bool(b and record_box) and _inside(b, record_box, pad=4)


def in_a_row(e: dict, els: list[dict]) -> bool:
    return _in_a_row(e, els)


# The exact record a consequential act is bound to lives in records.py (M10-D).


def bind(task: str, els: list[dict], controls: tuple = ()) -> dict[str, Any]:
    """{'state', 'subject', 'statuses', 'record_texts', 'record_box', 'candidates'} for one task
    on one screen. `controls`: names the task asks to press - arguments, not records."""
    t = norm(task)
    not_records = {norm(c) for c in controls if c}
    named = [q for q in quoted(task) if norm(q) not in not_records]
    hits: dict[str, list[dict]] = {}
    for e in els:
        name = str(e.get("name") or "").strip()
        if not name or not _box(e) or e.get("role") in CONTROL_ROLES:
            continue
        for cand in {name, _base(name)}:
            n = norm(cand)
            if len(n) >= 2 and n in t:
                hits.setdefault(n, []).append(e)
    # A quoted subject must be on the screen as itself (or inside a text that shows it).
    for q in named:
        qn = norm(q)
        if qn and qn not in hits:
            inside = [e for e in els if _box(e) and qn in norm(e.get("name") or "")
                      and e.get("role") not in CONTROL_ROLES]
            if inside:
                hits[qn] = inside
    status_records = _status_records(els)
    if not hits:
        if named:
            return {"state": "absent", "subject": named[0], "statuses": {}, "record_texts": [], "candidates": []}
        if len(status_records) <= 1:
            return {"state": "single_record", "subject": "", "statuses": None, "record_texts": [], "candidates": []}
        return {"state": "ambiguous", "subject": "", "statuses": {}, "record_texts": [],
                "candidates": [len(status_records)]}

    def records_of(elems):
        keys, recs = set(), []
        for e in elems:
            r = _record_of(e, els)
            k = round(_mid(_box(e)) / 12)
            if k not in keys:
                keys.add(k)
                recs.append(r)
        return recs
    # The most specific subject: the one in the fewest records (more than none); a longer
    # text wins a tie (「黃志明」 over 「志明」).
    ranked = sorted(((len(records_of(v)), -len(k), k) for k, v in hits.items()), key=lambda x: (x[0], x[1]))
    count, _, subject = ranked[0]
    recs = records_of(hits[subject])
    # Several equally specific subjects in different records (the task names two people).
    # A rival is another text naming a DIFFERENT record: a text inside the subject's own record
    # (its department, its date) is part of that record, not a second one.
    own = {id(e) for e in recs[0]}
    rivals = [k for c, _, k in ranked if c == count and k != subject and not (k in subject or subject in k)
              and not all(id(e) in own for e in hits[k])]
    if count > 1 or (rivals and count == 1):
        return {"state": "ambiguous", "subject": subject, "statuses": {}, "record_texts": [],
                "candidates": [subject] + rivals[:3]}
    record = recs[0]
    st = _statuses_of(record)
    if not st and len(status_records) <= 1:
        # The subject is the page's one record (a heading over a single form): its statuses
        # may sit anywhere on that page.
        return {"state": "single_record", "subject": subject, "statuses": None, "record_texts": [],
                "record_box": _union(record), "candidates": [subject]}
    return {"state": "bound", "subject": subject, "statuses": st,
            "record_texts": [str(e.get("name") or "")[:40] for e in record][:12], "record_box": _union(record),
            "candidates": [subject]}
