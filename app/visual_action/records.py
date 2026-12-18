"""Records on a screen and their fields (M10-D, 2026-11-25).

A consequential act is bound to a RECORD, and a record is what the screen's own structure
draws as one thing - never a string that happens to hold a name:

  row        a table row, a list item, a tree item (the innermost one)
  container  an article / group / region that holds no row of its own
  line       on a page with neither: the texts that share one line with each other
  page       the one record of a page that shows no repeated records (a form under its
             heading) - its page-level controls are its own

A record's FIELDS are the whole texts of its own elements (cells, labels, lines). A name
matches a field only as that whole text - a field shown as 「label：value」 also matches by its
value, and a file name also matches without its extension. A display separator never splits
a field: 「名稱｜草稿二」 is one field, which 「名稱」 does not match.

`find` binds a target name plus qualifiers (other fields of the SAME record) and the clues an
instruction names on the screen; `owns` says whether a control belongs to a record; `refind`
looks for the same record after an input, by its identity (its kind of structure, its name
and qualifiers, where it was), so a log line or a toast that names it is never taken for it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from app.visual_action import status

ROW_ROLES = ("row", "listitem", "treeitem")
CONTAINER_ROLES = ("group", "article", "region")
CONTROL_ROLES = ("button", "link", "menuitem", "tabitem", "splitbutton", "checkbox", "radio", "image",
                 "combobox", "edit", "hyperlink")
PRESSABLE = ("button", "link", "menuitem", "tabitem", "image", "splitbutton", "checkbox", "radio")
_PUNCT_RE = re.compile(r"[\s、，,。.：:；;！!？?「」『』“”\"〈〉《》【】（）()\-—_/|｜]+")
_EXT_RE = re.compile(r"\.[A-Za-z][A-Za-z0-9]{0,4}$")
_LABEL_RE = re.compile(r"^[^：:｜|]{1,12}[：:]\s*")
LINE_MAX_H = 80


def norm(s: str) -> str:
    return _PUNCT_RE.sub("", str(s or "")).lower()


def _keep_ext(s: str) -> str:
    """For comparing file names: the extension is kept apart from the name, never dropped -
    「報價單.xlsx」 and 「報價單.pdf」 are different files."""
    return _PUNCT_RE.sub("", str(s or "").replace(".", "·")).lower()


def field_equals(text: str, want: str) -> bool:
    """Does this field show `want` as its whole text? Also by the value after a label, and a
    file name without its extension - never by a part of a field joined by a separator."""
    t = str(text or "").strip()
    if not t or not str(want or "").strip():
        return False
    if _EXT_RE.search(str(want).strip()):
        # A file name asked for WITH its extension matches only that file.
        return _keep_ext(t) == _keep_ext(want) or _keep_ext(_LABEL_RE.sub("", t)) == _keep_ext(want)
    w = norm(want)
    forms = {t, _LABEL_RE.sub("", t).lstrip("#")}
    if _EXT_RE.search(t) and "｜" not in t and "|" not in t:
        forms.add(_EXT_RE.sub("", t))
    return bool(w) and any(norm(f) == w for f in forms if f)


def _box(e: dict):
    b = e.get("bounds")
    return list(b) if isinstance(b, (list, tuple)) and len(b) == 4 and b[3] > b[1] and b[2] > b[0] else None


def _inside(inner, outer, pad: int = 2) -> bool:
    return bool(inner and outer) and outer[0] - pad <= inner[0] and outer[1] - pad <= inner[1] \
        and inner[2] <= outer[2] + pad and inner[3] <= outer[3] + pad


def _mid(b) -> float:
    return (b[1] + b[3]) / 2


def _union(els: list[dict]):
    bs = [_box(e) for e in els if _box(e)]
    if not bs:
        return None
    return [min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)]


def overlap(a, b) -> float:
    if not a or not b:
        return 0.0
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    return (w * h) / max(1, min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])))


def _name(e: dict) -> str:
    return str(e.get("name") or "").strip()


@dataclass
class Record:
    owner: str                               # row / container / line / page
    box: Any
    members: list = field(default_factory=list)
    fields: list = field(default_factory=list)

    def has(self, text: str) -> bool:
        return any(field_equals(f, text) for f in self.fields)

    def has_as_written(self, text: str) -> bool:
        """The name as the field itself shows it (or as a labelled value) - not only once an
        extension was taken off."""
        w = norm(text)
        return any(norm(f) == w or norm(_LABEL_RE.sub("", f).lstrip("#")) == w for f in self.fields)

    def field_like(self, text: str) -> bool:
        """A field that merely HOLDS the text (a look-alike), for saying why nothing matched."""
        w = norm(text)
        return bool(w) and any(w in norm(f) and not field_equals(f, text) for f in self.fields)

    def controls(self) -> list[dict]:
        return [e for e in self.members if e.get("role") in PRESSABLE and _name(e) and e.get("visible", True)]

    def inputs(self) -> list[dict]:
        """Every control of the record, buttons and fields alike (M10-E)."""
        return [e for e in self.members if e.get("role") in CONTROL_ROLES and e.get("visible", True)]

    def status_lines(self) -> list[str]:
        return [f for f in self.fields if status.says(f)]


def _fields(members: list[dict], own: Optional[dict] = None) -> list[str]:
    labels = {_name(e) for e in members if e.get("role") in CONTROL_ROLES}
    out = []
    for e in members:
        n = _name(e)
        if not n or e.get("role") in CONTROL_ROLES or e.get("role") in ROW_ROLES:
            continue
        if n in labels and e.get("role") == "dataitem":
            continue                                   # a cell that only holds a button's label
        out.append(n)
    if not out and own is not None and _name(own):
        out.append(_name(own))                         # a list item shown as one text
    return out


def records(els: list[dict]) -> list[Record]:
    """The records the screen's structure draws (see the module note)."""
    els = [e for e in els if _box(e)]
    rows = [e for e in els if e.get("role") in ROW_ROLES]
    # The innermost rows: a row that holds other rows is the list, not a record.
    rows = [r for r in rows if not any(o is not r and o.get("role") in ROW_ROLES and _inside(_box(o), _box(r))
                                       and _box(o) != _box(r) for o in rows)]
    out: list[Record] = []
    taken: set[int] = set()
    for r in rows:
        members = [e for e in els if e is not r and _inside(_box(e), _box(r))]
        taken |= {id(e) for e in members} | {id(r)}
        f = _fields(members, r)
        if f:
            out.append(Record("row", _box(r), [r] + members, f))
    boxes = [_box(r) for r in rows]
    conts = [c for c in els if c.get("role") in CONTAINER_ROLES and id(c) not in taken
             and not any(_inside(b, _box(c)) for b in boxes)]
    conts = [c for c in conts if not any(o is not c and _inside(_box(o), _box(c)) and _box(o) != _box(c)
                                         for o in conts)]
    for c in conts:
        members = [e for e in els if e is not c and id(e) not in taken and _inside(_box(e), _box(c))]
        taken |= {id(e) for e in members} | {id(c)}
        f = _fields(members)
        if f:
            out.append(Record("container", _box(c), members, f))
    # Lines: texts outside any row or container, grouped by the line they share.
    loose = [e for e in els if id(e) not in taken and e.get("role") not in ("dialog", "toolbar")]
    texts = [e for e in loose if e.get("role") not in CONTROL_ROLES and _name(e)
             and (_box(e)[3] - _box(e)[1]) <= LINE_MAX_H]
    used: set[int] = set()
    for t in sorted(texts, key=lambda e: _box(e)[1]):
        if id(t) in used:
            continue
        b = _box(t)
        line = [e for e in loose if (_box(e)[3] - _box(e)[1]) <= max(LINE_MAX_H, 2 * (b[3] - b[1]))
                and b[1] - 2 <= _mid(_box(e)) <= b[3] + 2]
        used |= {id(e) for e in line}
        f = _fields(line)
        if f:
            out.append(Record("line", _union(line), line, f))
    return out


def _structured(recs: list[Record]) -> bool:
    return any(r.owner in ("row", "container") for r in recs)


def _repeated_on_lines(recs: list[Record], name: str) -> bool:
    """Is a control of this name part of a repeated per-line structure (a 刪除 on every line)?"""
    return sum(1 for r in recs if r.owner == "line" and any(_name(c) == name for c in r.inputs())) >= 1


def owns(rec: Record, control: dict, recs: list[Record]) -> bool:
    """Does this control belong to this record - by the screen's structure, never by being
    near or by a word? A page-level control belongs to a record only when the page shows no
    repeated records (no rows, no containers) and no line carries a control of that name."""
    cb = _box(control)
    if not cb:
        return False
    if rec.owner in ("row", "container"):
        return _inside(cb, rec.box, pad=4)
    if rec.owner == "line" and any(c is control or (_name(c) == _name(control) and _box(c) == cb)
                                   for c in rec.inputs()):
        return True
    on_a_record = any(_inside(cb, r.box, pad=4) for r in recs if r.owner in ("row", "container")) or any(
        r.box and r.box[1] - 2 <= _mid(cb) <= r.box[3] + 2 for r in recs if r.owner == "line")
    return (not _structured(recs) and not on_a_record and not _repeated_on_lines(recs, _name(control))
            and rec.owner == "line")


def clues_in(text: str, recs: list[Record], *, elsewhere: set[str] = frozenset(), labels: set[str] = frozenset()
             ) -> list[str]:
    """The fields of this screen the instruction names whole (its own words, unquoted). The
    longest form only, never a control's label or a name the instruction gives another role."""
    t = norm(text)
    for other in sorted(elsewhere, key=len, reverse=True):
        if other:
            t = t.replace(other, "|")
    found = set()
    for r in recs:
        for f in r.fields:
            forms = {f, _LABEL_RE.sub("", f)}
            if _EXT_RE.search(f) and "｜" not in f and "|" not in f:
                forms.add(_EXT_RE.sub("", f))
            for form in forms:
                n = norm(form)
                if len(n) >= 2 and n in t and n not in labels and n not in elsewhere:
                    found.add(form.strip())
    return sorted(c for c in found if not any(c != o and norm(c) in norm(o) for o in found))


def find(name: str, qualifiers: tuple = (), *, clues: tuple = (), els: list[dict],
         recs: Optional[list[Record]] = None) -> dict[str, Any]:
    """{'state': 'one' | 'none' | 'several' | 'unnamed', 'record', 'count', 'similar', 'clues'}.

    One record must show the name as a whole field AND every qualifier as a field of the same
    record AND every discriminating clue (a field the instruction names that only some records
    have); anything else is none or several - nothing is picked."""
    recs = recs if recs is not None else records(els)
    quals = [q for q in qualifiers if str(q or "").strip()]
    discr = [c for c in clues if 0 < sum(r.has(c) for r in recs) < len(recs)
             and not (name and field_equals(c, name)) and not any(field_equals(c, q) for q in quals)]
    if not name and not quals and not discr:
        return {"state": "unnamed", "record": None, "count": 0, "similar": [], "clues": []}
    cands = [r for r in recs if (not name or r.has(name)) and all(r.has(q) for q in quals)
             and all(r.has(c) for c in discr)]
    similar = sorted({f[:40] for r in recs for f in r.fields if name and r.field_like(name) and norm(name) in norm(f)})
    if len(cands) == 1 and name and not cands[0].has_as_written(name) and similar:
        # Matched only once an extension was taken off (「家長通知」 for 「家長通知.txt」), with a
        # look-alike on the screen (「家長通知_草稿.txt」): an approximate match among look-alikes
        # is a question, never a choice.
        return {"state": "several", "record": None, "count": 1 + len(similar), "similar": similar, "clues": discr,
                "approximate": True}
    if len(cands) == 1:
        return {"state": "one", "record": cands[0], "count": 1, "similar": similar, "clues": discr}
    return {"state": "several" if cands else "none", "record": None, "count": len(cands), "similar": similar,
            "clues": discr}


# Labels that say a field holds who a message goes to (M10-G).
RECIPIENT_LABEL_RE = re.compile(r"^(?:收件人|收件者|收信人|收件信箱|收件地址|寄給|傳給|受文者|to|recipients?)$", re.I)
_LABELLED_RE = re.compile(r"^([^：:｜|]{1,12})[：:]\s*(.+)$")


def labelled_values(rec: Record, recs: list[Record], label_re: re.Pattern) -> list[str]:
    """The values this record shows under a label `label_re` matches: a field written
    「label：value」, or the cell under a table column whose heading is that label (the
    table's first row above it, the same width)."""
    out = []
    for f in rec.fields:
        m = _LABELLED_RE.match(str(f).strip())
        if m and label_re.match(norm(m.group(1))):
            out.append(m.group(2).strip())
    if rec.owner == "row" and rec.box:
        heads = [r for r in recs if r is not rec and r.owner == "row" and r.box and r.box[3] <= rec.box[1] + 2
                 and abs(r.box[0] - rec.box[0]) <= 4 and abs(r.box[2] - rec.box[2]) <= 4]
        if heads:
            head = min(heads, key=lambda r: r.box[1])
            for hc in head.members:
                hb = _box(hc)
                if hb is None or hc.get("role") in ROW_ROLES or not label_re.match(norm(_name(hc))):
                    continue
                for e in rec.members:
                    eb = _box(e)
                    if eb is None or e.get("role") in ROW_ROLES or not (hb[0] - 2 <= (eb[0] + eb[2]) / 2 <= hb[2] + 2):
                        continue
                    v = str(e.get("value") or "") if e.get("role") in ("edit", "combobox") else _name(e)
                    if v.strip():
                        out.append(v.strip())
    return out


def has_outside_label(rec: Record, recs: list[Record], text: str, label_re: re.Pattern) -> bool:
    """Does the record show `text` as a field that is NOT a value under `label_re` (M10-I)?
    A row whose only 「許文彬」 is its 收件人 cell does not name 許文彬 as the record."""
    under = [v for v in labelled_values(rec, recs, label_re) if field_equals(v, text) or same_recipient(v, text)]
    shown = labelled = 0
    for f in rec.fields:
        if not field_equals(f, text):
            continue
        m = _LABELLED_RE.match(str(f).strip())
        if m and label_re.match(norm(m.group(1))):
            labelled += 1                  # 「收件人：許文彬」 is the recipient, said with its label
            continue
        shown += 1
    # Values under a column whose heading is the label (the labelled fields above are counted
    # by labelled_values too). A name shown more times than it stands under that column is
    # shown somewhere else as well.
    return shown > len(under) - labelled


def same_recipient(value: str, want: str) -> bool:
    """「李承恩」 in a recipient field: the whole value, or one whole entry of a list of them
    (「王小明, 李承恩」, 「李承恩 <a@b.tw>」) - never a value that merely holds the name."""
    for part in re.split(r"[,;、，；]", str(value or "")):
        part = re.sub(r"<[^>]*>", "", part).strip().strip("\"'「」")
        if part and (field_equals(part, want) or norm(part) == norm(want)):
            return True
    return False


def recipient_confirmed(want: str, rec: Optional[Record], recs: list[Record], fields: list[dict]) -> Optional[bool]:
    """True: a recipient field (the record's own, or a message's 收件人 field) holds exactly
    `want`. False: recipient fields are there and none holds it. None: nothing on the screen
    says who the message goes to."""
    values = [f["value"] for f in fields or [] if RECIPIENT_LABEL_RE.match(norm(f.get("name") or ""))]
    if rec is not None:
        values += labelled_values(rec, recs, RECIPIENT_LABEL_RE)
    if not values:
        return None
    return any(same_recipient(v, want) for v in values)


def identity(rec: Record, name: str, qualifiers: tuple = (), clues: tuple = ()) -> dict:
    """What identifies this record after an input: its kind of structure, where it was, and the
    fields that named it (statuses may change; these may not)."""
    return {"owner": rec.owner, "box": rec.box, "name": name, "qualifiers": list(qualifiers), "clues": list(clues),
            "fields": list(rec.fields)}


def refind(ident: dict, els: list[dict]) -> dict[str, Any]:
    """The same record on a new look: the same kind of structure, the same name, qualifiers
    and clues. Several such records: the one still where it was, only if exactly one is.
    A line or a toast that names it is never it (another kind of structure, or not a field)."""
    recs = [r for r in records(els) if r.owner == ident.get("owner")]
    keys = [k for k in [ident.get("name")] + list(ident.get("qualifiers") or []) + list(ident.get("clues") or []) if k]
    cands = [r for r in recs if keys and all(r.has(k) for k in keys)]
    if len(cands) > 1 and ident.get("box"):
        here = [r for r in cands if overlap(r.box, ident["box"]) >= 0.6]
        if len(here) == 1:
            cands = here
    if len(cands) == 1:
        return {"state": "one", "record": cands[0]}
    return {"state": "several" if cands else "none", "record": None}
