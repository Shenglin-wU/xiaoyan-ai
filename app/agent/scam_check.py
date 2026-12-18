"""Local scam-signal analysis for a message or link the user was sent.

Taiwan runs on LINE and SMS, and the same handful of scripts account for most of
the damage: a parcel that cannot be delivered, a bank asking you to 「解除分期付款」,
an investment group, a stranger who knows your name. The person being targeted is
usually mid-decision and short of time, which is exactly when a second opinion that
costs nothing is worth something.

Two rules shape this module:

  * It reports SIGNALS with reasons, never a verdict of safe. 「沒有偵測到明顯訊號」
    is a statement about this check, not about the message, and a tool that says
    「安全」 to a novel scam has done more harm than saying nothing.
  * It is pure and offline. No lookup, no network, no telemetry — the text a user
    pastes here is often the most sensitive thing they own that day.

Composes source_validator for the URL half rather than restating host rules.
"""

from __future__ import annotations

import re
from typing import Any

# The scripts, not the wording. Each entry is (code, human reason, pattern).
_PATTERNS: tuple[tuple[str, str, "re.Pattern[str]"], ...] = (
    ("credentials", "要你提供帳號、密碼、驗證碼或個資",
     re.compile(r"驗證碼|一次性密碼|OTP|帳號密碼|網銀密碼|身分證字號|信用卡號|末三碼|安全碼|CVV", re.I)),
    ("money_move", "要你轉帳、匯款或操作 ATM，或處理付款設定",
     re.compile(r"轉帳|匯[款錢]|匯\s*(?:一|[0-9]+)\s*筆|ATM|提款機|操作機台|分期付款"
                r"|解除(?:分期|扣款|設定)|扣款(?:異常|失敗)"
                r"|重複扣款|退款流程|補繳|保證金|設定異常"
                # How people TELL of it, not how the message words it (five-jobs benchmark,
                # 2026-11-15): 「要我先匯三萬給他朋友」「要我先繳關稅才能領」.
                r"|(?:先|要我|叫我)\s*(?:匯|轉|付|繳)|匯\s*(?:給|[0-9一二兩三四五六七八九十百千]+\s*[萬千元塊])"
                r"|繳(?:關稅|稅金|手續費|解凍金|處理費)|付(?:關稅|手續費|解凍金|處理費)|遊戲點數|點數卡")),
    ("urgency", "製造時間壓力，逼你立刻處理",
     re.compile(r"立即|馬上|限時|逾期|今日內|今天內|24\s*小時內|否則將|將被(?:凍結|停用|註銷)|最後通知"
                r"|(?:將|會|即將)(?:於.{0,6})?(?:停電|停水|斷電|斷水|停話|停機|斷網)")),
    ("authority", "自稱是銀行、政府、警政或平台（這類名義最常被冒用）",
     re.compile(r"客服中心|致電客服|聯絡客服|銀行|國稅局|健保署|警政署|檢察官|法院|監管帳戶"
                r"|公安|郵局|海關|電信客服|台灣電力|臺灣電力|台電|臺電|自來水|中華電信|監理(?:站|所|服務)"
                r"|交通罰單|罰鍰|遠通|ETC|財政部|勞保局|中華郵政")),
    ("delivery", "假冒物流或包裹問題",
     re.compile(r"包裹(?:無法|地址|異常|因|被退|待領)|物流訊息|配送失敗|無法配送|地址不完整|地址不全|地址有誤|補填|"
                r"重新投遞|運費補繳|補繳運費|包裹(?:卡在|被扣|被海關)|海關.{0,6}(?:扣住|卡住|關稅)")),
    ("investment", "投資、飆股或虛擬貨幣獲利話術",
     re.compile(r"飆股|保證獲利|穩賺|內線|老師帶單|投資群組|虛擬貨幣|加密貨幣|USDT|出金")),
    ("remote_access", "要你安裝程式或讓對方遠端操作你的電腦",
     re.compile(r"遠端|遠程|AnyDesk|TeamViewer|向日葵|安裝這個(?:程式|軟體|APP)|下載安裝包", re.I)),
    ("relationship", "假冒熟人：換號碼、手機遺失一類的開場",
     re.compile(r"猜猜我是誰|我是你(?:朋友|同學|表哥|表姐)|(?:換|新)(?:的)?號碼|手機(?:掉了|不見|遺失)"
                r"|認識一下|交個朋友|想跟你聊聊")),
    ("legal_threat", "假檢警：說你涉案，要你配合偵辦或監管帳戶",
     re.compile(r"涉及(?:洗錢|詐欺|不法)|人頭帳戶|案件編號|限制出境|羈押|保密(?:偵查|協定)"
                r"|配合(?:偵辦|調查)|監管帳戶")),
    ("prize", "中獎、退稅或補助的名義",
     re.compile(r"中獎|得獎|抽中|退稅|補助金|紓困|免費領取|優惠券")),
    ("private_channel", "要你離開原本的平台去私訊或加好友",
     re.compile(r"加\s*LINE|加我好友|私訊我|點下方連結加入|掃描.{0,4}QR", re.I)),
)

_URL_RE = re.compile(r"https?://[^\s，。、）)】\]]+", re.I)
_SHORTENERS = ("bit.ly", "reurl.cc", "lihi.cc", "tinyurl.com", "pse.is", "risu.io",
               "t.co", "goo.gl", "is.gd", "myppt.cc", "lurl.cc")


# Who a message says it is from -> the address that body really uses. 「【台灣電力】您的
# 電費逾期未繳，將於今日停電，請點 https://tw-power.cc 繳費」 (2026-10-25) was reported
# with one signal, the time pressure: the name was not compared with the link, which is
# the one check that settles most of these. A name with a link elsewhere is strong.
_OFFICIAL_SITES: tuple[tuple["re.Pattern[str]", str, tuple[str, ...]], ...] = (
    (re.compile(r"台灣電力|臺灣電力|台電|臺電"), "台電", ("taipower.com.tw",)),
    (re.compile(r"中華電信"), "中華電信", ("cht.com.tw", "hinet.net", "emome.net")),
    (re.compile(r"自來水"), "自來水公司", ("water.gov.tw", "twd.gov.tw")),
    (re.compile(r"監理|交通罰單|罰鍰|駕照|行照"), "監理單位", ("mvdis.gov.tw", "thb.gov.tw", "gov.tw")),
    (re.compile(r"遠通|ETC|eTag", re.I), "遠通電收", ("fetc.net.tw",)),
    (re.compile(r"健保"), "健保署", ("nhi.gov.tw",)),
    (re.compile(r"國稅局|財政部|退稅|稅務"), "財政部", ("mof.gov.tw", "nat.gov.tw", "gov.tw")),
    (re.compile(r"中華郵政|郵局"), "中華郵政", ("post.gov.tw",)),
    (re.compile(r"蝦皮"), "蝦皮", ("shopee.tw",)),
    (re.compile(r"黑貓|宅急便"), "黑貓宅急便", ("t-cat.com.tw",)),
    (re.compile(r"7-11|7-ELEVEN|統一超商", re.I), "7-ELEVEN", ("7-11.com.tw",)),
    (re.compile(r"全家便利商店|全家"), "全家", ("family.com.tw",)),
)


def _not_the_official_site(text: str, hosts: list[tuple[str, str]]) -> list[dict[str, str]]:
    found = []
    for pattern, who, domains in _OFFICIAL_SITES:
        if not pattern.search(text or ""):
            continue
        for url, host in hosts:
            host = host.lower().rstrip(".")
            if host and not any(host == d or host.endswith("." + d) for d in domains):
                found.append({"code": "not_the_official_site",
                              "reason": f"訊息自稱是{who}，連結卻不是{who}的網站（{host}）",
                              "evidence": url})
                return found
    return found


def _url_signals(text: str) -> list[dict[str, str]]:
    from app.agent import source_validator

    found: list[dict[str, str]] = []
    hosts: list[tuple[str, str]] = []
    for url in _URL_RE.findall(text or ""):
        verdict = source_validator.validate_url(url)
        host = str(verdict.get("host") or "")
        hosts.append((url, host))
        if not verdict.get("valid"):
            reason = str(verdict.get("reason") or "")
            if reason == "punycode_host":
                found.append({"code": "lookalike_domain",
                              "reason": f"網址用了偽裝成正常文字的編碼（{host}），常見於假冒官網",
                              "evidence": url})
            else:
                found.append({"code": "bad_url",
                              "reason": f"這個網址本身不合格（{reason}）", "evidence": url})
            continue
        if any(s in host for s in _SHORTENERS):
            found.append({"code": "shortened_link",
                          "reason": "用短網址把真正的目的地藏起來", "evidence": url})
        if re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", host):
            found.append({"code": "raw_ip",
                          "reason": "直接用 IP 位址而不是網域，正常機構不會這樣寄連結",
                          "evidence": url})
    return found + _not_the_official_site(text, hosts)


def analyse(text: str) -> dict[str, Any]:
    """Signals found in a pasted message, with the reason for each.

    `risk` is a summary of how many independent scripts appear together, because one
    signal alone is weak — a real bank does say 「立即」 — while three of them in one
    short message is the shape of a script.
    """
    raw = (text or "").strip()
    if not raw:
        return {"checked": False, "reason": "empty", "signals": [], "risk": "unknown"}

    signals = [{"code": code, "reason": reason, "evidence": match.group(0)}
               for code, reason, pattern in _PATTERNS
               if (match := pattern.search(raw))]
    signals += _url_signals(raw)

    codes = {s["code"] for s in signals}
    # 「Strong」 means a script an ordinary message essentially never runs. Asking for a
    # password, moving money or taking over a computer are obvious; so are the two
    # impersonation scripts — a real message does not pair 涉及洗錢 with 監管帳戶, or
    # 保證獲利 with 老師帶單.
    strong = codes & {"credentials", "money_move", "remote_access", "lookalike_domain",
                      "raw_ip", "legal_threat", "investment", "not_the_official_site"}
    # A message asking you to click a hidden link about a parcel / a deadline is the
    # commonest scam SMS in Taiwan; it scored only 「some signals」 and the reply never
    # answered 「是詐騙嗎」 (accuracy benchmark, 2026-11-07).
    lured = "shortened_link" in codes and codes & {"delivery", "urgency", "authority", "prize"}
    if strong and len(codes) >= 2:
        risk = "high"
    elif strong or len(codes) >= 3 or lured:
        risk = "elevated"
    elif codes:
        risk = "some_signals"
    else:
        risk = "no_signals_found"
    return {"checked": True, "signals": signals, "risk": risk,
            "signal_count": len(signals), "codes": sorted(codes)}


def summarise(result: dict[str, Any]) -> str:
    """One honest paragraph. Never says the message is safe."""
    if not result.get("checked"):
        return "沒有內容可以看。把可疑的訊息或連結貼給我，我幫你看有沒有常見的詐騙特徵。"
    signals = result.get("signals") or []
    if not signals:
        return ("我沒有在這則訊息裡看到常見的詐騙特徵。這不代表它一定安全——"
                "新的手法我不一定認得。牽涉到錢、密碼或安裝程式的話，"
                "還是自己打官方電話確認一次最保險。")
    lines = [f"・{s['reason']}" for s in signals[:6]]
    # Said as an answer to 「是詐騙嗎」: how likely, then why. Still never 「safe」.
    head = {"high": "這很像詐騙，有幾個很典型的詐騙特徵，我建議直接不要理它：",
            "elevated": "這則很可能是詐騙，有幾個常見的詐騙特徵：",
            "some_signals": ("有一個詐騙訊息常見的特徵，要小心：" if len(signals) == 1
                             else "有幾個詐騙訊息常見的特徵，要小心：")}.get(
        result.get("risk"), "有一些詐騙常見的特徵，要小心：")
    tail = ("\n\n真的要處理的話，請自己去官網或帳單上找電話打過去，"
            "不要用訊息裡給的連結或號碼。")
    return head + "\n\n" + "\n".join(lines) + tail


# The model paraphrased 「沒有偵測到常見特徵」 into 「這封簡訊看起來是安全的」 and then
# explained why it was safe. That is the one sentence this whole check must never
# produce: the person is deciding whether to trust something, and a wrong reassurance
# from their assistant is worse than no answer. The wording is softened wherever a
# scam check actually ran, so the guarantee cannot survive a rewrite.
_SAFETY_CLAIM_RE = re.compile(
    r"(?:看起來|應該|判斷|研判)?\s*(?:是|很)?\s*"
    r"(?:安全的?|沒有問題|不是詐騙|可以信任|可以放心|可以安心)")


def soften_safety_claim(text: str, *, signals_found: bool = False) -> str:
    """Replace an assertion of safety with what can honestly be said.

    Whole SENTENCES are replaced, not the phrase inside them: substituting the phrase
    turned 「這則訊息沒有問題，可以放心點。」 into a sentence that said the replacement
    twice and no longer parsed. A claim is made by a sentence, so a sentence is what
    has to go.
    """
    raw = text or ""
    if not raw.strip():
        return raw
    out, changed = [], False
    for part in re.split(r"(?<=[。！？!?])", raw):
        if part.strip() and _SAFETY_CLAIM_RE.search(part):
            changed = True
            continue
        out.append(part)
    result = "".join(out).strip()
    if not changed:
        return raw
    # The note says what the check found. When it found something, 「沒看到我認得的詐騙
    # 特徵」 contradicted the reply above it (judge: 「前面斷言是詐騙，最後卻說沒看到」).
    note = ("這類訊息我沒辦法替你保證安全，照上面的特徵，請當成詐騙處理。" if signals_found else
            "我沒有在這則訊息裡看到我認得的詐騙特徵，但這不等於它安全——新的手法我不一定認得。")
    return (result + ("" if result.endswith(("。", "！", "？")) or not result else "") +
            ("" if not result else "") + note) if result else note
