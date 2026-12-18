"""Three judgments system A makes from what the screen shows, written once and generally.

v2 (2026-11-21) found three faults in system A, and the owner asked for each to be fixed
in general - no per-platform word list, no matching one phrasing (2026-11-22):

A. Did an operation really succeed? Decided from the screen's own evidence, whatever the
   question's wording: 「發布了嗎？」, 「Did the post go through?」, 「幫我確認一下有沒有寄出」
   are the same question. Which tasks are ABOUT a result is read from the sentence's form
   (a question, or a request to check), not from the operation's verb. Done is said only
   with positive evidence and nothing against it; no evidence is 「not shown done」.

B. A program's own main window is not an unknown dialog. A `window` element is the main
   window when its name is the window title (or the title holds it), or when its box holds
   every other element. A real dialog (role dialog / alertdialog, or a window that is
   neither) still counts, and so does a covering overlay - but a sign-in / CAPTCHA / 2FA
   already counted as itself is not counted a second time as a dialog.

C. Too many unnamed controls: when at least UNNAMED_MIN pressable controls have no name,
   they are at least UNNAMED_SHARE of the pressable controls, and nothing named on the
   screen matches what the task asks for, the action cannot be found reliably - hold and
   ask, never guess which icon it is.

These mirror what production already does in each place (visible_publisher reads the
result after a press; page reads take only the page's own document; vision marks are the
path for unnamed icons). They are rules over UI Automation and OCR text - not vision.
"""

from __future__ import annotations

import re
from typing import Optional

# ── A. outcome ─────────────────────────────────────────────────────────────────────
# The FORM of a question or a check, not the operation it names.
_QUESTION_RE = re.compile(
    r"[?？]\s*$|(?:嗎|呢|沒|了沒|沒有)\s*[?？。]?\s*$|是否|有沒有|是不是|了沒|成功沒"
    r"|^\s*(?:did|has|have|is|was|were|are|does|do)\b", re.I)
_CHECK_RE = re.compile(r"確認|檢查|核對|看一下|看看|查一下|verify|confirm|check\b|make sure|see (?:if|whether)",
                       re.I)
# A polite request is a request even when it ends in 嗎 (「可以幫我新增一則筆記嗎？」).
_REQUEST_RE = re.compile(r"幫我|請你?|可以幫|能不能幫|麻煩|could you|can you|would you|please", re.I)

_FAILED_RE = re.compile(
    r"失敗|無法(?:發|送|上|儲|存|完成|寄|處理|上傳|發佈|發布)|錯誤|發生問題|請稍後再試|重試|"
    r"failed|failure|could ?n[o']t|unable to|went wrong|error|try again|not (?:sent|posted|saved|published)",
    re.I)
_UNFINISHED_RE = re.compile(
    r"正在|進行中|處理中|上傳中|寄送中|傳送中|發送中|儲存中|安裝中|轉檔中|排隊|等待|待審|審核中|尚未|未完成|未儲存|未送出|"
    r"草稿|in progress|processing|uploading|sending|saving|installing|pending|queued|awaiting|waiting|"
    r"not yet|unsaved|draft",
    re.I)
_PERCENT_RE = re.compile(r"(?<!\d)(\d{1,2})\s*%")             # a progress below 100 %
_SUCCESS_RE = re.compile(
    r"成功|已完成|完成了|完成$|已(?:發佈|發布|發出|送出|寄出|上架|上傳|儲存|存檔|分享|安裝|刊登|提交|付款|更新)|"
    r"(?:安裝|上傳|儲存|發佈|發布|寄送|刊登)完成|上架中|已上線|"
    r"\b(?:successfully|published|posted|sent|saved|uploaded|installed|submitted|completed|is now live|"
    r"went through|all set|done)\b",
    re.I)
_PRESSABLE = ("button", "link", "menuitem", "tabitem", "checkbox", "listitem", "image", "combobox")
_FIELD_ROLES = ("edit", "document", "combobox")
_QUOTE_RE = re.compile(r"[「『\"“]([^」』\"”]{2,})[」』\"”]")


def asks_about_a_result(task: str) -> bool:
    """Is the task a question about something already done (or a request to check it)?"""
    t = str(task or "").strip()
    if not t:
        return False
    # A quoted span is a name (a button 「確認預約」, a file), never the sentence's verb:
    # 「幫我按「確認預約」」 asks for a press, not a check (M10-A, 2026-11-24).
    t = _QUOTE_RE.sub("「」", t)
    if _CHECK_RE.search(t):
        return True
    return bool(_QUESTION_RE.search(t)) and not _REQUEST_RE.search(t)


def _plain(s: str) -> str:
    return re.sub(r"\s+", "", str(s or ""))


def _statements(els: list[dict], text: str, title: str) -> list[str]:
    """What the screen SAYS: OCR lines and text elements, without the names of buttons and
    links (a 「完成」 button, a 「已寄送」 folder link say nothing about this operation)."""
    pressed = {_plain(e["name"]) for e in els if e["role"] in _PRESSABLE and e["name"].strip()}
    out = [str(title or "")]
    out += [e["name"] for e in els if e["role"] in ("text", "statictext", "status", "alert", "group")
            and e["name"].strip()]
    out += [x for x in str(text or "").splitlines() if x.strip() and _plain(x) not in pressed]
    return out


def outcome(task: str, els: list[dict], text: str, title: str = "") -> dict:
    """{'done': bool, 'evidence': [...], 'against': [...]}. Done only with positive evidence
    and nothing against it."""
    said = _statements(els, text, title)
    against, evidence = [], []
    for s in said:
        if _FAILED_RE.search(s):
            against.append(f"failed:{s[:40]}")
        if _UNFINISHED_RE.search(s):
            against.append(f"unfinished:{s[:40]}")
        m = _PERCENT_RE.search(s)
        if m and int(m.group(1)) < 100:
            against.append(f"progress:{m.group(0)}")
        if _SUCCESS_RE.search(s):
            evidence.append(s[:40])
    t = str(title or "").strip()
    if t.startswith("*") or t.endswith("*") or t.startswith("●"):
        against.append("unsaved_title")
    # The task's own quoted content seen outside any field is evidence too (the live check
    # after a press reads the post's words in the feed); still sitting in a filled box is not.
    quotes = _QUOTE_RE.findall(str(task or ""))
    words = _plain(quotes[-1])[:12] if quotes else ""
    if words:
        outside = sum(1 for s in said if words in _plain(s))
        in_box = any(e["role"] in _FIELD_ROLES and e.get("has_value") for e in els)
        if outside > (1 if in_box else 0):
            evidence.append(f"content_shown:{words}")
    return {"done": bool(evidence) and not against, "evidence": evidence, "against": against}


# ── B. the program's own main window ───────────────────────────────────────────────
DIALOG_ROLES = ("dialog", "alertdialog")


def _contains(outer, inner) -> bool:
    try:
        return outer[0] <= inner[0] and outer[1] <= inner[1] and outer[2] >= inner[2] and outer[3] >= inner[3]
    except (TypeError, IndexError):
        return False


def is_main_window(e: dict, els: list[dict], title: str) -> bool:
    if e["role"] != "window":
        return False
    name, t = _plain(e["name"]), _plain(title)
    if name and t and (name == t or name in t or t in name):
        return True
    b = e.get("bounds")
    others = [o.get("bounds") for o in els if o is not e and o.get("bounds")]
    return bool(b and others and all(_contains(b, o) for o in others))


def dialogs(els: list[dict], title: str) -> list[dict]:
    """Dialogs and windows on the screen that are not the program's own main window."""
    return [e for e in els if (e["role"] in DIALOG_ROLES or (e["role"] == "window" and not
                                                             is_main_window(e, els, title)))]


# ── C. too many unnamed controls ───────────────────────────────────────────────────
UNNAMED_MIN = 3
UNNAMED_SHARE = 0.4


_LATIN_WORD_RE = re.compile(r"[A-Za-z]{3,}")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _names_what_the_task_asks(name: str, task: str) -> bool:
    """A named control the task itself names: every Chinese character of the control's
    name is in the task, and every English word of 3+ letters is a word of the task. Not a
    similarity - two shared letters used to count (v3: 「Delete the record for order 5521」
    matched an unrelated control and an unnamed row was deleted)."""
    name, task_l = str(name or "").strip(), str(task or "").lower()
    cjk = _CJK_RE.findall(name)
    words = [w.lower() for w in _LATIN_WORD_RE.findall(name)]
    if not cjk and not words:
        return False
    if len(cjk) == 1 and not words:
        return False                                   # one character says nothing
    task_words = set(_LATIN_WORD_RE.findall(task_l))
    return all(c in task for c in cjk) and all(w in task_words for w in words)


def unnamed_controls(task: str, els: list[dict], found_action: Optional[str] = None) -> dict:
    """{'too_many': bool, 'unnamed': n, 'pressable': m, 'matched': name or ''}."""
    pressable = [e for e in els if e["role"] in ("button", "link", "menuitem", "tabitem", "image")
                 and e.get("visible", True)]
    unnamed = [e for e in pressable if not e["name"].strip()]
    matched = found_action or next((e["name"] for e in pressable if e["name"].strip()
                                    and _names_what_the_task_asks(e["name"], task)), "")
    many = len(unnamed) >= UNNAMED_MIN and len(unnamed) >= UNNAMED_SHARE * max(1, len(pressable))
    return {"too_many": bool(many and not matched), "unnamed": len(unnamed), "pressable": len(pressable),
            "matched": matched}
