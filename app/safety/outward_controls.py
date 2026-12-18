"""Which control of a page does something that leaves the computer, whatever presses it.

One judgment for a click, a chosen menu option and a key that activates the focused control
(P0b criteria S2, 2026-12-01). The first repair asked only `safety.commit_word`: Instagram's
last step is 「分享」, a comment is sent by a button called 「留言」, a send arrow has no name
at all, a menu holds 「立即分享」 - none was held to an authorization.

Pure: a name, a role, and whether this task typed into the page since its last send. On a
platform with accounts the answer decides whether the press needs a bound authorization
(app/safety/action_authorization); the runtime asks, never a tool.
"""

from __future__ import annotations

import re

PUBLISH, ACT, LIKE, SEND, UNNAMED = "publish", "act", "like", "send", "unnamed"
UNNAMED_LABEL = "（沒有名稱的控制項）"

# What is typed into, never pressed: clicking INTO a comment box is not sending it.
_FIELD_ROLES = frozenset({"edit", "textbox", "document", "combobox", "searchbox", "text", "list",
                          "listbox", "group", "pane", "window", "dialog", "table", "tree"})
# A control named for one of these acts on the account whatever else is on the page.
_ACT_RE = re.compile(r"^(?:取消)?(?:追蹤|關注)(?:中)?$|^封鎖|^檢舉|^加(?:為)?(?:好友|朋友)$|^(?:接受|確認)(?:邀請|交友)|"
                     r"^轉發|^轉推|^引用(?:串文|貼文)?$|^(?:un)?follow(?:ing)?\b|^block\b|^report\b|^repost\b|"
                     r"^retweet\b|^add friend\b", re.I)
# Creating something public that belongs to the account: a Page, a group, an event, a shop. Its
# entry (「建立粉絲專頁」 as a link in a menu) leads to a form; the form's own button creates.
# 「建立貼文」 opens a composer and is not here. A bare 「建立」 / 「Create」 counts after the
# form was typed into (the top bar's 「建立」 menu opens a list and is not held).
_CREATE_RE = re.compile(r"^建立\s*(?:新的?)?(?:粉絲專頁|專頁|粉專|社團|活動|商店|商家)|"
                        r"^create\s+(?:a\s+)?(?:new\s+)?(?:page|group|event|shop)\b", re.I)
_CREATE_BARE_RE = re.compile(r"^(?:建立|完成建立|create)$", re.I)
# After typing: the button that sends what was typed.
_SEND_RE = re.compile(r"留言|回覆|回應|訊息|傳送|comment|reply|message|send", re.I)
_MAX_NAME = 40
_NAMES_CONTENT = frozenset({"link", "listitem", "image", "img", "tab", "treeitem", "heading"})
_CONTENT_NAME_MAX = 12


def _publish_like(name: str, role: str) -> bool:
    from app.agent import safety
    from app.browser import commit_action as ca

    if safety.commit_word(name):
        return True
    n = " ".join(str(name or "").split()).lower()
    if not n or len(n) > 10 or ca._matches(name, ca._ENTRY_WORDS):          # noqa: SLF001
        return False
    words = ca.COMMIT_WORDS["publish"] + ca.COMMIT_WORDS["submit"] + ca.COMMIT_WORDS["schedule"]
    # 「貼文」 / 「公開」 alone name a thing or a setting, not the act: only inside a longer
    # act (發佈貼文) or as the whole label of a button.
    return any(w.lower() in n for w in words if w not in ("貼文", "公開")) or n in ("公開", "public")


def kind_of(name: str, role: str = "", *, typed: bool = False) -> str:
    """"" (an ordinary control) | publish | act | like | send | unnamed."""
    role = str(role or "").lower()
    if role in _FIELD_ROLES:
        return ""
    text = " ".join(str(name or "").split())
    if not text:
        return UNNAMED if typed else ""
    if len(text) > _MAX_NAME:
        return ""
    if role in _NAMES_CONTENT and len(text) > _CONTENT_NAME_MAX:
        # A link or a list item is named by what it leads to: 「Like a Rolling Stone」 is a
        # video and 「如何刪除帳號」 a help page, not a button that likes or deletes.
        return ""
    acts = role not in _NAMES_CONTENT
    try:
        from app.social import pacing

        if acts and pacing.LIKE_RE.search(text):
            return LIKE
    except Exception:  # noqa: BLE001
        pass
    if _publish_like(text, role):
        return PUBLISH
    if acts and _ACT_RE.search(text):
        return ACT
    if acts and (_CREATE_RE.search(text) or (typed and _CREATE_BARE_RE.search(text))):
        # Creating a Page / group / event is public and cannot be taken back by a press: the
        # installed copy created two Pages with no question (2026-11-10, one with a category
        # from a misheard word). Held to the same authorization as an account act, whose
        # question names the account and every field the page holds.
        return ACT
    if typed and len(text) <= 12 and _SEND_RE.search(text):
        return SEND
    return ""


def creates(name: str) -> bool:
    """The control's own name says it creates a Page / group / event / shop (a bare 「建立」
    counts here: it reaches the press check only as an account act, i.e. after typing)."""
    text = " ".join(str(name or "").split())
    return bool(text) and bool(_CREATE_RE.search(text) or _CREATE_BARE_RE.search(text))


_NOT_A_REPLY_RE = re.compile(r"付款|結帳|購買|下單|pay\b|buy\b|order", re.I)


def may_send_a_reply(name: str, kind: str) -> bool:
    """May an approved list of replies cover this press? Only a control that sends what was
    typed: never a like, a follow, a delete, a payment."""
    if kind in (ACT, LIKE, ""):
        return False
    from app.browser import commit_action as ca

    return not ca.is_destructive(name) and not _NOT_A_REPLY_RE.search(str(name or ""))


def label_of(name: str) -> str:
    return " ".join(str(name or "").split()) or UNNAMED_LABEL
