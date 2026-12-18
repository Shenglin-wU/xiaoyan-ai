"""SKILL: real_price_query — answer a 實價登錄 (official real-price registry) query
via the deterministic Query Form Agent on the locked official page (Phase 3).

Tool-type (kind="tool") but NETWORK/BROWSER-backed: execution opens the official
government page through the operation gateway + form agent. Per the project rules
this skill ONLY owns the "when am I selected" decision; the EXECUTION (page lock,
web_task_entry, form agent, outcome verification, honest no-fields message) stays
verbatim in router._run_real_price_query — ZERO behaviour change.

Eligibility mirrors the legacy router guard EXACTLY: the deterministically-resolved
task type (target_resolver.resolve -> understanding.target_resolution.task_type) is
"real_price_query". The runtime AND-condition the router keeps separately
(`trace.web_task_entry_entered`, i.e. the official page actually opened) is part of
EXECUTION, not selection, so it is not duplicated here.
"""

from __future__ import annotations

from typing import Optional

from app.agent.skills.spec import Preconditions, Safety, SkillSpec, Steps

HANDLER = "run_real_price_query"

TASK_TYPE = "real_price_query"


def _eligible(message: str, context: Optional[dict] = None) -> bool:
    ctx = context or {}
    u = ctx.get("understanding") or {}
    return (u.get("target_resolution") or {}).get("task_type") == TASK_TYPE


SKILL = SkillSpec(
    name="real_price_query",
    intent_description=(
        "使用者要查『實價登錄』官方成交資料(某縣市某區某路段的大樓/華廈成交價、每坪單價等)。"
        "走官方頁面的查詢表單代理,讀官方資料、在地計算,不發布、不寫新內容。"
    ),
    trigger_examples={
        "positive": ["幫我查實價登錄 台中市西屯區文心路附近大樓的成交價",
                     "台北市大安區的實價登錄均價", "查一下新北板橋這條路的成交單價"],
        "negative": ["幫我寫一篇貼文", "學我這些貼文的風格", "每天提醒我", "幫我配一張圖"],
    },
    preconditions=Preconditions(custom=_eligible),
    required_tools=(),
    steps=Steps.deterministic(HANDLER),
    output_contract="real_price_result",
    safety=Safety(risk="low", external_side_effect=False),
    priority_hint=75,
    enabled=True,
    kind="tool",
    tier=2,
    intent_key="real_price_query",
    requested_actions=("query_official_data",),
)
# Eligibility lives here; execution stays in router._run_real_price_query (tier-2,
# full context: page lock / web_task_entry / form agent). Registered explicitly by
# registry.ensure_loaded().
