"""Gmail, worked through the owner's own signed-in Chrome (owner, 2026-11-06: 「小言可以做到
Grok Bot 能做到的事，包含整理 Gmail」).

No API and no password: Gmail's own search does the choosing (`search_url` - the same
query language the owner types in Gmail's search box, 「category:promotions older_than:30d」),
and Gmail's own toolbar does the work (select every match, then 封存 / 標示為已讀 /
標籤 / 刪除 …). Everything is found by the NAME Gmail gives a control, in the account's
language - the names below are data, not a flow. Every change is checked by asking Gmail
again: what should be gone from the search has to be gone.

What is READ is the owner's mail: only when they asked (the tool checks
`turn_context.owner_asked_about_mail`), secrets masked, never kept.
"""

from __future__ import annotations

import re
import time
from typing import Any, Callable
from urllib.parse import quote

ACTIONS = ("archive", "read", "unread", "trash", "spam", "label", "move", "star")
WORDS = {"archive": "封存", "read": "標成已讀", "unread": "標成未讀", "trash": "移到垃圾桶",
         "spam": "回報為垃圾郵件", "label": "加上標籤", "move": "移到標籤", "star": "加上星號"}

# What Gmail calls each control, zh-TW first, then English and zh-CN. The zh-TW names were
# read off the owner's real Gmail (2026-11-06): 選取 is a button beside an unnamed checkbox,
# 標示為已讀取 / 回報為垃圾郵件 / 移至 [收件匣] / 其他電子郵件選項 → 加上星號 (menuitem), and the
# 標籤 menu lists labels as checkboxes with a 「建立新的」 item. A site that renames a button is
# one line here.
_NAMES: dict[str, tuple[str, ...]] = {
    "select_all": ("選取", "Select", "选择"),
    "archive": ("封存", "Archive", "归档"),
    "read": ("標示為已讀取", "標示為已讀", "Mark as read", "标记为已读"),
    "unread": ("標示為未讀取", "標示為未讀", "Mark as unread", "标记为未读"),
    "trash": ("刪除", "Delete", "删除"),
    "spam": ("回報為垃圾郵件", "回報垃圾郵件", "Report spam", "举报垃圾邮件"),
    "label": ("標籤", "Labels", "标签"),
    "move": ("移至", "Move to"),
    "more": ("其他電子郵件選項", "更多選項", "更多", "More email options", "More options", "More"),
    "star": ("加上星號", "Add star", "添加星标"),
    "apply": ("套用", "Apply", "应用"),
    "create": ("建立", "Create", "创建"),
    "ok": ("確定", "OK", "确定"),
    "unsubscribe": ("取消訂閱", "Unsubscribe", "退订"),
    "go_to_website": ("前往網站", "Go to website", "前往网站"),
}
_PRESSABLE = ("button", "menuitem", "checkbox", "link", "listitem", "radio", "tabitem", "image")
_SELECT_EVERY_MATCH_RE = re.compile(
    r"^(?:選取|选择)(?:所有|全部).{0,60}(?:會話群組|會話|会话|郵件|邮件|對話|对话)|^Select all\b.{0,60}\bconversations", re.I)
_BULK_DIALOG_RE = re.compile(r"確認大量操作|確認批次|Confirm bulk action|确认批量操作|會影響.{0,20}會話群組|"
                             r"will affect all|影响.{0,20}会话", re.I)
_EMPTY_RE = re.compile(r"沒有.{0,14}符合|没有.{0,14}符合|找不到符合|No messages matched|did not match any", re.I)
_SIGNED_OUT_RE = re.compile(r"登入以繼續使用 ?Gmail|繼續使用 ?Gmail|選擇帳戶|to continue to Gmail|Choose an account|"
                            r"登录以继续使用", re.I)
_RANGE_RE = re.compile(r"(?:第\s*)?(\d[\d,]*)\s*[–\-~～]\s*(\d[\d,]*)\s*(?:列|個|封|则|則|項)?\s*[，,]?\s*"
                       r"(?:共|of|，共)\s*(?:約\s*|about\s*)?(\d[\d,]*|many|多)", re.I)
_UNSUBSCRIBED_RE = re.compile(r"已取消訂閱|Unsubscribed|已退订|取消訂閱的要求已送出|unsubscribe request", re.I)
_GMAIL_CHROME_RE = re.compile(
    r"^(?:Gmail|收件匣.*|Inbox.*|已加星號|已延後|重要郵件|寄件備份|草稿.*|全部郵件|垃圾郵件.*|垃圾桶|類別|標籤|更多|"
    r"撰寫|Compose|Starred|Snoozed|Important|Sent|Drafts?.*|All Mail|Spam.*|Trash|Categories|More|Labels|"
    r"Mail|Chat|Meet|Spaces|主要|促銷內容|社交網路|最新快訊|論壇|Primary|Promotions|Social|Updates|Forums|"
    r"搜尋郵件|Search mail|主選單|Main menu|支援|Support|設定|Settings|Google 應用程式|Google apps|"
    r"顯示搜尋選項|Show search options|清除搜尋|Clear search|較新|較舊|Newer|Older|"
    r"寄件者|不限時間|有附件|收件者|未讀郵件|進階搜尋|Any time|Has attachment|Advanced search|"
    r"「.{1,20}」中有 ?[\d,]+ ?封未讀郵件.*|[\d,]+|\d{4}年\d{1,2}月\d{1,2}日週.*|.{0,1})$", re.I)
# One conversation as Gmail names its row's checkbox (measured): 「未讀取， 我, 主旨, 下午1:16,
# 摘要.」 when unread, 「我 , 主旨 , 下午1:16 , 摘要.」 when read - sender, subject, time, text.
_UNREAD_RE = re.compile(r"^(?:未讀取|Unread|未读)\s*[，,]\s*", re.I)


def base(account: str = "") -> str:
    """The mailbox address: the first signed-in account (u/0), another by its number or
    its e-mail address."""
    a = str(account or "0").strip()
    if not re.fullmatch(r"\d{1,2}|[\w.+-]+@[\w-]+\.[\w.-]+", a):
        a = "0"
    return f"https://mail.google.com/mail/u/{a}/"


def search_url(query: str, account: str = "") -> str:
    q = " ".join(str(query or "").split()) or "in:inbox"
    return base(account) + "#search/" + quote(q, safe="")


def label_token(label: str) -> str:
    """A label as Gmail's search spells it: spaces become hyphens, quoted if odd."""
    t = "-".join(str(label or "").split())
    return t if re.fullmatch(r"[\w\-/一-鿿]+", t) else f'"{label}"'


def leftover_query(query: str, action: str, label: str = "") -> str:
    """What must come back EMPTY once the action worked: the same mail still in the
    inbox, still unread, still without the label…; trash and spam leave every search."""
    q = f"({' '.join(str(query or '').split()) or 'in:inbox'})"
    return {"archive": f"{q} in:inbox", "read": f"{q} is:unread", "unread": f"{q} is:read",
            "label": f"{q} -label:{label_token(label)}", "move": f"{q} -label:{label_token(label)}",
            "star": f"{q} -is:starred"}.get(action, q)


def list_state(text: str) -> dict[str, Any]:
    """What a results page says: nothing matched, how many matched, and its lines."""
    t = text or ""
    total: int | None = None
    shown = 0
    m = _RANGE_RE.search(t)
    if m:
        shown = int(m.group(2).replace(",", "")) - int(m.group(1).replace(",", "")) + 1
        last = m.group(3)
        total = int(last.replace(",", "")) if last[0].isdigit() else None
    lines: list[str] = []
    seen: set[str] = set()
    for raw in t.splitlines():
        line = " ".join(raw.split())
        if not line or _GMAIL_CHROME_RE.match(line) or _RANGE_RE.search(line) or line in seen:
            continue
        seen.add(line)
        lines.append(line)
    unread = {name: int(n.replace(",", "")) for name, n in _FOLDER_UNREAD_RE.findall(t)}
    return {"empty": bool(_EMPTY_RE.search(t)), "total": total, "shown": shown,
            "more_than_shown": bool(m) and total is None, "lines": lines, "unread_by_folder": unread}


# Gmail's sidebar says how many unread each folder holds (「「促銷內容」中有 1470 封未讀郵件」);
# the results page itself shows no total that accessibility can read (measured).
_FOLDER_UNREAD_RE = re.compile(r"「(.{1,20})」中有 ?([\d,]+) ?封未讀郵件")
_FOLDER_OF = {"category:promotions": "促銷內容", "category:social": "社群網路", "category:updates": "最新快訊",
              "category:forums": "論壇", "category:purchases": "購物交易", "in:inbox": "收件匣"}


def unread_total(query: str, unread_by_folder: dict[str, int]) -> int | None:
    """The exact count for 「unread in one folder」 searches, from Gmail's own sidebar."""
    words = set(str(query or "").lower().replace("(", " ").replace(")", " ").split())
    if "is:unread" not in words:
        return None
    rest = words - {"is:unread"}
    if len(rest) != 1:
        return None
    folder = _FOLDER_OF.get(next(iter(rest)))
    return unread_by_folder.get(folder) if folder else None


def rows_in_text(text: str) -> list[str]:
    """Conversation rows as the page text writes them: 「未讀取， 寄件者 , 主旨 , 時間 , 摘要.」."""
    out: list[str] = []
    for raw in (text or "").splitlines():
        line = " ".join(raw.split()).rstrip(".")
        if (line.count(" , ") >= 2 or _UNREAD_RE.match(line)) and line not in out:
            out.append(line)
    return out


def signed_out(text: str, url: str = "") -> bool:
    return "accounts.google.com" in (url or "") or bool(_SIGNED_OUT_RE.search(text or ""))


def _norm(s: str) -> str:
    return " ".join(str(s or "").split())


def named(controls: list[dict], kind: str, roles: tuple[str, ...] = _PRESSABLE) -> dict | None:
    """The control Gmail names as `kind`: the exact name, or the name and then a hint
    (「封存 (e)」)."""
    words = _NAMES.get(kind, (kind,))
    for c in controls:
        if roles and c.get("role") not in roles:
            continue
        name = _norm(c.get("name"))
        for w in words:
            if name == w or (name.startswith(w) and name[len(w):len(w) + 1] in (" ", "(", "（")):
                return c
    return None


def _opened_a_message(address: str) -> bool:
    """Gmail adds the conversation's id to the address when one is open."""
    tail = (address or "").split("#", 1)[-1]
    return bool(re.search(r"/[A-Za-z0-9_-]{16,}$", tail))


class Browser:
    """The few things done to the page, over the one browser runtime (injectable)."""

    def __init__(self, rt: Any = None, sleep: Callable[[float], None] = time.sleep):
        if rt is None:
            from app.browser import runtime_router as rt
        self.rt, self.sleep, self.revision = rt, sleep, None

    def open(self, url: str) -> bool:
        return bool(self.rt.execute("open_url", {"url": url}, timeout=30).get("success"))

    def controls(self) -> list[dict]:
        snap = self.rt.execute("snapshot", {"want_vision": False}, timeout=40)
        if not snap.get("success"):
            return []
        self.revision = snap.get("revision")
        return list(self.rt.page_controls())

    def text(self) -> tuple[str, str]:
        r = self.rt.execute("read_page", {"max_chars": 30000}, timeout=30)
        return (str(r.get("text") or ""), str(r.get("url") or "")) if r.get("success") else ("", "")

    def press(self, control: dict) -> bool:
        return bool(self.rt.execute("act_by_ref", {"act": "click", "target_ref": control.get("ref"),
                                                    "revision": self.revision}, timeout=40).get("success"))

    def fill(self, control: dict, text: str) -> bool:
        return bool(self.rt.execute("act_by_ref", {"act": "fill", "target_ref": control.get("ref"), "text": text,
                                                    "revision": self.revision}, timeout=40).get("success"))

    def type(self, text: str) -> bool:
        return bool(self.rt.execute("type", {"text": text}, timeout=20).get("success"))

    def scroll(self) -> None:
        self.rt.execute("scroll", {"direction": "down", "times": 5}, timeout=15)

    def key(self, key: str) -> None:
        self.rt.execute("press_key", {"key": key}, timeout=10)

    def address(self) -> str:
        try:
            return str(self.rt.current_address() or "")
        except Exception:  # noqa: BLE001 - unreadable is unknown
            return ""

    def open_first(self, words: str) -> bool:
        """Open the first conversation on the results page whose row holds `words` (a
        subject or sender seen in the list): Gmail's own link on the row (「收件匣 主旨 -
        摘要」), else the result found the way any result on a page is found; checked by
        the address Gmail gives an open conversation."""
        key = _norm(words)
        for c in self.controls():
            name = _norm(c.get("name"))
            if c.get("role") == "link" and " - " in name and (not key or key in name):
                self.press(c)
                self.sleep(2.5)
                if _opened_a_message(self.address()):
                    return True
                break
        found = self.rt.execute("find_candidates", {"query": words, "intent": "open_result"}, timeout=40)
        for cand in (found.get("candidates") or [])[:3] if found.get("success") else []:
            self.rt.execute("act_by_ref", {"act": "click", "candidate_id": cand.get("candidate_id"),
                                           "revision": found.get("revision")}, timeout=40)
            self.sleep(2.5)
            if _opened_a_message(self.address()):
                return True
        return False


def rows_from(controls: list[dict]) -> list[str]:
    """Each conversation on the page, once: a row's checkbox names sender, subject, time
    and text, comma-separated (an unread one first says so)."""
    out: list[str] = []
    for c in controls:
        if c.get("role") != "checkbox":
            continue
        name = _norm(c.get("name"))
        parts = [p for p in re.split(r"\s*[,，]\s*", _UNREAD_RE.sub("", name)) if p]
        if len(parts) >= 3 and name.rstrip(".") not in out:
            out.append(name.rstrip("."))
    return out


def _has_a_list(controls: list[dict]) -> bool:
    """A list of conversations is on the page (Gmail's grid, or a row's own link)."""
    return any(c.get("role") == "datagrid" or (c.get("role") == "link" and " - " in _norm(c.get("name")))
               for c in controls)


def read_list(br: Browser, query: str, account: str = "", *, more: bool = False) -> dict[str, Any]:
    """{ok, empty, total, shown, lines} for one Gmail search, or {ok: False, reason}.

    Gmail's page for a search with no result carries no words at all (measured: the
    toolbar is there, the list is not), so 「nothing matched」 is read from the page:
    the toolbar loaded and no conversation row, on two reads in a row - a list that is
    still coming in must not pass for an empty one."""
    if not br.open(search_url(query, account)):
        return {"ok": False, "reason": "open_failed"}
    state: dict[str, Any] = {}
    rows: list[str] = []
    bare = 0
    for wait in (3.0, 2.5, 2.5, 3.0, 4.0):          # Gmail fills the list in after the first paint
        br.sleep(wait)
        text, url = br.text()
        if signed_out(text, url):
            return {"ok": False, "reason": "login_required"}
        state = list_state(text)
        controls = br.controls()
        rows = rows_from(controls)
        if rows or state["empty"]:
            break
        if named(controls, "select_all", ("button", "checkbox")) is not None and not _has_a_list(controls):
            bare += 1
            if bare >= 2:
                state["empty"] = True
                break
        else:
            bare = 0
    if not state:
        return {"ok": False, "reason": "no_page_text"}
    from app.mail import money_mail

    state["storage"] = money_mail.storage(text)
    if rows:
        rows = _merged(rows, rows_in_text(text))
        if more and len(rows) >= 12:
            # Only the rows on screen are readable; a page of results holds up to 50.
            for _ in range(3):
                br.scroll()
                br.sleep(1.5)
                text, _ = br.text()
                grown = _merged(rows, rows_in_text(text))
                if len(grown) == len(rows):
                    break
                rows = grown
        state["empty"] = False
        state["lines"] = rows
        state["shown"] = state["shown"] or len(rows)
    elif not state["empty"] and not state["lines"]:
        return {"ok": False, "reason": "no_page_text"}
    return {"ok": True, **state}


def _key(row: str) -> str:
    return re.sub(r"[\s,，.]", "", _UNREAD_RE.sub("", row))


def _merged(rows: list[str], more: list[str]) -> list[str]:
    seen = {_key(r) for r in rows}
    out = list(rows)
    for r in more:
        if _key(r) not in seen:
            seen.add(_key(r))
            out.append(r)
    return out


def _bulk_dialog(br: Browser) -> None:
    """Gmail asks once more before acting on every match of a search ("確認大量操作"):
    that answer was already given - the owner chose the search and the action."""
    text, _ = br.text()
    if _BULK_DIALOG_RE.search(text):
        ok = named(br.controls(), "ok", ("button",))
        if ok:
            br.press(ok)
            br.sleep(2.0)


def _already_done(br: Browser, query: str, action: str, label: str, account: str) -> dict[str, Any] | None:
    """The button for the action is not offered (「標示為已讀取」 is missing when the mail is
    read already): when what should be gone is gone, that is done, not a failure."""
    left = read_list(br, leftover_query(query, action, label), account)
    if left.get("ok") and left.get("empty"):
        return {"ok": True, "verified": True, "before": 0, "left": 0, "already": True}
    return None


DESTRUCTIVE = ("trash", "spam")
_ADDRESS_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def account_shown(br: Browser) -> str:
    """The mailbox this Gmail tab is: Gmail writes its address into the tab's own title.
    "" when the title names none, or more than one."""
    try:
        title = str(br.rt.execute("get_current_url", {}, timeout=10).get("title") or "")
    except Exception:  # noqa: BLE001
        title = ""
    found = {m.casefold() for m in _ADDRESS_RE.findall(title)}
    return next(iter(found)) if len(found) == 1 else ""


def account_gate(br: Browser, account: str) -> dict[str, Any] | None:
    """Before mail is thrown away, reported or unsubscribed: the mailbox in front must be
    the one the owner's yes named. None when it is; otherwise the failure to return.
    (The first signed-in account, 「u/0」, is whichever profile's window came up - it named
    no mailbox, and a yes to it authorized none: P0 audit, 2026-11-30.)"""
    want = str(account or "").strip().casefold()
    shown = account_shown(br)
    if "@" not in want:
        return {"ok": False, "reason": "mail_account_not_named", "shown": shown}
    if not shown:
        return {"ok": False, "reason": "mail_account_unreadable"}
    if shown != want:
        return {"ok": False, "reason": "wrong_mail_account", "shown": shown}
    context = getattr(br.rt, "authorization_context", None)
    if context is None:
        return None                                  # a stand-in runtime: nothing to bind
    try:
        from app.browser import task_binding
        from app.safety import action_authorization as aa

        ctx = context()
        decided = aa.decide(ctx, aa.PRESS, attended=True,
                            expected={"name": want, "kind": "person", "named_by_owner": True})
        if decided.get("state") == aa.REFUSE:
            return {"ok": False, "reason": decided.get("reason") or "mail_account_unreadable",
                    "message": decided.get("message") or ""}
        task_binding.mark_consequential(ctx.task, "mail")
        # The owner's yes named this mailbox and this action: the presses of this one
        # action, in this window, for a few minutes.
        aa.grant(ctx.task, {**decided["proposal"], "button": "", "scope": "mail_action"},
                 source="owner_confirmation", ttl_s=300.0, uses=8, void_on_input=False)
    except Exception:  # noqa: BLE001 - without a grant the press itself is refused
        pass
    return None


def organize(br: Browser, query: str, action: str, *, label: str = "", account: str = "",
             every_match: bool = True) -> dict[str, Any]:
    """Select what the search finds and do one thing to it, then search again to see it
    was done. {ok, verified, before, left} or {ok: False, reason}."""
    if action not in ACTIONS:
        return {"ok": False, "reason": "unknown_action"}
    if action in ("label", "move") and not str(label or "").strip():
        return {"ok": False, "reason": "missing_label"}
    before = read_list(br, query, account)
    if not before.get("ok"):
        return before
    if before["empty"]:
        return {"ok": True, "verified": True, "before": 0, "left": 0, "nothing": True}
    if action in DESTRUCTIVE:
        refused = account_gate(br, account)
        if refused:
            return refused
    if action in ("label", "move"):
        # In Gmail's label menu a label every selected mail already has is a TICKED box, and
        # pressing it takes the label off (measured: the second run removed it from both).
        done = _already_done(br, query, action, label, account)
        if done:
            return done
        if not br.open(search_url(query, account)):
            return {"ok": False, "reason": "open_failed"}
        br.sleep(4.0)
    controls = br.controls()
    box = named(controls, "select_all", ("button", "checkbox"))
    if not box:
        return {"ok": False, "reason": "select_all_not_found"}
    br.press(box)
    br.sleep(1.2)
    controls = br.controls()
    if named(controls, "trash", ("button",)) is None:
        # Gmail keeps a selection across searches (measured: the mail labelled a moment ago
        # was still ticked), so the box just UNticked everything - tick it again.
        box = named(controls, "select_all", ("button", "checkbox"))
        if box:
            br.press(box)
            br.sleep(1.2)
            controls = br.controls()
        if named(controls, "trash", ("button",)) is None:
            return {"ok": False, "reason": "select_all_not_found"}
    all_matches = False
    if every_match:
        link = next((c for c in controls if _SELECT_EVERY_MATCH_RE.match(_norm(c.get("name")))), None)
        if link:
            all_matches = True
            br.press(link)
            br.sleep(1.2)
            controls = br.controls()
    if action == "star":
        more = named(controls, "more", ("button",))
        if not more or not br.press(more):
            return _already_done(br, query, action, label, account) or {"ok": False, "reason": "action_not_found"}
        br.sleep(1.0)
        item = named(br.controls(), "star", ("menuitem", "button"))
        if not item or not br.press(item):
            return _already_done(br, query, action, label, account) or {"ok": False, "reason": "action_not_found"}
    elif action in ("label", "move"):
        opener = named(controls, action, ("button",))
        if not opener or not br.press(opener):
            return _already_done(br, query, action, label, account) or {"ok": False, "reason": "action_not_found"}
        br.sleep(1.2)
        br.type(label)                          # the menu opens with its search box focused
        br.sleep(1.2)
        controls = br.controls()
        want = _norm(label)
        existing = next((c for c in controls if c.get("role") in _PRESSABLE and _norm(c.get("name")) == want), None)
        # A label not there yet: the menu offers 「"名字" (建立新的)」, which opens Gmail's own
        # 「新標籤」 window (name field, 建立 / 取消); creating it there also applies it.
        create = None if existing else next(
            (c for c in controls if c.get("role") in _PRESSABLE and want in _norm(c.get("name"))
             and re.search(r"建立|新增|Create|创建", _norm(c.get("name")))), None)
        item = existing or create
        if not item or not br.press(item):
            br.key("Escape")
            return {"ok": False, "reason": "label_not_found"}
        br.sleep(1.5)
        controls = br.controls()
        if create is not None:
            field = next((c for c in controls if c.get("role") == "edit"
                          and re.search(r"標籤名稱|label name|标签名称", _norm(c.get("name")), re.I)), None)
            make = named(controls, "create", ("button",))
            if field is None or make is None:
                br.key("Escape")
                return {"ok": False, "reason": "label_not_found"}
            br.fill(field, label)
            br.press(make)
            br.sleep(2.0)
        else:
            apply = named(controls, "apply", ("button", "menuitem"))
            if apply:
                br.press(apply)
    else:
        button = named(controls, action, ("button",))
        if not button or not br.press(button):
            return _already_done(br, query, action, label, account) or {"ok": False, "reason": "action_not_found"}
    br.sleep(1.5)
    _bulk_dialog(br)
    left: dict[str, Any] = {}
    for wait in (2.0, 3.0, 4.0):
        br.sleep(wait)
        left = read_list(br, leftover_query(query, action, label), account)
        if left.get("ok") and left.get("empty"):
            break
    return {"ok": True, "verified": bool(left.get("ok") and left.get("empty")),
            "before": before.get("total") or before.get("shown") or len(before.get("lines") or []),
            "before_more": bool(before.get("more_than_shown")),
            # Gmail's 「select every match」 was pressed: every match was acted on, more
            # than the rows on screen, whose count is not a total (19 of 1,470).
            "all_matches": all_matches,
            "left": 0 if left.get("empty") else (left.get("total") or left.get("shown") or None)}


def read_message(br: Browser, query: str, words: str, account: str = "") -> dict[str, Any]:
    """Open the conversation the search finds whose list line holds `words`, and read it."""
    lst = read_list(br, query, account)
    if not lst.get("ok"):
        return lst
    if lst["empty"]:
        return {"ok": False, "reason": "no_mail"}
    if not br.open_first(words[:60]):
        return {"ok": False, "reason": "message_not_opened"}
    br.sleep(1.5)
    text, url = br.text()
    return {"ok": bool(text), "text": text, "url": url} if text else {"ok": False, "reason": "no_page_text"}


def unsubscribe(br: Browser, query: str, words: str = "", account: str = "") -> dict[str, Any]:
    """Gmail's own 「取消訂閱」 on a message from that sender, and its confirmation. A
    sender that only offers its own website is said, never visited."""
    opened = read_message(br, query, words, account)
    if not opened.get("ok"):
        return opened
    refused = account_gate(br, account)
    if refused:
        return refused
    first = named(br.controls(), "unsubscribe", ("button", "link"))
    if not first:
        return {"ok": False, "reason": "no_unsubscribe_offered"}
    br.press(first)
    br.sleep(1.5)
    controls = br.controls()
    confirm = next((c for c in controls if c is not first and c.get("ref") != first.get("ref")
                    and named([c], "unsubscribe", ("button",))), None)
    if not confirm:
        if named(controls, "go_to_website", ("button", "link")):
            br.key("Escape")
            return {"ok": False, "reason": "needs_website"}
        text, _ = br.text()
        if _UNSUBSCRIBED_RE.search(text):
            return {"ok": True, "verified": True}
        return {"ok": False, "reason": "confirm_not_found"}
    br.press(confirm)
    br.sleep(2.0)
    text, _ = br.text()
    gone = named(br.controls(), "unsubscribe", ("button", "link")) is None
    return {"ok": True, "verified": bool(_UNSUBSCRIBED_RE.search(text)) or gone}
