"""today_briefing - the morning briefing in one call (app/agent/briefing.py).

Read-only: it looks at the owner's own calendar and reminders and asks public
sources for the weather and headlines. Each section says whether it was read;
nothing that could not be read is filled in.
"""

from __future__ import annotations

from app.agent import briefing
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_ALL = ("date", "weather", "schedule", "reminders", "payments", "news", "followups", "security")


def _available() -> bool:
    return True


def _briefing(payload: dict) -> ToolResult:
    include = tuple(s for s in (payload.get("sections") or _ALL) if s in _ALL) or _ALL
    found = briefing.gather(include, place=str(payload.get("location") or "").strip())
    read = [k for k in include if (found.get(k) or {}).get("status") == "ok"]
    missing = [k for k in include if k not in read]
    if not read:
        return ToolResult(success=False, summary="這次什麼都讀不到（行事曆、提醒和網路來源都沒有回應）。",
                          executed=True, verified=False, error_type="briefing_unavailable", data=found)
    text = briefing.summary(found)
    f = found.get("followups") or {}
    if f.get("unfinished") or f.get("skills"):
        from app.agent import followups

        followups.mark_offered(f.get("unfinished") or [], f.get("skills") or [])   # said once
    text += ("\n用你自己的話整理成晨報：先說最要緊的（快到的行程、今天要繳的），天氣一兩句，"
             "新聞挑兩三則；沒有的項目一句帶過，不要編。")
    return results.ok(text, {**found, "sections_read": read, "sections_missing": missing},
                      executed=True, verified=True,
                      verification_evidence=[f"read:{k}" for k in read])


def _map(args: dict) -> dict:
    sections = args.get("sections")
    if isinstance(sections, str):
        sections = [sections]
    return {"sections": sections or [], "location": args.get("location") or ""}


register(ToolSpec(
    name="today_briefing",
    description=("晨報／今天的總覽，一次讀完：日期和農曆、所在地天氣、今天的行程、今天還會響的提醒、"
                 "七天內要繳的費用（從使用者自己排的行程和提醒找）、新聞頭條。"
                 "使用者說「晨報」「早安」「今天有什麼事」「今天要做什麼」「今天的安排」時用這個，"
                 "不要再分開查天氣、行事曆。只要其中幾項就放 sections。"),
    parameters_schema={"type": "object", "properties": {
        "sections": {"type": "array", "items": {"type": "string", "enum": list(_ALL)},
                     "description": "要哪幾項（不給就全部）"},
        "location": {"type": "string", "description": "天氣要查的地點（不給就用使用者的所在地）"}}},
    handler=_briefing, capability=_available, payload_mapper=_map,
    risk_level="low", state=STABLE, has_integration_test=True, domain="analysis",
    capability_category="query",
))
