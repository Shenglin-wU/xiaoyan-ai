"""watch_page / watch_list / watch_remove: keep an eye on a public web page and tell the
owner when it changes, when a word appears, or when a price crosses a value. The page is
compared locally on every check (app/routines/watchers.py); no AI call per check."""

from __future__ import annotations

from app.routines import watchers
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_REASONS = {
    "unreadable": "這個網頁讀不到文字（可能要登入、或內容是用程式畫出來的），目前只能監看公開、讀得到文字的網頁。",
    "not_on_page": "頁面上現在找不到要盯的字；換個頁面上真的有的詞再試。",
    "no_number": "要盯的那一段沒有找到價格或數字。",
    "no_value": "要說低於或高於多少。",
    "no_word": "要說等哪個字出現（例如「有貨」「開賣」）。",
    "too_many": f"已經在監看 {watchers.MAX_WATCHERS} 個網頁了，先停掉幾個。",
}


def _available() -> bool:
    return True


def _how_often(minutes: int) -> str:
    if minutes % 1440 == 0:
        return f"每 {minutes // 1440} 天" if minutes > 1440 else "每天"
    if minutes % 60 == 0:
        return f"每 {minutes // 60} 小時" if minutes > 60 else "每小時"
    return f"每 {minutes} 分鐘"


def _condition(w: dict) -> str:
    """When it speaks up, in words."""
    part = f"「{w['look_for']}」那一段" if w.get("look_for") else "內容"
    value = f"{float(w['value']):,.0f}" if w.get("value") is not None else ""
    return {"change": f"{part}有更新就通知", "appears": f"出現「{w.get('look_for')}」就通知",
            "below": f"{part}低於 {value} 就通知", "above": f"{part}高於 {value} 就通知"}.get(
                w.get("kind"), "有變化就通知")


def _watch(payload: dict) -> ToolResult:
    r = watchers.create(payload["url"], look_for=payload.get("look_for") or "", kind=payload.get("kind") or "change",
                        value=payload.get("value"), every_min=payload.get("every_minutes") or 0,
                        name=payload.get("name") or "")
    if not r.get("ok"):
        return results.fail(r["reason"], _REASONS.get(r["reason"], "沒辦法監看這個網頁。"), data=r)
    w = r["watcher"]
    now = (f"現在是 {w['now']:,.0f}" if isinstance(w.get("now"), (int, float))
           else ("現在那一段寫著：" + "；".join(str(x)[:50] for x in w["now"]) if w.get("now") else ""))
    summary = (f"開始監看「{w['name']}」：{_how_often(w['every_min'])}看一次，{_condition(w)}你。{now}"
               "（說「停止監看…」就會停）")
    return results.ok(summary, {"watcher": w}, executed=True, verified=True,
                      verification_evidence=["baseline_read"])


def _list(payload: dict) -> ToolResult:
    items = watchers.list_watchers()
    if not items:
        return results.ok("目前沒有在監看任何網頁。", {"watchers": []}, verified=True)
    lines = [f"{i}. {w['name']}（{_how_often(w['every_min'])}，{_condition(w)}"
             + ("" if w["active"] else "，已暫停") + "）"
             for i, w in enumerate(items, 1)]
    return results.ok("正在監看的網頁：\n" + "\n".join(lines), {"watchers": items}, verified=True)


def _remove(payload: dict) -> ToolResult:
    gone = watchers.remove(payload.get("match") or "", everything=bool(payload.get("all")))
    if not gone:
        return results.fail("not_found", "沒有找到符合的監看；可以先列出來看看。")
    left = {w["id"] for w in watchers.list_watchers()}
    if any(w["id"] in left for w in gone):
        return results.fail("verification_failed", "停止監看沒有成功。")
    return results.ok("已停止監看：" + "、".join(w["name"] for w in gone), {"removed": gone},
                      executed=True, verified=True, verification_evidence=["removed_from_store"])


def _map_watch(args: dict) -> dict:
    value = args.get("value")
    try:
        value = float(str(value).replace(",", "")) if value not in (None, "") else None
    except ValueError:
        value = None
    return {"url": str(args.get("url") or "").strip(), "look_for": str(args.get("look_for") or "").strip(),
            "kind": str(args.get("kind") or "change").strip().lower(), "value": value,
            "every_minutes": int(args.get("every_minutes") or 0), "name": str(args.get("name") or "").strip()}


def _map_remove(args: dict) -> dict:
    return {"match": str(args.get("match") or "").strip(), "all": bool(args.get("all"))}


register(ToolSpec(
    name="watch_page", capability_category="query",
    description=("監看一個公開網頁，有變化時主動通知使用者（之後每次檢查都在本機比對，不花 AI 額度）。"
                 "用在「這個網頁有更新就告訴我」「有貨／開賣了跟我說」「降到 900 以下通知我」。"
                 "kind：change＝內容有更新（look_for 可指定只盯含某些字的那一段）、appears＝等 look_for 的字出現、"
                 "below / above＝那一段的第一個價格低於／高於 value。不要用提醒或排程來做這件事。"
                 "要登入才看得到、或文字是程式畫出來的網頁會回報看不到。"),
    parameters_schema={"type": "object", "required": ["url"], "properties": {
        "url": {"type": "string", "description": "要監看的網址（http/https）"},
        "kind": {"type": "string", "enum": list(watchers.KINDS), "description": "觸發條件，預設 change"},
        "look_for": {"type": "string", "description": "要盯的字（商品名、「有貨」、「報名」…）；可空白"},
        "value": {"type": "number", "description": "below / above 的門檻數字"},
        "every_minutes": {"type": "integer", "description": f"多久看一次（分鐘，最少 {watchers.MIN_EVERY_MIN}，預設 60）"},
        "name": {"type": "string", "description": "這個監看的名字（可空白，用網頁標題）"}}},
    handler=_watch, capability=_available, payload_mapper=_map_watch,
    risk_level="low", state=STABLE, has_integration_test=True, domain="research",
))

register(ToolSpec(
    name="watch_list", capability_category="query",
    description="列出正在監看的網頁（watch_page 設的）。",
    parameters_schema={"type": "object", "properties": {}},
    handler=_list, capability=_available, payload_mapper=lambda a: {},
    risk_level="low", state=STABLE, has_integration_test=True, domain="research",
))

register(ToolSpec(
    name="watch_remove", capability_category="query",
    description="停止監看網頁：match 是名稱、網址或要盯的字的一部分；all=true 全部停止。",
    parameters_schema={"type": "object", "properties": {
        "match": {"type": "string", "description": "要停止的監看名稱、網址或關鍵字"},
        "all": {"type": "boolean", "description": "全部停止"}}},
    handler=_remove, capability=_available, payload_mapper=_map_remove,
    risk_level="low", state=STABLE, has_integration_test=True, domain="research",
))
