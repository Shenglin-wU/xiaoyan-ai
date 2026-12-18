"""recall_conversation — look back through what the owner and 小言 have said before.

The model sees the last eight messages of the current conversation and the durable
facts in long-term memory. Everything else - 「上週你幫我查的那家拉麵店」, 「我們昨天聊到
哪」, 「你之前說的那個方法」 - it could only answer 「不記得」. This searches every past
message on this computer (nothing leaves it) by words and/or a span of days, and
returns short snippets with their time. Read-only.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

TAIPEI = timezone(timedelta(hours=8))
SNIPPET = 70
_WILDCARDS = {"*", "＊", "全部", "所有", "什麼", "任何", "all", "我", "你"}


def _available() -> bool:
    return True


_WITHHELD = "（這則訊息看起來含有密碼、帳號或證號，沒有帶出來）"


def _snippet(text: str, words: list[str]) -> str:
    from app.agent import user_memory

    # An old message may hold a password or an ID number the owner once typed; looking
    # back through history must not be the way it comes out again.
    if user_memory._looks_secret(text):
        return _WITHHELD
    t = " ".join((text or "").split())
    low = t.lower()
    at = min((low.find(w.lower()) for w in words if w and w.lower() in low), default=0)
    start = max(0, at - SNIPPET // 2)
    piece = t[start:start + SNIPPET * 2]
    return ("…" if start else "") + piece + ("…" if start + SNIPPET * 2 < len(t) else "")


def _bounds(payload: dict) -> tuple:
    """(since_utc, until_utc, label) from day phrases or a number of days back."""
    from app.agent import calendar_facts

    today = calendar_facts.today()
    first = last = None
    if payload.get("from_day"):
        first = calendar_facts.resolve(str(payload["from_day"]), today)
    if payload.get("to_day"):
        last = calendar_facts.resolve(str(payload["to_day"]), today)
    if first is not None and last is None:
        last = first if not payload.get("days_back") else today
    days_back = payload.get("days_back")
    if first is None and isinstance(days_back, (int, float)) and days_back > 0:
        first, last = today - timedelta(days=int(days_back)), today
    if first is None:
        return None, None, ""
    last = last or today
    if last < first:
        first, last = last, first

    def utc(day, end=False):
        moment = datetime.combine(day + timedelta(days=1) if end else day, time(0), TAIPEI)
        # Aware UTC: sqlmodel 0.0.4x (what a fresh install gets) refuses a naive value
        # here and 「我們前幾天聊了什麼」 failed; older versions store the same digits.
        return moment.astimezone(timezone.utc)

    return utc(first), utc(last, end=True), f"{first:%m/%d}–{last:%m/%d}"


def _recall(payload: dict) -> ToolResult:
    from app.db import database

    # 「*」/「全部」 say 「everything」, not a word to find: 「我們前天聊了什麼」 searched
    # for a literal * and found nothing.
    words = [w.strip() for w in str(payload.get("query") or "").replace("，", " ").split()
             if w.strip() and w.strip() not in _WILDCARDS][:5]
    since, until, span = _bounds(payload)
    if not words and since is None:
        return results.fail("no_query", "要找什麼？給我關鍵字（query），或是哪幾天（from_day / days_back）。")
    rows = database.search_messages(words, since=since, until=until,
                                    limit=int(payload.get("limit") or 10))
    hits = []
    for r in rows:
        at = r["created_at"]
        if at is not None and at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        partner = database.message_partner(r["id"], r["conversation_id"], r["role"])
        hits.append({"time": at.astimezone(TAIPEI).strftime("%Y-%m-%d %H:%M") if at else "",
                     "who": "使用者" if r["role"] == "user" else "小言",
                     "text": _snippet(r["content"], words),
                     ("reply" if r["role"] == "user" else "asked"): _snippet(partner, words) if partner else ""})
    hits.reverse()                                   # oldest first reads as a story
    where = (f"「{' '.join(words)}」" if words else "") + (f"（{span}）" if span else "")
    if not hits:
        return results.ok(f"以前的對話裡找不到{where}。", {"hits": [], "query": words, "span": span},
                          executed=True, verified=True, verification_evidence=["searched_history:0"])
    return results.ok(f"以前的對話裡找到 {len(hits)} 則和{where}有關的訊息。",
                      {"hits": hits, "query": words, "span": span}, executed=True, verified=True,
                      verification_evidence=[f"searched_history:{len(hits)}"])


def _map(args: dict) -> dict:
    return {"query": args.get("query") or "", "from_day": args.get("from_day") or "",
            "to_day": args.get("to_day") or "", "days_back": args.get("days_back"),
            "limit": args.get("limit") or 10}


_SPECS = [
    ToolSpec(
        name="recall_conversation",
        description=("翻以前和使用者的對話紀錄（這台電腦上所有對話，不只最近幾句）。"
                     "使用者提到「上次」「之前」「昨天」「你說過」「我們聊過」、或問以前查過/做過的事，"
                     "先用這個找，不要直接說不記得。query 放 1–3 個關鍵字（空白分開）；"
                     "知道大概時間就給 from_day（例如「昨天」「上週一」「10/1」）或 days_back（往回幾天）；"
                     "只想看某天聊了什麼就只給日期、不要給 query。每則結果會附上前後那一句（問題或回答）。"),
        parameters_schema={"type": "object", "properties": {
            "query": {"type": "string", "description": "關鍵字，空白分開，例如「拉麵」或「報價 冷氣」"},
            "from_day": {"type": "string", "description": "從哪天開始找（可省略）"},
            "to_day": {"type": "string", "description": "找到哪天為止（可省略）"},
            "days_back": {"type": "integer", "description": "往回找幾天（可省略）"},
            "limit": {"type": "integer", "description": "最多幾則（預設 10）"}}},
        handler=_recall, capability=_available, payload_mapper=_map,
        risk_level="low", state=STABLE, has_integration_test=True, domain="system",
        capability_category="query",
    ),
]

for _spec in _SPECS:
    register(_spec)
