"""browser_open_prefilled — open Gmail / Google Calendar / Docs / Drive … with the fields filled in.

Works in the owner's own signed-in browser through Google's published URL formats
(prefill_links). Nothing is sent or saved by 小言: the compose window or the new
event waits for the owner's own click, and the summary says so. A browser that is
not signed in lands on Google's sign-in page, which is reported as such.
"""

from __future__ import annotations

import re

from app.agent import prefill_links
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import dispatch, register
from app.tools.results import ToolResult


def _available() -> bool:
    from app.tools import browser

    return browser._browser_available()


_ACTION = {"gmail_compose": "還沒寄出；使用者說要寄，就幫他按「傳送」（會先確認一次），不要叫他自己按",
           "calendar_event": "還沒儲存；使用者要加進日曆就直接幫他按「儲存」",
           "meet_new": "會議連結在頁面上，要分享給別人時再跟我說",
           "outlook_compose": "確認內容後按「傳送」才會寄出", "outlook_event": "確認後按「儲存」才會加進行事曆",
           "line_share": "選好聊天室、按「傳送」才會送出"}


# What the tab's title says once a new Google file has really opened.
_LOADS_AS = {"docs_new": ("Google 文件", "Google Docs"), "sheets_new": ("Google 試算表", "Google Sheets"),
             "slides_new": ("Google 簡報", "Google Slides"), "forms_new": ("Google 表單", "Google Forms"),
             "keep_new": ("Keep",), "meet_new": ("Meet",)}


def _loaded(words: tuple, wait_s: float = 15.0) -> bool:
    import time

    from app.browser import runtime_router

    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        title = str(runtime_router.execute("get_current_url", {}, timeout=10).get("title") or "")
        if any(w.lower() in title.lower() for w in words):
            return True
        time.sleep(1.0)
    return False


# 「台北到高雄開車大概多遠多久」 opened Google Maps in the owner's Chrome twice
# (2026-10-25), once after the description already said not to: a question about a
# trip is answered, the map is opened only when the owner's own words ask for it.
_MAP_KINDS = ("maps_directions", "maps_search")
_ASKS_FOR_THE_MAP_RE = re.compile(r"打開|開啟|開一下|導航|帶我去|地圖|map|路線圖|顯示路線|開給我", re.I)


def _owner_asked_for_the_map() -> bool:
    from app.agent import turn_context

    said = turn_context.owner_text()
    return not said or bool(_ASKS_FOR_THE_MAP_RE.search(said))


def _open(payload: dict) -> ToolResult:
    kind = str(payload.get("kind") or "")
    if kind in _MAP_KINDS and not _owner_asked_for_the_map():
        return ToolResult(success=False, executed=False, verified=False,
                          error_type="not_asked_to_open",
                          summary="使用者只是問問題，沒有要打開地圖；直接回答就好，不要開瀏覽器。",
                          data={"kind": kind})
    url, what = prefill_links.build(kind, payload.get("fields") or {})
    if not url:
        return results.fail("missing_fields", what, data={"kind": kind})
    res = dispatch("browser_navigate", {"url": url})
    landed = str(((getattr(res, "data", None) or {}).get("url")
                  or (getattr(res, "data", None) or {}).get("final_url") or ""))
    if "accounts.google.com" in landed:
        return ToolResult(success=False, summary="瀏覽器還沒登入 Google，請先在瀏覽器登入你的 Google 帳號，我再開一次。",
                          executed=True, verified=False, error_type="not_signed_in",
                          data={"kind": kind, "url": url})
    if not getattr(res, "success", False):
        return ToolResult(success=False, summary=f"沒能打開{what}：{getattr(res, 'summary', '') or '瀏覽器沒有回應'}",
                          executed=bool(getattr(res, "executed", False)), verified=False,
                          error_type=getattr(res, "error_type", "") or "navigate_failed",
                          data={"kind": kind, "url": url})
    if kind in _LOADS_AS and not _loaded(_LOADS_AS[kind]):
        # A blank Google file still loading: typing now went into the new-tab page's
        # search box and was reported as written into the document (2026-10-18).
        return ToolResult(success=False, summary=f"{what.split('（')[0]}還在載入，還不能打字；等一下再試或再叫我開一次。",
                          executed=True, verified=False, error_type="page_not_loaded",
                          data={"kind": kind, "url": url})
    tail = _ACTION.get(kind, "")
    summary = f"已在瀏覽器打開{what}" + (f"；{tail}。" if tail else "。")
    return results.ok(summary, {"kind": kind, "url": url, "landed": landed},
                      executed=True, verified=bool(getattr(res, "verified", False)),
                      verification_evidence=list(getattr(res, "verification_evidence", []) or [])
                      + [f"prefilled:{kind}"])


def _map(args: dict) -> dict:
    fields = {k: args.get(k) for k in ("to", "cc", "subject", "body", "query", "title",
                                       "start", "end", "details", "location", "day",
                                       "destination", "origin", "mode", "to_language")
              if args.get(k) not in (None, "")}
    return {"kind": args.get("kind") or "", "fields": fields}


_SPECS = [
    ToolSpec(
        name="browser_open_prefilled",
        description=("在使用者已登入的瀏覽器打開 Gmail／Google 日曆／LINE／Outlook／Google 地圖，欄位先幫他填好；"
                     "只在使用者要你打開、導航、寄、排、分享、開新文件時用；他只是問問題（多遠、多久、怎麼去、"
                     "怎麼寫）就直接回答，不要替他打開瀏覽器。本身不會寄出或儲存。寄信：回覆說還沒寄出，並問『要我直接寄出嗎？』，使用者說好就用 browser_click "
                     "按「傳送」；加行程：使用者本來就要加，直接按「儲存」。不要叫使用者自己按。"
                     "kind：gmail_compose（to/cc/subject/body 寫信）、gmail_search（query，用 Gmail 搜尋語法，"
                     "例如 from:王經理 newer_than:7d is:unread）、calendar_event（title、start、end、"
                     "location、details；時間用 2026-10-05T15:00，只有日期就是整天）、"
                     "calendar_day（day：看某天的行程）、line_share（body：分享到 LINE，使用者自己選聊天室）、"
                     "outlook_compose／outlook_event（用 Outlook 的人，欄位同 Gmail／Google 日曆）、"
                     "maps_directions（destination、origin、mode：開車／大眾運輸／走路，導航）、"
                     "maps_search（query：在地圖上找地點）、"
                     "docs_new／sheets_new／slides_new／forms_new／keep_new（開新的空白 Google 文件、試算表、"
                     "簡報、表單、Keep 記事，接著用 browser_type 在游標處打字；試算表要填一整張表時，"
                     "先按 ctrl+home 回到 A1，再用 browser_type 一次打入：欄用 Tab（\\t）、列用換行分隔，"
                     "不要一格一格點）、meet_new（開新的 Meet 會議）、"
                     "gmail_inbox（看收件匣）、drive_search／photos_search／contacts_search（query：在使用者自己的"
                     "雲端硬碟、相簿、聯絡人裡找）、translate（body + to_language：Google 翻譯）、"
                     "google_search／news_search／youtube_search／flights_search（query）。"
                     "日期先用 calendar_info 算好再填。"),
        parameters_schema={"type": "object", "required": ["kind"], "properties": {
            "kind": {"type": "string", "enum": list(prefill_links.KINDS)},
            "to": {"type": "string"}, "cc": {"type": "string"},
            "subject": {"type": "string"}, "body": {"type": "string"},
            "query": {"type": "string"},
            "title": {"type": "string"}, "start": {"type": "string"}, "end": {"type": "string"},
            "location": {"type": "string"}, "details": {"type": "string"},
            "day": {"type": "string"},
            "destination": {"type": "string"}, "origin": {"type": "string"},
            "mode": {"type": "string", "description": "開車／大眾運輸／走路／騎車"},
            "to_language": {"type": "string", "description": "translate 要翻成的語言，例如 英文、日文"}}},
        handler=_open, capability=_available, payload_mapper=_map,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
        capability_category="browser",
    ),
]

for _spec in _SPECS:
    register(_spec)
