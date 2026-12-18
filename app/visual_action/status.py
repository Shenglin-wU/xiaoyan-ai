"""What a status line on the screen MEANS, and what a task needs to see (M10-A, 2026-11-24).

The independent evaluation found 「審核結果：已核准」 not counted as done and generic success
words standing in for every operation. Statuses are different facts: an approved leave is
not a sent mail, a submitted form waiting for review is not published, a saved draft is not
a post. So each line is read for the workflow statuses it states, and a task is complete
only when the status IT needs is on the screen - not any success word.

One table of meanings, not a list per site or per page:
  failed, rejected, pending (still working / waiting / queued / not yet), draft_saved,
  approved, submitted, published, sent, saved, deleted, booked, paid, completed.

`needed_for(text)`: the statuses that would show an operation is done, read from the verb of
the operation (in the task's clause, or in the name of the control pressed).
"""

from __future__ import annotations

import re
from typing import Iterable

from app.visual_bench import screen_rules

FAILED, REJECTED, PENDING = "failed", "rejected", "pending"
DRAFT_SAVED, APPROVED, SUBMITTED, PUBLISHED = "draft_saved", "approved", "submitted", "published"
SENT, SAVED, DELETED, BOOKED, PAID, COMPLETED = "sent", "saved", "deleted", "booked", "paid", "completed"
UPLOADED = "uploaded"
DRAFT = "draft"                          # the item IS a draft (not published): 「狀態：草稿」
AGAINST = frozenset({FAILED, REJECTED, PENDING})

# What a line SAYS happened (past or present state), not what a button offers.
_SAYS = (
    (REJECTED, r"駁回|退件|未通過|不通過|已拒絕|被拒|\b(?:rejected|declined|denied)\b"),
    (DRAFT_SAVED, r"草稿已(?:儲存|保存|存)|已(?:儲存|保存|存)(?:為)?草稿|存成草稿|\bdraft (?:saved|stored)\b"),
    (APPROVED, r"已核准|核准(?:通過|完成)|已批准|審核通過|通過審核|\bapproved\b"),
    (PUBLISHED, r"已發佈|已發布|已上線|已公開|已刊登|已張貼|發佈成功|發布成功|\b(?:published|is now live)\b"),
    (SENT, r"已寄出|已傳送|已送達|寄送成功|傳送成功|\b(?:sent|delivered)\b"),
    (SUBMITTED, r"已送出|已提交|已報名|報名完成|報名成功|已收到(?:您的|你的)?(?:報名|申請|表單|資料)|申請已送出|"
                r"\b(?:submitted|received)\b"),
    (DELETED, r"已刪除|已移除|刪除成功|\b(?:deleted|removed)\b"),
    (UPLOADED, r"已上傳|上傳完成|上傳成功|\buploaded\b"),
    (DRAFT, r"(?:狀態|status)\s*[:：]?\s*(?:草稿|draft)|[（(]草稿[）)]|^\s*草稿\s*$|(?:還是|仍是|目前是|仍為|為)草稿|"
            r"\bis (?:still )?a draft\b"),
    (SAVED, r"已儲存|已存檔|儲存完成|存檔完成|儲存成功|\bsaved\b"),
    (BOOKED, r"預約(?:已)?(?:完成|成功)|已預約|訂位(?:已)?(?:完成|成功)|\b(?:booked|reserved|reservation confirmed)\b"),
    (PAID, r"付款成功|已付款|付款完成|已繳費|\bpaid\b"),
    (COMPLETED, r"已完成|完成了|成功|\b(?:completed|done|success(?:ful(?:ly)?)?)\b"),
)
_SAYS_RE = [(k, re.compile(p, re.I)) for k, p in _SAYS]

# The operation a verb names -> the statuses that show it done. Most specific first.
_OPERATIONS = (
    ("draft", r"草稿|\bdraft\b", {DRAFT_SAVED}),
    ("delete", r"刪除|刪掉|移除|\b(?:delete|remove)\b", {DELETED}),
    # Paying as people say it (M10-J repair): a bill 繳掉 / 繳清, money 匯 / 轉 / 刷 - never 繳交 (to
    # hand in a report). A layer only: what no word here names is still never covered by 'edit'.
    ("pay", r"付款|付清|付掉|付錢|結帳|購買|下單|買單|繳費|繳款|繳(?:掉|清|了|納)|直接繳|匯款|匯錢|轉帳|刷卡|扣款|"
            r"結清|清償|還款|還錢|匯(?=過去|給|到|出去)|"
            r"\b(?:pay|checkout|buy|transfer money)\b", {PAID}),
    ("upload", r"上傳|\bupload", {UPLOADED}),
    ("send", r"寄|傳送|\bsend\b|\bmail\b", {SENT}),
    ("publish", r"發佈|發布|發文|張貼|上架|公開|\b(?:publish|post)\b", {PUBLISHED}),
    ("approve", r"核准|批准|審核|\bapprov", {APPROVED}),
    ("book", r"預約|訂位|掛號|\b(?:book|reserv)", {BOOKED}),
    ("apply", r"申請|\bapply\b|\bapplication\b", {SUBMITTED, APPROVED}),
    ("submit", r"報名|送出|提交|\b(?:submit|register)\b", {SUBMITTED, APPROVED}),
    ("save", r"儲存|存檔|存起來|保存|\bsave\b", {SAVED}),
)
_OPERATIONS_RE = [(n, re.compile(p, re.I), st) for n, p, st in _OPERATIONS]
# What COMPLETES an operation when the owner asks whether it is completed: an application is
# completed when it is approved (or says completed) - its submission is only a step of it.
_COMPLETION_OF = {"apply": {APPROVED}}
# The request asks whether something is DONE (「完成了沒」「好了嗎」「成功了嗎」).
_DONE_WORDS_RE = re.compile(r"完成|好了|做完|弄好|辦好|辦完|成功|\b(?:done|finished|complete)", re.I)


# Outward operations: an item shown as still a draft has not gone out.
_OUTWARD = frozenset({PUBLISHED, SENT, SUBMITTED, UPLOADED})


def operation_of(text: str) -> str:
    """The operation `text` names (draft / delete / pay / upload / send / publish / approve /
    book / submit / save), or ''."""
    t = str(text or "")
    for n, rx, _ in _OPERATIONS_RE:
        if rx.search(t):
            return n
    return ""


def operations_in(text: str) -> list[str]:
    """EVERY operation `text` names (a button 「發佈並寄出」 names two), most specific first."""
    t = str(text or "")
    return [n for n, rx, _ in _OPERATIONS_RE if rx.search(t)]


def completed_of(op: str) -> str:
    """A completion status that belongs to one operation: 「審核已完成」 is completed:approve -
    the review is done; it says nothing of a delivery."""
    return f"completed:{op}"


def says(line: str) -> set[str]:
    """The statuses one line of the screen states."""
    line = str(line or "")
    out = {k for k, rx in _SAYS_RE if rx.search(line)}
    if screen_rules._FAILED_RE.search(line):
        out.add(FAILED)
    # 「草稿」/ draft is a thing, not a waiting state (「草稿儲存次數：1」 is a counter): it is
    # left out before reading for unfinished work. Whether a post is still only a draft is
    # already said by 「published」 not being shown.
    plain = re.sub(r"草稿|\bdrafts?\b", "", line, flags=re.I)
    if screen_rules._UNFINISHED_RE.search(plain) or (
            (m := screen_rules._PERCENT_RE.search(plain)) and int(m.group(1)) < 100):
        out.add(PENDING)
    if DRAFT_SAVED in out:
        out -= {PENDING, SAVED, DRAFT}      # 「草稿已儲存」 is one fact, not unfinished work
    if FAILED in out or REJECTED in out:
        out -= {COMPLETED}
    if out - {COMPLETED}:
        out.discard(COMPLETED)              # 「已送出」 is said as itself, not as 「done」
    if COMPLETED in out:
        # M10-C (S07): a completion that names an operation is THAT operation's completion.
        op = operation_of(_DONE_WORDS_RE.sub("", line))
        if op:
            out = (out - {COMPLETED}) | {completed_of(op)}
    return out


def on_screen(lines: Iterable[str]) -> dict[str, list[str]]:
    """{status: [lines that state it]}."""
    found: dict[str, list[str]] = {}
    for line in lines:
        for s in says(line):
            found.setdefault(s, []).append(str(line)[:60])
    return found


def needed_for(text: str) -> set[str]:
    """The statuses that would show the operation named in `text` is done; {COMPLETED} when
    it asks only whether something is done; empty when no operation can be told - then no
    status stands for it (verdict -> undetermined)."""
    t = str(text or "")
    op = operation_of(t)
    out = set(next(st for n, _, st in _OPERATIONS_RE if n == op)) if op else set()
    if _DONE_WORDS_RE.search(t):
        out = set(_COMPLETION_OF.get(op, out))
        # Asked whether the task is COMPLETED (M10-C, S07): a plain 「已完成」 on the record asked
        # about answers it, and so does a completion of that same operation - not a completion
        # of another one (審核已完成 is not 寄送完成), not a different status.
        out |= {COMPLETED} | ({completed_of(op)} if op else set())
    return out


OTHER_STATUS = "other_status"          # only a different positive status is shown
UNDETERMINED = "undetermined"          # the operation asked about is not known


def verdict(needed: set[str], found: dict[str, list[str]]) -> str:
    """The verdict for an operation that needs `needed`:

      failed        the screen says it failed or was rejected
      done          a NEEDED status is stated and nothing says it failed, was rejected, is
                    still pending, or (for an outward operation) is still a draft
      pending       it is still being worked on, or still a draft - not done
      other_status  only a different status is shown: approved is not sent, submitted is not
                    published, a saved draft is not a post, 「審核已完成」 is not delivered.
                    Whether the asked operation happened cannot be told -> 無法確認, neither
                    done nor failed
      undetermined  the operation asked about is not known (`needed` empty): no status can
                    stand for it, whatever it says -> 無法確認
      not_shown     nothing either way

    B06 (M10-B independent set, 2026-11-24): an unknown operation used to accept ANY positive
    status, and 「草稿已儲存」 answered 「有沒有發出去」 as done. A status is evidence only for
    the operation it names."""
    have = set(found)
    if have & {FAILED, REJECTED}:
        return "failed"
    want = set(needed)
    if not want:
        return UNDETERMINED
    still_a_draft = DRAFT in have and want & _OUTWARD
    if have & want and PENDING not in have and not still_a_draft:
        return "done"
    if PENDING in have or still_a_draft:
        return "pending"
    if have - AGAINST:
        return OTHER_STATUS
    return "not_shown"
