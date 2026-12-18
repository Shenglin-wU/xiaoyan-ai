"""Router feature module: the official real-price (實價登錄) query.

Extracted from `router.py` (god-file split, behavior-preserving; moved byte for
byte). router.py re-exports these names, so tests and skills that reference
`router._asks_only_to_open` / `router._run_real_price_query` keep working. The
execution gate `_run_real_price_if_ready` deliberately stays in router.py, where a
test monkeypatches it. No import of router.py at import time.
"""

from __future__ import annotations

import re

from app.agent import progress
from app.logging_setup import get_logger

logger = get_logger("app.agent.router")


_RP_WHY = {
    "city_field_not_found": "頁面上找不到選縣市的地方",
    "district_field_not_found": "頁面上找不到選行政區的地方",
    "keyword_field_not_found": "頁面上找不到輸入關鍵字的地方",
    "search_field_not_found": "頁面上找不到搜尋的欄位",
    "search_button_not_found": "頁面上找不到搜尋按鈕",
    "result_table_not_found": "查完沒有看到結果的表格",
    "form_fields_not_detected": "那一頁的查詢欄位我沒辦法確定是哪幾個",
}


def answer_from_open_data(message: str, conversation_id: str, trace: dict) -> dict | None:
    """實價登錄 from the ministry's own published files (no browser, no form).

    Driving the official query page failed structurally - its form lives in an iframe
    that needs a debug channel into the owner's Chrome - and the fallback was a web
    search whose numbers nobody could check. The same ministry publishes the
    transactions themselves, so this answers from them and says which seasons it read.
    """
    from app.agent import real_price_query
    from app.research import real_price_open_data as rp
    from app.research import taiwan_towns

    parsed = real_price_query.parse(message)
    city, district, road = parsed["city"], parsed["district"], parsed["keyword"]
    if parsed.get("transaction_type") == "租賃":
        return None                      # rent is a different file; not wired yet
    if not city and district:
        city, choices = taiwan_towns.county_of(district)
        if not city and len(choices) > 1:
            return {"status": progress.NEEDS_USER_ATTENTION,
                    "friendly_message": f"「{district}」有好幾個縣市都有（{'、'.join(choices)}），你要查哪一個？",
                    "steps": [], "confirmation": None, "context_update": {},
                    "meta": {"reason": "real_price_needs_city", "tool_loop": False}}
    if not city or not (district or road):
        return None                      # too vague for a file lookup; the loop can ask
    try:
        found = rp.lookup(city, district, road, tuple(parsed.get("building_type_options") or ()))
    except Exception as exc:  # noqa: BLE001
        logger.warning("real price open data failed: %s", exc)
        return None
    if not found.get("ok"):
        return None                      # download failed: leave the old path to try
    trace["real_price"] = {"task_type": "real_price_query", "source": "official_open_data",
                           "seasons": found.get("seasons"),
                           "seasons_unavailable": found.get("seasons_unavailable") or [],
                           "deal_count": len(found.get("deals") or []),
                           "gateway_used": False}
    return _open_data_envelope(message, parsed, found)


def _n(value) -> str:
    """1900.0 -> 1900, 27.4 -> 27.4 (a price reads as a price, not as a float)."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return str(int(number)) if number == int(number) else f"{number:.1f}"


def _where_label(parsed: dict, found: dict) -> str:
    return "".join(x for x in (found.get("city"), parsed.get("district"), parsed.get("keyword")) if x)


def _seasons_read(found: dict) -> tuple[str, str]:
    """(what was read, what could not be downloaded) - said exactly.

    With three of four season files failing, the reply still said 「最近四季…沒有…成交
    紀錄」: one season was read and four were claimed.
    """
    used = [str(s) for s in found.get("seasons") or []]
    missing = [str(s) for s in found.get("seasons_unavailable") or []]
    joined = "、".join(used)
    read = f"最近四季（{joined}）" if len(used) == 4 and not missing else f"{len(used)} 季（{joined}）"
    note = (f"{'、'.join(missing)} 這 {len(missing)} 季的檔案沒下載成功，那幾季沒有查到。"
            if missing else "")
    return read, note


def _open_data_envelope(message: str, parsed: dict, found: dict) -> dict:
    from app.agent import persona

    prefix = persona.current_address_prefix()
    where = _where_label(parsed, found)
    kind = parsed.get("building_type") or "各類建物"
    stats, deals = found.get("stats") or {}, found.get("deals") or []
    seasons, missing_note = _seasons_read(found)
    meta_seasons = {"seasons": found.get("seasons"),
                    "seasons_unavailable": found.get("seasons_unavailable") or []}
    if not deals or not stats.get("count"):
        ask = ("要不要晚點再查一次，把沒下載到的那幾季補上？" if missing_note
               else "要不要把範圍放寬到整個行政區，或改看別的建物型態？")
        return {"status": progress.DONE,
                "friendly_message": prefix + f"我讀了官方實價登錄 {seasons}的資料，{where}沒有{kind}的成交紀錄。"
                                             + missing_note + ask,
                "steps": [{"tool": "real_price_open_data", "success": True, "verified": True}],
                "confirmation": None, "context_update": {},
                "meta": {"reason": "real_price_open_data_empty", "tool_loop": False,
                         **meta_seasons}}
    lines = [f"{prefix}{where}的{kind}，官方實價登錄 {seasons}共 {stats['count']} 筆成交："]
    if missing_note:
        lines.append(missing_note)
    if stats.get("total_median_wan"):
        lines.append(f"· 總價中位數 {_n(stats['total_median_wan'])} 萬"
                     f"（{_n(stats['total_min_wan'])}～{_n(stats['total_max_wan'])} 萬）")
    if stats.get("unit_median"):
        lines.append(f"· 單價中位數 每坪 {_n(stats['unit_median'])} 萬"
                     f"（{_n(stats['unit_min'])}～{_n(stats['unit_max'])} 萬）")
    lines.append("最近幾筆：")
    for deal in [d for d in deals if rp_is_ordinary(d)][:3]:
        unit = f"，每坪 {_n(deal['unit_wan_per_ping'])} 萬" if deal.get("unit_wan_per_ping") else ""
        ping = f"，{_n(deal['area_ping'])} 坪" if deal.get("area_ping") else ""
        lines.append(f"· {deal['date']} {deal['address']}：{_n(deal['total_wan'])} 萬{ping}{unit}")
    if stats.get("special_excluded"):
        lines.append(f"（另有 {stats['special_excluded']} 筆不是一般買賣（親友、持分之類），沒有算進去。）")
    if found.get("non_building_excluded"):
        lines.append(f"（同一帶另有 {found['non_building_excluded']} 筆只賣土地或車位的交易，"
                     "單價算法不同，沒有算進去。）")
    lines.append("資料來源：內政部不動產成交案件實際資訊資料，不是網路估價。")
    return {"status": progress.DONE, "friendly_message": "\n".join(lines),
            "steps": [{"tool": "real_price_open_data", "success": True, "verified": True,
                       "summary": f"{stats['count']} deals"}],
            "confirmation": None,
            "context_update": {"task_context": {"real_price_deals": len(deals)}},
            "meta": {"reason": "real_price_open_data", "tool_loop": False,
                     **meta_seasons, "deal_count": stats["count"]}}


def rp_is_ordinary(deal: dict) -> bool:
    from app.research import real_price_open_data as rp

    return rp.is_ordinary_sale(deal)


def _real_price_output_offer() -> str:
    return "需要的話，我也可以把這份結果整理成 PDF、Word 或簡報給您下載。"


def _run_real_price_query(conversation_id: str, message: str, trace: dict) -> dict | None:
    """Run the deterministic real-price query on the official page."""
    from app.agent import real_price_query
    from app.browser import real_price_agent

    parsed = real_price_query.parse(message)
    try:
        rp = real_price_agent.run(parsed, task_id=conversation_id,
                                  task_type="real_price_query")
    except Exception as e:  # noqa: BLE001
        logger.warning("real price query failed: %s", e)
        rp = {"result": "partial", "why_stopped": "query_error", "fields_detected": [],
              "filled_fields": [], "summary": ""}
    trace["real_price"] = {
        **{k: rp.get(k) for k in ("fields_detected", "filled_fields", "query_attempted",
                                  "why_stopped", "result")},
        "task_type": "real_price_query", "gateway_used": True,
        "official_page_locked": True, "query_form_agent_entered": True,
        "source_fallback_blocked": True,
        "form_candidates_count": rp.get("candidate_count"),
        "dom_form_candidates_count": rp.get("dom_candidates_count", 0),
        "uia_form_candidates_count": rp.get("uia_candidates_count", 0),
        "vision_form_candidates_count": rp.get("vision_candidates_count", 0),
    }
    from app.agent import agent_trace
    at = agent_trace.new(task_id=conversation_id, task_type="real_price_query",
                         agent_type="web_form_agent")
    agent_trace.from_perception(at, {
        "perception_sources": (["dom"] if rp.get("dom_candidates_count") else
                               (["uia"] if rp.get("uia_candidates_count") else
                                (["vision"] if rp.get("vision_candidates_count") else []))),
        "dom_candidates_count": rp.get("dom_candidates_count", 0),
        "uia_candidates_count": rp.get("uia_candidates_count", 0),
        "vision_candidates_count": rp.get("vision_candidates_count", 0)})
    at["gateway_used"] = True
    agent_trace.set_action(at, selected="query_form_fill_search",
                           executor=("dom_action_executor" if rp.get("dom_candidates_count")
                                     else "uia_action_executor"))
    agent_trace.set_verifier(at, "result_table_found" if rp.get("result") == "success"
                             else rp.get("why_stopped"))
    if rp.get("result") != "success":
        agent_trace.fail(at, rp.get("why_stopped", "query_incomplete"),
                         next_fallback="uia_or_vision" if rp.get("why_stopped") ==
                         "form_fields_not_detected" else "")
    trace["agent_trace"] = at
    loc = " ".join(x for x in (parsed.get("city"), parsed.get("district"),
                               parsed.get("keyword")) if x)
    if rp.get("result") == "success":
        summary = rp.get("summary") or "已取得查詢結果。"
        msg = (
            f"已查到 {loc} 的實價登錄資料。\n\n"
            f"查詢目標：{loc or '使用者指定區域'}\n"
            f"結果摘要：{summary}\n"
            f"下一步：{_real_price_output_offer()}"
        )
        status = progress.DONE
    elif rp.get("why_stopped") == "form_fields_not_detected":
        # Named the three perception backends, and the jargon filter then removed
        # 「DOM」 — leaving 「但 、UIA、Vision」 — while an empty {loc} left
        # 「辨識到 的查詢欄位」. A half-scrubbed template is worse than plain words.
        where = "「" + loc + "」" if loc else "你要查的地址"
        msg = ("我在官方實價登錄頁面上，不會跑去別的來源；"
               f"但這一頁目前沒有出現可以填{where}的查詢欄位，所以我沒有編一個結果給你。"
               + chr(10) * 2 +
               "下一步：等頁面完全載入後再跟我說一次，或者直接把地址給我，我換個方式查。")
        status = progress.PARTIAL
    else:
        # Said the way a person would (owner, 2026-11-10: 「回復對話口語化一點 不要太像
        # 機器人」); it was a three-part status report ending in 「下一步：」.
        why = _RP_WHY.get(rp.get("why_stopped", ""), "查到一半沒有走完")
        filled = "、".join(rp.get("filled_fields") or [])
        did = "我去官方的實價登錄網站查" + (f"「{loc}」" if loc else "") + "了"
        if filled:
            did += f"，{filled}也填好了"
        msg = (f"{did}，不過{why}，還沒拿到能確認的結果。\n\n"
               "要我再試一次嗎？還是你手邊有資料，我直接幫你整理。")
        status = progress.PARTIAL
    return {"status": status, "friendly_message": msg, "steps": [],
            "confirmation": None, "context_update": {"real_price": rp, "agent_trace": at},
            "meta": {"reason": f"real_price_{rp.get('result')}", "real_price": rp,
                     "agent_trace": at}}


_OPEN_ONLY_RE = re.compile(r"^(?:請|幫我|你幫我|麻煩)?\s*(?:打開|開啟|進入|去|開)")
_WANTS_DATA_RE = re.compile(r"查|搜尋|找|行情|成交|價格|均價")


def _asks_only_to_open(message: str) -> bool:
    """A plain 「open this site」 with nothing asked of the page."""
    text = (message or "").strip()
    return bool(_OPEN_ONLY_RE.match(text)) and not _WANTS_DATA_RE.search(text)
