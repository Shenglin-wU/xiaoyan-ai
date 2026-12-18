"""Prefilled links into web apps the owner is already signed in to.

Gmail and Google Calendar publish URL formats that open a page with the fields
already filled: a compose window with recipient, subject and body; a new event with
title, time and place; a search; a day's agenda. Opening one is how 小言 works with
the owner's mail and calendar in their own browser - no Google Cloud project, no
OAuth, no per-site clicking - and nothing is sent or saved by it: the page waits for
the owner to press Send or Save. Data only (URL formats), like site_catalog.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import quote, urlencode

KINDS = ("gmail_compose", "gmail_search", "calendar_event", "calendar_day",
         # LINE's share page (the owner picks the chat), Outlook for people not on Google,
         # Google Maps for where to go once a trip is planned.
         "line_share", "outlook_compose", "outlook_event", "maps_directions", "maps_search",
         # The rest of Google in the owner's signed-in browser (2026-10-18: 「GOOGLE所有
         # 功能」): a blank file to write in, a search inside their own Drive / Photos /
         # Contacts, a translation, a meeting link. Data only, like the rest.
         "docs_new", "sheets_new", "slides_new", "forms_new", "keep_new", "meet_new",
         "drive_search", "photos_search", "contacts_search", "gmail_inbox",
         "translate", "google_search", "news_search", "youtube_search", "flights_search")
# A blank Google file of each kind: the service's own 「.new」 address.
_NEW = {"docs_new": ("https://docs.new", "新的 Google 文件"),
        "sheets_new": ("https://sheets.new", "新的 Google 試算表"),
        "slides_new": ("https://slides.new", "新的 Google 簡報"),
        "forms_new": ("https://forms.new", "新的 Google 表單"),
        "keep_new": ("https://keep.new", "新的 Google Keep 記事"),
        "meet_new": ("https://meet.new", "新的 Google Meet 會議")}
# Searches: (address with {q}, what the page shows).
_SEARCH = {"drive_search": ("https://drive.google.com/drive/search?q={q}", "雲端硬碟裡搜尋「{t}」的結果"),
           "photos_search": ("https://photos.google.com/search/{q}", "Google 相簿裡「{t}」的照片"),
           "contacts_search": ("https://contacts.google.com/search/{q}", "Google 聯絡人裡的「{t}」"),
           "google_search": ("https://www.google.com/search?q={q}", "Google 搜尋「{t}」"),
           "news_search": ("https://news.google.com/search?q={q}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
                           "Google 新聞「{t}」"),
           "youtube_search": ("https://www.youtube.com/results?search_query={q}", "YouTube 搜尋「{t}」"),
           "flights_search": ("https://www.google.com/travel/flights?q={q}", "Google 機票「{t}」")}
_LANG = {"英文": "en", "english": "en", "日文": "ja", "日語": "ja", "韓文": "ko", "韓語": "ko",
         "中文": "zh-TW", "繁體中文": "zh-TW", "簡體中文": "zh-CN", "法文": "fr", "德文": "de",
         "西班牙文": "es", "泰文": "th", "越南文": "vi", "印尼文": "id", "台語": "zh-TW"}
_TRAVEL = {"driving": "driving", "開車": "driving", "transit": "transit", "大眾運輸": "transit",
           "捷運": "transit", "公車": "transit", "walking": "walking", "走路": "walking",
           "bicycling": "bicycling", "騎車": "bicycling"}


def _when(text: str) -> Optional[datetime]:
    """'2026-10-05T15:00' / '2026-10-05 15:00' / '2026-10-05' -> datetime, else None."""
    t = (text or "").strip().replace(" ", "T")
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(t, fmt)
        except ValueError:
            continue
    return None


def build(kind: str, fields: dict) -> tuple[str, str]:
    """(url, what the page will show) or ('', reason) when the fields do not make one."""
    f = {k: str(v).strip() for k, v in (fields or {}).items() if v not in (None, "")}
    if kind == "gmail_compose":
        params = {"view": "cm", "fs": "1"}
        for key, name in (("to", "to"), ("cc", "cc"), ("subject", "su"), ("body", "body")):
            if f.get(key):
                params[name] = f[key]
        if len(params) == 2:
            return "", "寫信至少要有收件人、主旨或內容其中一樣。"
        return ("https://mail.google.com/mail/?" + urlencode(params, quote_via=quote),
                "Gmail 寫信視窗（收件人、主旨、內容已填好，還沒寄出）")
    if kind == "gmail_search":
        query = f.get("query", "")
        if not query:
            return "", "要搜尋信件需要搜尋條件（例如 from:王經理、newer_than:1d、is:unread）。"
        return ("https://mail.google.com/mail/u/0/#search/" + quote(query, safe=""),
                f"Gmail 搜尋「{query}」的結果")
    if kind == "calendar_event":
        title = f.get("title", "")
        start = _when(f.get("start", ""))
        if not title or start is None:
            return "", "新增行程需要標題和開始時間（例如 2026-10-05T15:00）。"
        end = _when(f.get("end", ""))
        if "T" not in f.get("start", "").replace(" ", "T"):
            # An all-day event: Google's end date is the day AFTER the last day.
            last = (end or start).date()
            dates = f"{start:%Y%m%d}/{last + timedelta(days=1):%Y%m%d}"
        else:
            end = end or start + timedelta(hours=1)
            if end <= start:
                return "", "結束時間要在開始時間之後。"
            dates = f"{start:%Y%m%dT%H%M%S}/{end:%Y%m%dT%H%M%S}"
        params = {"action": "TEMPLATE", "text": title, "dates": dates, "ctz": "Asia/Taipei"}
        if f.get("details"):
            params["details"] = f["details"]
        if f.get("location"):
            params["location"] = f["location"]
        # 「/」 between start and end stays as written, the way Google's own links have it.
        return ("https://calendar.google.com/calendar/render?" + urlencode(params, safe="/", quote_via=quote),
                "Google 日曆新增行程頁（標題、時間已填好，還沒儲存）")
    if kind == "calendar_day":
        day = _when(f.get("day", ""))
        if day is None:
            return "", "要看哪一天的行程？（例如 2026-10-05）"
        return (f"https://calendar.google.com/calendar/r/day/{day.year}/{day.month}/{day.day}",
                f"Google 日曆 {day:%m/%d} 的行程")
    if kind == "line_share":
        text = f.get("body") or f.get("text") or ""
        if not text:
            return "", "要分享到 LINE 的內容是什麼？"
        return ("https://line.me/R/share?text=" + quote(text, safe=""),
                "LINE 分享頁（訊息已填好，選好聊天室再按傳送才會送出）")
    if kind == "outlook_compose":
        params = {k: f[src] for k, src in (("to", "to"), ("subject", "subject"), ("body", "body")) if f.get(src)}
        if not params:
            return "", "寫信至少要有收件人、主旨或內容其中一樣。"
        return ("https://outlook.live.com/mail/0/deeplink/compose?" + urlencode(params, quote_via=quote),
                "Outlook 寫信視窗（內容已填好，還沒寄出）")
    if kind == "outlook_event":
        title, start = f.get("title", ""), _when(f.get("start", ""))
        if not title or start is None:
            return "", "新增行程需要標題和開始時間（例如 2026-10-05T15:00）。"
        end = _when(f.get("end", "")) or start + timedelta(hours=1)
        params = {"subject": title, "startdt": f"{start:%Y-%m-%dT%H:%M:%S}", "enddt": f"{end:%Y-%m-%dT%H:%M:%S}"}
        if "T" not in f.get("start", "").replace(" ", "T"):
            params["allday"] = "true"
        if f.get("location"):
            params["location"] = f["location"]
        if f.get("details"):
            params["body"] = f["details"]
        return ("https://outlook.live.com/calendar/0/deeplink/compose?" + urlencode(params, quote_via=quote),
                "Outlook 行事曆新增行程頁（已填好，還沒儲存）")
    if kind == "maps_directions":
        dest = f.get("destination") or f.get("location") or f.get("query") or ""
        if not dest:
            return "", "要導航去哪裡？"
        params = {"api": "1", "destination": dest,
                  "travelmode": _TRAVEL.get(f.get("mode", ""), "driving")}
        if f.get("origin"):
            params["origin"] = f["origin"]
        return ("https://www.google.com/maps/dir/?" + urlencode(params, quote_via=quote),
                f"Google 地圖往「{dest}」的路線")
    if kind == "maps_search":
        q = f.get("query") or f.get("location") or ""
        if not q:
            return "", "要在地圖上找什麼？"
        return ("https://www.google.com/maps/search/?" + urlencode({"api": "1", "query": q}, quote_via=quote),
                f"Google 地圖搜尋「{q}」")
    if kind in _NEW:
        return _NEW[kind][0], _NEW[kind][1] + "（空白的，接著可以在裡面打字）"
    if kind == "gmail_inbox":
        return "https://mail.google.com/mail/u/0/#inbox", "Gmail 收件匣"
    if kind in _SEARCH:
        q = f.get("query") or f.get("title") or ""
        if not q:
            return "", "要搜尋什麼？"
        template, what = _SEARCH[kind]
        return template.format(q=quote(q, safe="")), what.format(t=q)
    if kind == "translate":
        text = f.get("body") or f.get("query") or ""
        if not text:
            return "", "要翻譯哪一段？"
        target = f.get("to_language") or f.get("target") or "英文"
        tl = _LANG.get(target.strip().lower(), _LANG.get(target.strip(), target.strip() or "en"))
        return ("https://translate.google.com/?" + urlencode({"sl": "auto", "tl": tl, "text": text,
                                                             "op": "translate"}, quote_via=quote),
                f"Google 翻譯（翻成{target}）")
    return "", f"不認得的種類：{kind}"
