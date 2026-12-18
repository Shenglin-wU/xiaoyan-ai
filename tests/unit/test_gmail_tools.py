"""Gmail in the owner's Chrome (2026-11-06): searched, sorted and checked by searching
again. Over a fake Gmail page; the live run on a real Gmail comes later
(tests/integration/test_gmail_live.py)."""

from __future__ import annotations

import re

import pytest

from app.mail import gmail


# ── a fake Gmail behind the one browser runtime ─────────────────────────────────
class FakeGmail:
    def __init__(self, mails, *, select_box=True):
        self.mails = mails
        self.query = ""
        self.selected = False
        self.every = False
        self.menu = ""            # "label" / "move" / "more"
        self.typed = ""
        self.picked = ""
        self.select_box = select_box
        self.pressed: list[str] = []
        self.opened = ""

    # Gmail's search, small: category: / in:inbox / is:unread / is:read / -label: / -is:starred / from:
    def matches(self, query):
        q = query.replace("(", " ").replace(")", " ")
        out = []
        for m in self.mails:
            if m.get("trash"):
                continue
            ok = True
            for tok in q.split():
                if tok.startswith("category:"):
                    ok &= m.get("cat") == tok.split(":", 1)[1]
                elif tok == "in:inbox":
                    ok &= m.get("inbox", True)
                elif tok == "is:unread":
                    ok &= m.get("unread", False)
                elif tok == "is:read":
                    ok &= not m.get("unread", False)
                elif tok.startswith("-label:"):
                    ok &= tok.split(":", 1)[1] not in m.get("labels", [])
                elif tok == "-is:starred":
                    ok &= not m.get("starred")
                elif tok.startswith("from:"):
                    ok &= tok.split(":", 1)[1] in m["sender"]
            if ok:
                out.append(m)
        return out

    # The tab's own title names the mailbox (what gmail.account_shown reads).
    title = "收件匣 - owner@example.com - Gmail - Google Chrome"

    def execute(self, action, payload=None, timeout=30):
        if action == "get_current_url":
            return {"success": True, "title": self.title}
        payload = payload or {}
        if action == "open_url":
            from urllib.parse import unquote

            url = payload["url"]
            self.query = unquote(url.split("#search/", 1)[1]) if "#search/" in url else "in:inbox"
            self.selected = self.every = False
            self.menu = self.typed = ""
            return {"success": True}
        if action == "read_page":
            found = self.matches(self.query)
            if self.opened:
                return {"success": True, "text": f"{self.opened}\n內文：您的訂單已出貨", "url": "u"}
            # As measured on the real Gmail: an empty search has no words in the list at all.
            text = "「收件匣」中有 79 封未讀郵件\n79\n標籤"
            if found:
                text += "\n" + "\n".join(f"{m['sender']}\n{m['subject']}" for m in found)
            if self.every and self.menu == "bulk":
                text += "\n確認大量操作"
            return {"success": True, "text": text, "url": "https://mail.google.com/mail/u/0/"}
        if action == "snapshot":
            return {"success": True, "revision": 7}
        if action == "type":
            self.typed += payload["text"]
            return {"success": True}
        if action == "press_key":
            self.menu = ""
            return {"success": True}
        if action == "act_by_ref" and payload.get("act") == "fill":
            self.filled = payload.get("text")
            return {"success": True}
        if action == "act_by_ref":
            return self.press(payload.get("target_ref") or payload.get("candidate_id"))
        if action == "find_candidates":
            found = self.matches(self.query)
            return {"success": True, "revision": 1,
                    "candidates": [{"candidate_id": f"msg{i}", "name": m["subject"]} for i, m in enumerate(found)]}
        return {"success": False}

    def current_address(self):
        return "https://mail.google.com/mail/u/0/#search/x/FMfcgzQXJWZsabcdefghij" if self.opened else ""

    def page_controls(self):
        c = []
        if self.select_box:
            c.append({"ref": "sel", "role": "button", "name": "選取"})
        if self.selected and not self.every:
            n = len(self.matches(self.query))
            c.append({"ref": "every", "role": "link", "name": f"選取所有「搜尋結果」中的 {n} 個會話群組"})
        for i, m in enumerate(self.matches(self.query)):
            flag = "未讀取" if m.get("unread") else "已讀取"
            c.append({"ref": f"row{i}", "role": "checkbox",
                      "name": f"{flag}， {m['sender']}, {m['subject']}, 下午1:16, 摘要."})
            c.append({"ref": f"msg{i}", "role": "link", "name": f"收件匣 {m['subject']}  -  摘要"})
        c += [{"ref": "archive", "role": "button", "name": "封存"},
              {"ref": "trash", "role": "button", "name": "刪除"},
              {"ref": "read", "role": "button", "name": "標示為已讀"},
              {"ref": "label", "role": "button", "name": "標籤"},
              {"ref": "more", "role": "button", "name": "更多選項"}]
        if self.menu == "more":
            c.append({"ref": "star", "role": "menuitem", "name": "加上星號"})
        if self.menu == "label":
            known = {lab for m in self.mails for lab in m.get("labels", [])}
            for lab in sorted(known):
                if self.typed in lab:
                    c.append({"ref": f"lab:{lab}", "role": "checkbox", "name": lab})
            if self.typed and self.typed not in known:
                c.append({"ref": f"new:{self.typed}", "role": "menuitem", "name": f'"{self.typed}" (建立新的)'})
        if self.menu == "new_label":
            c += [{"ref": "name_field", "role": "edit", "name": "請輸入新的標籤名稱："},
                  {"ref": "cancel", "role": "button", "name": "取消"},
                  {"ref": "create", "role": "button", "name": "建立"}]
            if self.picked:
                c.append({"ref": "apply", "role": "button", "name": "套用"})
        if self.menu == "bulk":
            c.append({"ref": "ok", "role": "button", "name": "確定"})
        if self.opened:
            c.append({"ref": "unsub", "role": "button", "name": "取消訂閱"})
        return c

    def _apply(self, fn):
        for m in self.matches(self.query):
            fn(m)

    def press(self, ref):
        self.pressed.append(ref)
        if ref.startswith("msg"):
            self.opened = self.matches(self.query)[int(ref[3:])]["subject"]
            return {"success": True}
        if ref == "sel":
            self.selected = True
        elif ref == "every":
            self.every = True
        elif ref == "archive":
            self._apply(lambda m: m.update(inbox=False))
        elif ref == "trash":
            if self.every:
                self.menu = "bulk"     # Gmail's own 確認大量操作 before acting on all
                return {"success": True}
            self._apply(lambda m: m.update(trash=True))
        elif ref == "ok":
            self._apply(lambda m: m.update(trash=True))
            self.menu = ""
        elif ref == "read":
            self._apply(lambda m: m.update(unread=False))
        elif ref == "label":
            self.menu = "label"
        elif ref == "more":
            self.menu = "more"
        elif ref == "star":
            self._apply(lambda m: m.update(starred=True))
        elif ref.startswith("lab:"):
            self.picked = ref.split(":", 1)[1]
        elif ref.startswith("new:"):
            self.picked, self.menu = ref.split(":", 1)[1], "new_label"
        elif ref == "name_field":
            pass
        elif ref == "create":
            # Gmail creates the label and puts it on the selected mail.
            self._apply(lambda m: m.setdefault("labels", []).append(self.picked))
            self.menu = ""
        elif ref == "apply":
            self._apply(lambda m: m.setdefault("labels", []).append(self.picked))
        return {"success": True}


def _mails():
    return [{"sender": "蝦皮購物", "subject": "雙11 優惠", "cat": "promotions", "unread": True},
            {"sender": "momo", "subject": "限時折扣", "cat": "promotions", "unread": True},
            {"sender": "老闆", "subject": "明天開會", "cat": "primary", "unread": True}]


_REAL_BROWSER = gmail.Browser


def _br(fake):
    return _REAL_BROWSER(rt=fake, sleep=lambda s: None)


# ── what a results page says ─────────────────────────────────────────────────────
@pytest.mark.parametrize("text, total, shown", [
    ("第 1 - 50 列，共 1,234 列", 1234, 50),
    ("1–50 of 1,234", 1234, 50),
    ("1–50 of many", None, 50),
])
def test_the_count_is_read_from_the_page(text, total, shown):
    s = gmail.list_state(text)
    assert s["total"] == total and s["shown"] == shown


def test_an_empty_search_and_a_sign_in_page_are_told_apart():
    assert gmail.list_state("沒有符合搜尋條件的郵件。")["empty"]
    assert gmail.list_state("No messages matched your search.")["empty"]
    assert gmail.signed_out("選擇帳戶 以繼續使用 Gmail")
    assert gmail.signed_out("", "https://accounts.google.com/signin")


def test_what_must_be_gone_after_each_action():
    assert gmail.leftover_query("category:promotions", "archive") == "(category:promotions) in:inbox"
    assert gmail.leftover_query("from:a", "read").endswith("is:unread")
    assert gmail.leftover_query("from:a", "label", "電子 報") == "(from:a) -label:電子-報"
    assert gmail.leftover_query("from:a", "trash") == "(from:a)"


def test_an_account_is_a_number_or_an_address():
    assert gmail.base("") == "https://mail.google.com/mail/u/0/"
    assert gmail.base("me@gmail.com").endswith("/u/me@gmail.com/")
    assert gmail.base("../evil") == "https://mail.google.com/mail/u/0/"


# ── sorting, checked by searching again ──────────────────────────────────────────
def test_archive_every_match_and_check_it():
    fake = FakeGmail(_mails())
    out = gmail.organize(_br(fake), "category:promotions", "archive")
    assert out["ok"] and out["verified"] and out["before"] == 2
    assert [m["inbox"] for m in fake.mails if m["cat"] == "promotions"] == [False, False]
    assert fake.mails[2].get("inbox", True), "the boss's mail stays"
    assert "every" in fake.pressed


def test_trash_answers_gmails_own_bulk_question():
    fake = FakeGmail(_mails())
    out = gmail.organize(_br(fake), "category:promotions", "trash", account="owner@example.com")
    assert out["verified"] and "ok" in fake.pressed
    assert not fake.mails[2].get("trash")


def test_a_new_label_is_made_and_applied():
    fake = FakeGmail(_mails())
    out = gmail.organize(_br(fake), "category:promotions", "label", label="購物")
    assert out["verified"]
    assert all("購物" in m.get("labels", []) for m in fake.mails if m["cat"] == "promotions")


def test_star_through_the_more_menu_and_mark_read():
    fake = FakeGmail(_mails())
    assert gmail.organize(_br(fake), "from:老闆", "star")["verified"]
    assert gmail.organize(_br(fake), "category:promotions", "read")["verified"]
    assert fake.mails[2]["starred"] and fake.mails[2]["unread"]


def test_nothing_is_touched_without_the_select_box():
    fake = FakeGmail(_mails(), select_box=False)
    out = gmail.organize(_br(fake), "category:promotions", "archive")
    assert not out["ok"] and out["reason"] == "select_all_not_found"
    assert all(m.get("inbox", True) for m in fake.mails)


def test_an_empty_search_does_nothing_and_says_so():
    fake = FakeGmail(_mails())
    out = gmail.organize(_br(fake), "category:social", "archive")
    assert out["ok"] and out.get("nothing") and fake.pressed == []


def test_a_message_is_opened_and_read():
    fake = FakeGmail(_mails())
    out = gmail.read_message(_br(fake), "from:蝦皮", "雙11")
    assert out["ok"] and "已出貨" in out["text"]


def test_unsubscribe_without_a_confirm_button_is_not_claimed():
    fake = FakeGmail(_mails())
    out = gmail.unsubscribe(_br(fake), "from:蝦皮", account="owner@example.com")
    assert not out.get("verified")


# ── the tools ────────────────────────────────────────────────────────────────────
@pytest.fixture
def owner_asked(monkeypatch):
    from app.agent import turn_context

    turn_context.set_owner_text("幫我把 Gmail 的廣告信都封存")
    yield
    turn_context.set_owner_text("")


def test_the_tools_never_open_mail_nobody_asked_about(monkeypatch):
    from app.agent import turn_context
    from app.tools import mail

    turn_context.set_owner_text("幫我查明天天氣")
    res = mail._list({"query": "in:inbox"})
    assert not res.success and res.error_type == "mail_not_asked"


def test_the_organize_tool_reports_what_was_checked(monkeypatch, owner_asked):
    from app.tools import mail

    fake = FakeGmail(_mails())
    monkeypatch.setattr(gmail, "Browser", lambda: _br(fake))
    res = mail._organize({"query": "category:promotions", "action": "archive"})
    assert res.success and res.verified and "2 封" in res.summary and "封存" in res.summary


def test_the_list_tool_gives_the_lines(monkeypatch, owner_asked):
    from app.tools import mail

    fake = FakeGmail(_mails())
    monkeypatch.setattr(gmail, "Browser", lambda: _br(fake))
    res = mail._list({"query": "category:promotions"})
    assert res.success and res.data["shown"] == 2 and any("蝦皮購物" in l for l in res.data["lines"])


def test_sorting_runs_and_throwing_away_asks():
    from app.agent import safety

    assert not safety.evaluate("gmail_organize", {"query": "subject:付款通知", "action": "archive"})["requires_confirmation"]
    v = safety.evaluate("gmail_organize", {"query": "category:promotions", "action": "trash"})
    assert v["requires_confirmation"] and "垃圾桶" in v["summary"] and "category:promotions" in v["summary"]
    assert safety.evaluate("gmail_organize", {"query": "x", "action": "spam"})["requires_confirmation"]
    assert safety.evaluate("gmail_unsubscribe", {"query": "from:x@y.com"})["requires_confirmation"]
    assert not safety.evaluate("gmail_list", {"query": "付款"})["requires_confirmation"]


@pytest.mark.parametrize("said, want", [
    ("幫我整理 Gmail", True), ("把信箱裡的廣告信都封存", True), ("幫我退訂那些電子報", True),
    ("我相信你", False), ("信用卡帳單幾號繳", False),
])
def test_mail_words_bring_the_mail_tools(said, want):
    from app.agent import tool_selection

    assert ("mail" in tool_selection.select_families(said)) is want


# ── invoices found in mail ───────────────────────────────────────────────────────
def test_invoices_read_from_mail_go_to_the_sheet(tmp_path, monkeypatch):
    from app.tools import invoices

    monkeypatch.setattr(invoices, "_lottery", lambda invs: {i["number"]: "沒中" for i in invs})
    res = invoices._to_sheet({"invoices": [
        {"number": "AB-12345678", "date": "115/10/05", "total": "1,234 元", "seller": "04595257",
         "items": "咖啡、蛋糕", "source": "全家 電子發票開立通知"},
        {"number": "AB12345678", "date": "2026-10-05", "total": 1234},      # the same invoice again
        {"number": "看不出來", "date": "2026-10-05", "total": 5}],
        "save_to": str(tmp_path / "發票.xlsx")})
    assert res.success and res.verified, res.error_message
    assert res.data["total"] == 1234 and len(res.data["invoices"]) == 1
    assert "不完整" in res.summary
    from openpyxl import load_workbook

    ws = load_workbook(res.data["local_path"]).active
    row = [c.value for c in ws[2]]
    assert row[1] == "AB12345678" and row[2] == "04595257" and row[6] == "全家 電子發票開立通知"
    assert re.match(r"2026-10-05", str(row[0]))


def test_rows_read_and_unread_are_both_seen():
    """Measured: an unread row says 未讀取 first, a read one starts with the sender."""
    rows = gmail.rows_from([
        {"role": "checkbox", "name": "未讀取， 我, 小言測試 二（可刪）, 下午1:16, 這是第二封."},
        {"role": "checkbox", "name": "我 , 小言測試 一（可刪） , 下午1:16 , 這是第一封."},
        {"role": "checkbox", "name": ""},
        {"role": "checkbox", "name": "於下方標籤底下建立巢狀標籤："}])
    assert len(rows) == 2 and rows[1].startswith("我 , 小言測試 一")


def test_a_list_on_the_page_is_never_read_as_empty():
    assert gmail._has_a_list([{"role": "datagrid", "name": ""}])
    assert gmail._has_a_list([{"role": "link", "name": "收件匣 主旨  -  摘要"}])
    assert not gmail._has_a_list([{"role": "button", "name": "選取"}])


def test_a_label_every_mail_already_has_is_not_pressed_off():
    mails = _mails()
    for m in mails:
        m["labels"] = ["購物"]
    fake = FakeGmail(mails)
    out = gmail.organize(_br(fake), "category:promotions", "label", label="購物")
    assert out["verified"] and out.get("already") and "label" not in fake.pressed


def test_an_unread_folder_count_comes_from_gmails_sidebar():
    """Measured: the results page shows no readable total; the sidebar says
    「「促銷內容」中有 1470 封未讀郵件」."""
    s = gmail.list_state("「收件匣」中有 79 封未讀郵件\n79\n「促銷內容」中有 1470 封未讀郵件 含有選單\n1,470")
    assert s["unread_by_folder"] == {"收件匣": 79, "促銷內容": 1470}
    assert gmail.unread_total("category:promotions is:unread", s["unread_by_folder"]) == 1470
    assert gmail.unread_total("is:unread in:inbox", s["unread_by_folder"]) == 79
    assert gmail.unread_total("category:promotions is:unread from:shopee", s["unread_by_folder"]) is None
    assert gmail.unread_total("category:promotions", s["unread_by_folder"]) is None


def test_rows_are_read_from_the_page_text_too():
    text = ("標籤\n未讀取， 蝦皮購物 , 雙11 , 下午12:01 , 加碼送.\n收件匣 雙11 - 加碼送\n2026年11月6日週五 下午12:01\n"
            "我 , 小言測試 一（可刪） , 下午1:16 , 測試信.")
    assert gmail.rows_in_text(text) == ["未讀取， 蝦皮購物 , 雙11 , 下午12:01 , 加碼送", "我 , 小言測試 一（可刪） , 下午1:16 , 測試信"]
    assert gmail._merged(["未讀取， 蝦皮購物, 雙11, 下午12:01, 加碼送"], gmail.rows_in_text(text))[1].startswith("我")
