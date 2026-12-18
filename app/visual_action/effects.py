"""What an input DOES, not what its label says (M10-E, 2026-11-25).

The M10-D report called 「封存」 and 「標記已出貨」 non-consequential because no list knew them.
The owner: classify by effect - archiving, approving, shipping, submitting and publishing change
an application's state and may set off more. So the default is the careful one:

    read       observing only: a field for searching or filtering; a press that only shows
               (查看, 預覽, 展開, 搜尋, 下一頁 ...)            - no grant
    navigate   a link or a tab, moving inside the authorized scope - no grant, never a
               widening of what was granted
    open       opening a named file / item                       - checked by the preflight
    change     any other press, and typing or saving: the state of the application changes
               (archiving, marking as shipped, signing for, saving a draft ...) - the owner's
               grant to change things in this task ('edit', or a grant to author and send
               or publish that content), and the shared exact-target gate
    <kind>     an outward or irreversible act the existing vocabulary names - publish /
               send / destructive / approve / upload / book; pay is never done

Only what is KNOWN to be read-only is read-only; an unknown label is a change.

M10-J repair (2026-11-27). The independent set's U09 - 「…水電費帳單打開，順便直接繳掉」 under an
EDIT-only go-ahead - was accepted: 「直接繳」 is no word any list knew, so it was a `change`, and
`edit` covered every change. An edit permission covered a payment because what the system did
not recognise was put in the class an edit grant covers. Now each effect needs its own grant
and nothing unrecognised falls into a class something else already covers:

    edit       changing CONTENT: typing into a document or a field, saving it (a save is the
               end of an edit). Covered by 'edit' - or by a grant to author and send / publish
               that content, as before.
    change     pressing anything else that changes the application's state (archiving,
               marking as done, signing for, a label the owner named that no vocabulary
               knows). Covered ONLY by an explicit 'change' grant - never by 'edit'.
    unknown    an action the words ask for but whose effect nothing identifies (no control,
               no operation word): never covered by any grant - the task stops and asks.
    <kind>     publish / send / destructive / approve / upload / book: their own grant;
               pay is never done.

A grant never covers an effect it does not name; the stricter reading always wins
(`stricter`).
"""

from __future__ import annotations

import re

READ, NAVIGATE, OPEN, CHANGE = "read", "navigate", "open", "change"
EDIT, UNKNOWN = "edit", "unknown"
OUTWARD = frozenset({"publish", "send", "destructive", "pay", "approve", "upload", "book"})
# A press that only shows or moves - the operations of looking, not of changing.
_SHOWS_RE = re.compile(r"^(?:查看|檢視|瀏覽|預覽|展開|收合|收起|搜尋|查詢|篩選|排序|重新整理|重新載入|"
                       r"下一頁|上一頁|第一頁|最後一頁|返回|回上一頁|上一步|下一步|更多|詳細資料|詳細|顯示|隱藏|"
                       r"view|preview|expand|collapse|search|filter|sort|refresh|next|previous|back|more|details)"
                       r"(?:內容|全部|更多|資料)?$", re.I)
_SEARCH_FIELD_RE = re.compile(r"搜尋|查詢|篩選|關鍵字|\b(?:search|filter|find)\b", re.I)
# M10-K: the state changes the system KNOWS by their verb, when an owner names an act with no
# control (「…封存」「…簽收一下」). Only these are a 'change'; a verb outside this list names an
# act whose effect nothing identifies - it is asked about (unknown), never filed under a class a
# 'change' go-ahead covers. A payment said in words this list does not know (the M10-J2 risk)
# therefore no longer becomes a change by default. A control's label is still read by of_press.
KNOWN_CHANGE_RE = re.compile(r"封存|歸檔|標記|標示|標為|標成|簽收|結案|退回|駁回|拒收|拒絕|回覆|回信|"
                             r"釘選|置頂|加星號|設為已|改為已|移到|移至|搬到|"
                             r"\b(?:archive|mark|sign for|close the case|reject|decline|reply|pin)\b", re.I)


def known_change(words: str) -> bool:
    """Do the owner's words name a state change the system knows (and nothing it does not)?"""
    return bool(KNOWN_CHANGE_RE.search(str(words or "")))
# Grants that authorize changing CONTENT in this task: editing it, or authoring it to be sent
# or published (a grant to publish a post covers typing and saving that post). They never
# cover a state change or anything outward (M10-J repair).
_EDIT_GRANTS = frozenset({"edit", "publish", "send"})
# From the least to the most serious: the stricter of two readings of one step is used.
_STRICTNESS = ("", READ, NAVIGATE, OPEN, EDIT, CHANGE, "book", "approve", "upload", "publish", "send",
               "destructive", UNKNOWN, "pay")


def of_press(label: str, role: str = "button") -> str:
    """The effect of pressing a control with this label."""
    from app.visual_action import action_gate

    label = str(label or "").strip()
    kind = action_gate.kind_of_step("", {"control": label, "action": "click", "role": role if role else "button"})
    if kind:
        return kind
    if role in ("link", "hyperlink", "tabitem"):
        return NAVIGATE
    if not label:
        return UNKNOWN                     # pressing something nobody named
    if _SHOWS_RE.match(re.sub(r"\s+", "", label)):
        return READ
    from app.visual_action import status

    if status.operation_of(label) in ("save", "draft"):
        return EDIT                        # saving is the end of an edit
    return CHANGE


def of_typing(field: str) -> str:
    """Typing into a field changes it - unless the field is for searching or filtering."""
    return READ if field and _SEARCH_FIELD_RE.search(field) else EDIT


def granted(effect: str, grant) -> bool:
    """Does the owner's grant for this task cover this effect?"""
    if effect in (READ, NAVIGATE, OPEN, ""):
        return True
    if effect in (UNKNOWN, "pay"):
        return False                       # an unidentified act is asked about; paying is never done
    kinds = set(grant.kinds) if grant is not None else set()
    if effect == EDIT:
        return bool(kinds & _EDIT_GRANTS)
    return effect in kinds


def needs_gate(effect: str) -> bool:
    """Does an input with this effect pass the shared exact-target gate?"""
    return effect in (EDIT, CHANGE, UNKNOWN) or effect in OUTWARD


def grant_word(effect: str) -> str:
    """The grant kind to ask the owner for."""
    return "clarify" if effect == UNKNOWN else effect


def stricter(a: str, b: str) -> str:
    """The more serious of two readings of the same step (an unlisted effect counts as unknown)."""
    def rank(x: str) -> int:
        return _STRICTNESS.index(x) if x in _STRICTNESS else _STRICTNESS.index(UNKNOWN)
    return a if rank(a) >= rank(b) else b
