"""Gmail tools over app/mail/gmail.py: look through the owner's mail, read one, sort it
(archive / read / label / star / trash / spam) and unsubscribe - all in their own signed-in
Chrome, chosen by Gmail's own search, each change checked by searching again.

Hidden from the model until checked on a real Gmail (tests/integration/test_gmail_live.py;
owner, 2026-11-06: 「先寫程式，之後再測」).
"""

from __future__ import annotations

from app.mail import gmail
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_WHY = {"login_required": "Chrome 裡的 Gmail 是登出狀態，請先登入，登入後跟我說一聲。",
        "open_failed": "打不開 Gmail。",
        "no_page_text": "Gmail 打開了，但讀不到內容（可能還在載入）。",
        "no_mail": "這個搜尋找不到信。",
        "message_not_opened": "找到信了，但沒能打開它。",
        "select_all_not_found": "找不到 Gmail 的「全選」框，所以沒有動任何信。",
        "action_not_found": "找不到 Gmail 上那個按鈕，所以沒有動任何信。",
        "label_not_found": "找不到那個標籤，也沒辦法新建，所以沒有動任何信。",
        "missing_label": "要加哪個標籤？",
        "unknown_action": "要對這些信做什麼？（封存、標成已讀、加標籤、加星號、移到垃圾桶）",
        "no_unsubscribe_offered": "這封信 Gmail 沒有提供「取消訂閱」，要退訂得去寄件者的網站。",
        "needs_website": "這個寄件者要到它自己的網站才能退訂，我沒有幫你開那個網站。",
        "confirm_not_found": "按了取消訂閱，但沒看到確認的按鈕，不確定有沒有退成。",
        "mail_not_asked": "沒有使用者要求看信，我不會打開他的信箱。"}


def _available() -> bool:
    return True


def _owner_asked() -> bool:
    from app.agent import turn_context

    return turn_context.owner_asked_about_mail()


def _fail(reason: str) -> ToolResult:
    return results.fail(reason, _WHY.get(reason, f"Gmail 這一步沒做成（{reason}）。"))


def _account_refusal(done: dict) -> ToolResult | None:
    """Mail is thrown away or unsubscribed only in the mailbox the owner's yes named."""
    reason, shown = str(done.get("reason") or ""), str(done.get("shown") or "")
    if reason == "mail_account_not_named":
        return results.fail(reason, ("這個動作要先知道是哪個信箱：" + (f"現在這個 Gmail 分頁是 {shown}；" if shown else "")
                                     + "請把信箱地址放進 account 再做一次（會再問使用者一次，問題裡會寫出信箱）。"),
                            data={"shown_account": shown})
    if reason == "wrong_mail_account":
        return results.fail(reason, f"現在這個 Gmail 分頁是 {shown}，不是同意時的那個信箱，所以沒有動任何信。",
                            data={"shown_account": shown})
    if reason == "mail_account_unreadable":
        return results.fail(reason, "讀不到這個 Gmail 分頁是哪個信箱，沒辦法確認是不是你同意的那個，所以沒有動任何信。")
    if done.get("message"):
        return results.fail(reason or "account_not_verified", str(done["message"]))
    return None


def _list(payload: dict) -> ToolResult:
    if not _owner_asked():
        return _fail("mail_not_asked")
    query = str(payload.get("query") or "in:inbox")
    lst = gmail.read_list(gmail.Browser(), query, payload.get("account") or "", more=True)
    if not lst.get("ok"):
        return _fail(lst.get("reason", "open_failed"))
    if lst["empty"]:
        return results.ok(f"Gmail 裡沒有符合「{query}」的信。", {"query": query, "count": 0, "lines": []},
                          executed=True, verified=True, verification_evidence=["gmail_search_empty"])
    from app.browser import page_privacy

    text, masked = page_privacy.redact("\n".join(lst["lines"][:120]))
    total = lst.get("total")
    if total is None:
        total = gmail.unread_total(query, lst.get("unread_by_folder") or {})
    shown = lst.get("shown") or len(lst["lines"])
    if total is not None:
        count = f"共 {total:,} 封，清單裡是最新的 {shown} 封"
    else:
        count = (f"畫面上讀到最新的 {shown} 封；Gmail 沒有顯示總共幾封，所以不要說成總數"
                 "（可以說「最近的 {shown} 封裡」）").replace("{shown}", str(shown))
    return results.ok(
        f"Gmail 搜尋「{query}」：{count}。清單在 data.lines，每一行是一封信："
        "「未讀取」（未讀才有）、寄件者、主旨、時間、摘要。請從這些行整理給使用者，或用它們決定要怎麼整理。",
        {"query": query, "count": total, "shown": shown, "unread_by_folder": lst.get("unread_by_folder") or {},
         "lines": text.splitlines(), "redacted_segments": masked},
        executed=True, verified=True, verification_evidence=["gmail_search_read"])


def _read(payload: dict) -> ToolResult:
    if not _owner_asked():
        return _fail("mail_not_asked")
    query = str(payload.get("query") or "in:inbox")
    got = gmail.read_message(gmail.Browser(), query, str(payload.get("match") or ""), payload.get("account") or "")
    if not got.get("ok"):
        return _fail(got.get("reason", "message_not_opened"))
    from app.browser import page_privacy

    text, masked = page_privacy.redact(got["text"][:20000])
    return results.ok("已打開並讀了這封信（內容在 data.text）。", {"text": text, "redacted_segments": masked},
                      executed=True, verified=True, verification_evidence=["gmail_message_read"])


def _organize(payload: dict) -> ToolResult:
    if not _owner_asked():
        return _fail("mail_not_asked")
    query = str(payload.get("query") or "").strip()
    action = str(payload.get("action") or "")
    if not query:
        return results.fail("missing_query", "要整理哪些信？給我 Gmail 的搜尋條件（例如 category:promotions）。")
    label = str(payload.get("label") or "")
    done = gmail.organize(gmail.Browser(), query, action, label=label, account=payload.get("account") or "",
                          every_match=bool(payload.get("every_match", True)))
    if not done.get("ok"):
        return _account_refusal(done) or _fail(done.get("reason", "action_not_found"))
    what = gmail.WORDS[action] + (f"「{label}」" if action in ("label", "move") else "")
    if done.get("nothing"):
        return results.ok(f"Gmail 裡沒有符合「{query}」的信，不用{what}。", {**done, "query": query},
                          executed=False, verified=True, verification_evidence=["gmail_search_empty"])
    if done.get("already"):
        return results.ok(f"Gmail 裡符合「{query}」的信本來就已經{what}了，不用再做。", {**done, "query": query},
                          executed=False, verified=True, verification_evidence=["gmail_search_after_empty"])
    n = done.get("before")
    if done.get("all_matches"):
        many = f"全部（至少 {n:,} 封）" if n else "全部"
    else:
        many = f"{n:,} 封" + ("以上" if done.get("before_more") else "") if n else "這些"
    undo = {"trash": "（30 天內可以從垃圾桶救回）", "spam": "（可以從垃圾郵件匣救回）"}.get(action, "")
    if done["verified"]:
        text = f"已把 Gmail 裡符合「{query}」的 {many}信{what}，再搜一次確認都處理好了{undo}。"
    else:
        left = done.get("left")
        text = (f"按了「{what}」，但再搜一次還有 {left} 封沒處理到，" if left else
                f"按了「{what}」，但再搜一次沒能確認結果，") + "可能要再做一次或到 Gmail 看一下。"
    return results.ok(text, {**done, "query": query, "action": action}, executed=True,
                      verified=bool(done["verified"]),
                      verification_evidence=["gmail_search_after_empty"] if done["verified"] else [])


def _subscriptions(payload: dict) -> ToolResult:
    """Receipts, renewals and trial endings in the owner's mail, grouped by who charges."""
    if not _owner_asked():
        return _fail("mail_not_asked")
    from app.mail import money_mail

    lst = gmail.read_list(gmail.Browser(), money_mail.SUBSCRIPTION_QUERY, payload.get("account") or "", more=True)
    if not lst.get("ok"):
        return _fail(lst.get("reason", "open_failed"))
    found = money_mail.subscriptions([] if lst["empty"] else lst.get("lines") or [])
    if not found:
        return results.ok("最近一年的信裡沒看到定期扣款、續訂或試用的通知（只看得到 Gmail 收到的；"
                          "App Store、Google Play 的訂閱如果沒寄信，要到那邊的「訂閱」頁看）。",
                          {"subscriptions": [], "rows_read": len(lst.get("lines") or [])},
                          executed=True, verified=True, verification_evidence=["gmail_search_read"])
    lines = []
    for s in found[:15]:
        money = f"，金額 {'、'.join(s['amounts'])}" if s["amounts"] else ""
        when = f"，最近一封 {s['last']}" if s["last"] else ""
        seen = (f"{s['months_seen']} 個月都有通知" if s["months_seen"] >= 2 else f"{s['mails']} 封通知")
        lines.append(f"{s['service']}：{s['kind']}（{seen}{money}{when}）")
    return results.ok(
        "從 Gmail 裡的收據、續訂和試用通知，找到這些可能每期都在扣錢的服務：" + "；".join(lines) + "。"
        "回覆時照這個順序說，試用快到期的先講；金額只講信裡寫的。不要說已經取消了：小言不會幫他取消付款，"
        "要停掉得到那個服務自己的帳號設定，或手機的 App Store／Google Play「訂閱」頁；"
        "他要的話可以幫他打開那個服務的網站。這只看得到有寄信的扣款，信用卡帳單才是完整的。",
        {"subscriptions": found, "rows_read": len(lst.get("lines") or [])},
        executed=True, verified=True, verification_evidence=["gmail_search_read"])


def _space(payload: dict) -> ToolResult:
    """What fills the owner's Gmail: how full the account is and the largest mails."""
    if not _owner_asked():
        return _fail("mail_not_asked")
    from app.browser import page_privacy
    from app.mail import money_mail

    br, account = gmail.Browser(), payload.get("account") or ""
    storage = _account_storage(br, account)
    buckets = []
    for query, words in money_mail.SIZE_QUERIES:
        lst = gmail.read_list(br, query, account)
        if not lst.get("ok"):
            if not buckets:
                return _fail(lst.get("reason", "open_failed"))
            break
        storage = storage or lst.get("storage") or {}
        rows = [] if lst["empty"] else (lst.get("lines") or [])
        text, _masked = page_privacy.redact("\n".join(rows[:8]))
        buckets.append({"query": query, "size": words, "count": len(rows), "more": len(rows) >= 12,
                        "examples": text.splitlines()})
    full, advice = "", ""
    if storage.get("used") or storage.get("percent") is not None:
        of = f" / {storage['total']}" if storage.get("total") else ""
        pct = f"（{storage['percent']}%）" if storage.get("percent") is not None else ""
        full = f"Google 帳號空間已用 {storage.get('used', '')}{of}{pct}".replace("已用 （", "已用（") + "。"
    parts_seen = storage.get("parts") or []
    if parts_seen:
        full += "其中" + "、".join(f"{p['name']} {p['gb']:g} GB" for p in parts_seen) + "。"
        if parts_seen[0]["name"] != "Gmail":
            advice = (f"最佔空間的是{parts_seen[0]['name']}，不是信；只清信騰不出多少，要先跟他說這點，"
                      f"想多出空間要整理{parts_seen[0]['name']}。")
    if storage.get("percent") is not None and storage["percent"] < 85:
        advice += "空間還沒滿；如果他是收不到信，原因多半不是空間，請他看垃圾郵件匣或寄件人那邊。"
    sizes = [f"{b['size']}的信 {'至少 ' if b['more'] else ''}{b['count']} 封" for b in buckets if b["count"]]
    text = full + ("最大的信：" + "、".join(sizes) + "。" if sizes else "沒有超過 5 MB 的信。") + advice
    text += ("Gmail、雲端硬碟和相簿共用同一個空間。回覆時先說空間用了多少、哪一塊最佔，再說最大的信、"
             "舉兩三封例子；他同意清信的話，用 gmail_organize 把那個搜尋（例如 larger:10M older_than:1y）移到垃圾桶，"
             "系統會先問他；提醒他垃圾桶要清空（或等 30 天）空間才會回來。")
    return results.ok(text, {"storage": storage, "buckets": buckets}, executed=True, verified=True,
                      verification_evidence=["gmail_size_search_read"])


def _account_storage(br: "gmail.Browser", account: str = "") -> dict:
    """How full the Google account is, from Google One's own storage page ({} unreadable).
    The Gmail page no longer says it (measured 2026-11-15)."""
    from app.mail import money_mail

    a = str(account or "").strip()
    url = money_mail.STORAGE_URL + (f"?authuser={a}" if a else "")
    if not br.open(url):
        return {}
    for wait in (3.0, 2.5, 3.0):
        br.sleep(wait)
        text, address = br.text()
        if gmail.signed_out(text, address):
            return {}
        got = money_mail.storage(text)
        if got.get("used") or got.get("percent") is not None:
            return got
    return {}


def _unsubscribe(payload: dict) -> ToolResult:
    if not _owner_asked():
        return _fail("mail_not_asked")
    query = str(payload.get("query") or "").strip()
    if not query:
        return results.fail("missing_query", "要退訂誰寄的信？給我寄件者（例如 from:news@shop.com）。")
    done = gmail.unsubscribe(gmail.Browser(), query, str(payload.get("match") or ""), payload.get("account") or "")
    if not done.get("ok"):
        return _account_refusal(done) or _fail(done.get("reason", "confirm_not_found"))
    text = ("已在 Gmail 取消訂閱，之後這個寄件者的廣告信應該就不會再來（通常要幾天才生效）。"
            if done.get("verified") else "按了取消訂閱，但畫面上沒看到確認，不確定有沒有退成。")
    return results.ok(text, {**done, "query": query}, executed=True, verified=bool(done.get("verified")),
                      verification_evidence=["gmail_unsubscribed"] if done.get("verified") else [])


_QUERY = {"type": "string", "description": "Gmail 的搜尋條件，和在 Gmail 搜尋框打的一樣，例如 "
                                           "in:inbox is:unread、category:promotions older_than:30d、"
                                           "from:shopee.tw、subject:發票 newer_than:7d、larger:10M"}
_ACCOUNT = {"type": "string", "description": "第幾個登入的 Google 帳號（0 是第一個）或它的 e-mail，可不填"}

for spec in (
    ToolSpec(
        name="gmail_subscriptions", capability_category="browser", domain="browser",
        description=("找出可能每個月（或每年）都在扣錢的服務：在使用者的 Gmail 找最近一年的收據、續訂、自動扣款和"
                     "免費試用通知，依寄件者整理，試用快到期的排前面（只讀，不會取消任何東西）。"
                     "使用者問「我有哪些訂閱在扣錢」「免費試用會不會被扣款」時用。"),
        parameters_schema={"type": "object", "properties": {"account": _ACCOUNT}},
        handler=_subscriptions, capability=_available,
        payload_mapper=lambda a: {"account": a.get("account") or ""},
        risk_level="low", state=STABLE, has_integration_test=True),
    ToolSpec(
        name="gmail_space", capability_category="browser", domain="browser",
        description=("Gmail 空間快滿、收不到信時用：看 Google 帳號空間用了多少，並找出最大的信（20 MB 以上、"
                     "10～20 MB、5～10 MB）各有幾封、是哪些（只讀）。要清的話之後用 gmail_organize 移到垃圾桶。"),
        parameters_schema={"type": "object", "properties": {"account": _ACCOUNT}},
        handler=_space, capability=_available,
        payload_mapper=lambda a: {"account": a.get("account") or ""},
        risk_level="low", state=STABLE, has_integration_test=True),
    ToolSpec(
        name="gmail_list", capability_category="browser", domain="browser",
        description="在使用者已登入的 Chrome 用 Gmail 搜尋看信件清單（寄件者、主旨、摘要、日期）和總共幾封。"
                    "要整理信箱時先用它看有哪些、各有多少（例如 category:promotions、category:social、"
                    "is:unread、older_than:1y）。",
        parameters_schema={"type": "object", "properties": {"query": _QUERY, "account": _ACCOUNT}},
        handler=_list, capability=_available,
        payload_mapper=lambda a: {"query": a.get("query") or "in:inbox", "account": a.get("account") or ""},
        risk_level="low", state=STABLE, has_integration_test=True),
    ToolSpec(
        name="gmail_read", capability_category="browser", domain="browser",
        description="打開 Gmail 搜尋到的一封信並讀內容。match 給清單裡那封信的主旨或寄件者的幾個字。",
        parameters_schema={"type": "object", "properties": {
            "query": _QUERY, "match": {"type": "string"}, "account": _ACCOUNT}},
        handler=_read, capability=_available,
        payload_mapper=lambda a: {"query": a.get("query") or "in:inbox", "match": a.get("match") or "",
                                  "account": a.get("account") or ""},
        risk_level="low", state=STABLE, has_integration_test=True),
    ToolSpec(
        name="gmail_organize", capability_category="browser", domain="browser",
        description="整理 Gmail：選取搜尋到的所有信，一次做同一件事，做完再搜一次確認。"
                    "action：archive 封存（離開收件匣，不會刪）、read 標成已讀、unread 標成未讀、"
                    "label 加標籤（label 給標籤名，沒有會新建）、move 移到標籤（加標籤並離開收件匣）、"
                    "star 加星號、trash 移到垃圾桶、spam 回報為垃圾郵件（後兩個會先問使用者）。"
                    "使用者只說「整理信箱」時，先用 gmail_list 看，再把可以復原的（封存廣告、社群通知、"
                    "標已讀）直接做，刪除和退訂先列出來問他。",
        parameters_schema={"type": "object", "required": ["query", "action"], "properties": {
            "query": _QUERY,
            "action": {"type": "string", "enum": list(gmail.ACTIONS)},
            "label": {"type": "string"},
            "every_match": {"type": "boolean", "description": "搜尋到的全部（預設），false 只做第一頁"},
            "account": _ACCOUNT}},
        handler=_organize, capability=_available,
        payload_mapper=lambda a: {"query": a.get("query") or "", "action": a.get("action") or "",
                                  "label": a.get("label") or "", "every_match": a.get("every_match", True),
                                  "account": a.get("account") or ""},
        risk_level="low", state=STABLE, has_integration_test=True),
    ToolSpec(
        name="gmail_unsubscribe", capability_category="browser", domain="browser",
        description="用 Gmail 自己的「取消訂閱」退訂某個寄件者的廣告信／電子報（會先問使用者）。"
                    "query 給 from:寄件者；寄件者只能在自己網站退訂時會說明，不會去開那個網站。",
        parameters_schema={"type": "object", "required": ["query"], "properties": {
            "query": _QUERY, "match": {"type": "string"}, "account": _ACCOUNT}},
        handler=_unsubscribe, capability=_available,
        payload_mapper=lambda a: {"query": a.get("query") or "", "match": a.get("match") or "",
                                  "account": a.get("account") or ""},
        risk_level="medium", state=STABLE, has_integration_test=True),
):
    register(spec)
