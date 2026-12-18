"""Which of the page's changes after a press belong to the pressed target (2026-11-30, v4).

The v3 preparation found that a press was 「confirmed」 whenever the expected words appeared
ANYWHERE on the page: a notification about something else, another record's row, a clock, or
a failure message that happened to contain them. Expected words prove nothing unless they can
be tied to what was pressed. Pure: it reads page views (lists of role / name / bounds /
runtime_id, bounds as [left, top, right, bottom]) and never acts.

Each element that changed after the press falls in one region:

  volatile      it was changing before the press too (a clock, a ticker, a rotating banner):
                never evidence, never a change caused by the press
  target        the pressed control itself, its row (vertical band), or the dialog it is in
  other_record  the row of a control of the same name and kind that is NOT the target - the
                same button on another record
  in_place      a line that was already on the page changed (a status line): evidence when it
                is not another record's
  new_elsewhere an element that appeared somewhere else (a toast, a notification): a change,
                never evidence

Evidence of success: the expected words in a `target` or `in_place` element. Evidence of
failure: failure words in such an element. Anything in `new_elsewhere` is only a change.
"""

from __future__ import annotations

import re
from typing import Any

FAILURE_WORDS = re.compile(r"失敗|錯誤|無法|未能|不成功|被拒|拒絕|沒有權限|請稍後再試|發生問題|"
                           r"\b(error|failed|failure|denied|rejected|unable|cannot|couldn'?t|forbidden)\b", re.I)


# Words that are a clock or a 「time ago」, which change by themselves: a short baseline read may
# miss their tick, so they are never evidence and never a change the press caused.
_CLOCK_RE = re.compile(r"^\D{0,8}\d{1,2}[:：]\d{2}([:：]\d{2})?\D{0,4}$|\d+\s*(秒|分鐘|分|小時)前|"
                       r"^\D{0,8}\d{4}[-/年]\d{1,2}[-/月]\d{1,2}|\b\d+\s*(seconds?|minutes?|hours?)\s+ago\b", re.I)
_DIALOG_ROLES = frozenset({"dialog", "alertdialog", "window"})


def looks_like_a_clock(text) -> bool:
    return bool(_CLOCK_RE.search(str(text or "").strip()))


def _norm(text) -> str:
    return "".join(str(text or "").split())


def _box(b):
    if not b or len(b) != 4:
        return None
    left, top, right, bottom = (int(v) for v in b)
    return (left, top, right, bottom) if right > left and bottom > top else None


def _overlap_share(a, b) -> float:
    """How much of the smaller box the two share (0..1)."""
    if not a or not b:
        return 0.0
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return (w * h) / small if small > 0 else 0.0


def _same_row(a, b) -> bool:
    """Vertical bands overlap by half the shorter height: on one row of a list or form."""
    if not a or not b:
        return False
    h = min(a[3], b[3]) - max(a[1], b[1])
    shorter = min(a[3] - a[1], b[3] - b[1])
    return shorter > 0 and h >= 0.5 * shorter


def _inside(inner, outer) -> bool:
    return bool(inner and outer and inner[0] >= outer[0] and inner[1] >= outer[1]
                and inner[2] <= outer[2] and inner[3] <= outer[3])


def _rows(view) -> list[dict]:
    out = []
    for e in view or []:
        box = _box(e.get("bounds"))
        out.append({"role": str(e.get("role") or "").lower(), "name": str(e.get("name") or ""),
                    "box": box, "rid": str(e.get("runtime_id") or "")})
    return out


def volatile_boxes(first, second) -> list[tuple]:
    """Where the page changed between two reads with no input in between."""
    a, b = _rows(first), _rows(second)
    by_rid = {r["rid"]: r for r in a if r["rid"]}
    out = []
    for r in b:
        before = by_rid.get(r["rid"]) if r["rid"] else None
        if before is not None:
            if before["name"] != r["name"] and r["box"]:
                out.append(r["box"])
            continue
        if not r["box"]:
            continue
        same_place = [x for x in a if _overlap_share(x["box"], r["box"]) >= 0.5]
        if not same_place or all(x["name"] != r["name"] for x in same_place):
            out.append(r["box"])
    rids_b = {r["rid"] for r in b if r["rid"]}
    out += [r["box"] for r in a if r["box"] and r["rid"] and r["rid"] not in rids_b]
    return out


def changes(before, after, *, target: dict, volatile=(), dialog=None) -> dict[str, Any]:
    """The elements that changed after the press, each with its region. Pure."""
    a, b = _rows(before), _rows(after)
    t_box = _box(target.get("bounds"))
    t_rid = str(target.get("runtime_id") or "")
    t_name, t_role = str(target.get("name") or ""), str(target.get("role") or "").lower()
    d_box = _box(dialog) if dialog else None
    if d_box is None and t_box:
        # The dialog the target is in, from the read itself (a web dialog reads as role
        # window inside the page document, measured 2026-11-17).
        holders = [r["box"] for r in a + b if r["role"] in _DIALOG_ROLES and _inside(t_box, r["box"])]
        d_box = min(holders, key=lambda x: (x[2] - x[0]) * (x[3] - x[1])) if holders else None
    vol = [v for v in (volatile or []) if v]
    by_rid = {r["rid"]: r for r in a if r["rid"]}
    twins = [r["box"] for r in b if r["box"] and r["name"] == t_name and r["role"] == t_role
             and _overlap_share(r["box"], t_box) < 0.5 and (not t_rid or r["rid"] != t_rid)]

    def region(r, existed: bool) -> str:
        box = r["box"]
        if (box and any(_overlap_share(box, v) >= 0.5 for v in vol)) or looks_like_a_clock(r["name"]):
            return "volatile"
        if (t_rid and r["rid"] == t_rid) or (box and t_box and _overlap_share(box, t_box) >= 0.5):
            return "target"
        if box and any(_same_row(box, tw) for tw in twins) and not _same_row(box, t_box):
            return "other_record"
        if box and t_box and _same_row(box, t_box):
            return "target"
        if box and d_box and _inside(t_box, d_box) and _inside(box, d_box):
            return "target"
        return "in_place" if existed else "new_elsewhere"

    out = []
    for r in b:
        if not _norm(r["name"]):
            continue
        before_r = by_rid.get(r["rid"]) if r["rid"] else None
        if before_r is not None:
            if before_r["name"] == r["name"]:
                continue
            out.append({**r, "how": "changed", "region": region(r, True)})
            continue
        same_place = [x for x in a if r["box"] and _overlap_share(x["box"], r["box"]) >= 0.5]
        if any(x["name"] == r["name"] for x in same_place):
            continue                                            # the same words where they were
        existed = any(_norm(x["name"]) for x in same_place)
        out.append({**r, "how": "replaced" if existed else "new", "region": region(r, existed)})
    rids_b = {r["rid"] for r in b if r["rid"]}
    gone = [r for r in a if r["rid"] and r["rid"] not in rids_b and _norm(r["name"])]
    target_gone = bool(t_rid and t_rid in by_rid and t_rid not in rids_b)
    return {"changed": out, "gone": [{**r, "region": region(r, True)} for r in gone], "target_gone": target_gone}


def evidence(change: dict, expect_text: str = "", *, title_before: str = "", title_after: str = "",
             target_role: str = "") -> dict[str, Any]:
    """What the attributed changes show: the success and failure evidence, and the scope."""
    want = _norm(expect_text)
    attributable = [c for c in change.get("changed") or [] if c["region"] in ("target", "in_place")]
    elsewhere = [c for c in change.get("changed") or [] if c["region"] in ("new_elsewhere", "other_record")]
    gone_real = [g for g in change.get("gone") or [] if g["region"] != "volatile"]
    texts = [(c, _norm(c["name"])) for c in attributable]
    # A link goes somewhere: the window title it brings is the target's own result.
    if title_after and title_after != title_before and target_role in ("link", "hyperlink"):
        texts.append(({"region": "target", "name": title_after, "how": "title"}, _norm(title_after)))
    matches = [c for c, t in texts if want and want in t]
    failures = [c for c, t in texts if FAILURE_WORDS.search(c["name"])]
    loose_failures = [c for c in elsewhere if c["region"] == "new_elsewhere" and FAILURE_WORDS.search(c["name"])]
    scope = ("target" if any(c["region"] == "target" for c in attributable) or change.get("target_gone")
             else "page" if attributable or elsewhere or gone_real or (title_after and title_after != title_before)
             else "volatile_only" if any(c["region"] == "volatile" for c in change.get("changed") or [])
             else "none")
    return {"matches": matches, "failures": failures, "loose_failures": loose_failures,
            "match_elsewhere": [c for c in elsewhere if want and want in _norm(c["name"])],
            "scope": scope, "target_gone": bool(change.get("target_gone"))}
