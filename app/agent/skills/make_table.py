"""SKILL: make_table — turn pasted delimited rows into a downloadable CSV/Excel
table (Phase 4, general tool-type skill).

General capability (anyone can use), tool-type: it runs the qualified `make_table`
tool through the ONE executor (which writes the artifact + verifies it by reading
it back). It does not seize the computer and needs no API key.

Scope (conservative, documented): the DETERMINISTIC case — the user pasted rows
with a consistent delimiter (tab / comma / 、 / 全形逗號 / 多個空白) AND asked to
「做成表格 / 做成 Excel / 轉成 csv」. The block is parsed locally into rows and
handed to the tool. A fuzzy「幫我把這些資料整理成表」without pasted delimited rows
is deliberately NOT claimed — it falls to the general loop, which structures the
data with the model and calls the SAME exposed make_table tool.

Mutual exclusivity: excludes paste/routine/calculate at the precondition layer and
needs a tabular paste (not a document path), so it is disjoint from read_document
and the draft/profile/real-price skills. Tier-2 (after the conversation-control
interceptors), so a pending confirmation / interrupt is never preempted.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Optional

from app.agent.skills.spec import Preconditions, Safety, SkillSpec, Steps

HANDLER = "run_make_table"

# Lowercased cues (Chinese unaffected by lower(); english/excel matched case-insensitively).
_TABLE_CUES = ("做表", "做一張表", "做成表", "做成excel", "做成 excel", "做成csv", "做成 csv",
               "轉成excel", "轉成 excel", "轉成csv", "轉成 csv", "整理成表", "整理成一張表",
               "弄成表格", "表格化", "製表", "存成excel", "存成csv", "匯出成表", "做成表格",
               "整理成表格", "做成一張表")
_EXCEL_CUES = ("excel", "xlsx", "試算表")
# (delimiter, is_regex) in priority order.
_DELIMS = (("\t", False), (",", False), ("，", False), ("、", False), (r"\s{2,}", True))


def _has_table_cue(message: str) -> bool:
    m = (message or "").lower()
    return any(cue in m for cue in _TABLE_CUES)


def _wants_excel(message: str) -> bool:
    m = (message or "").lower()
    return any(cue in m for cue in _EXCEL_CUES)


def _split_line(line: str, delim: str, regex: bool) -> list[str]:
    parts = re.split(delim, line) if regex else line.split(delim)
    return [p.strip() for p in parts if p.strip() != ""]


def _parse_tabular_block(message: str) -> Optional[list[list[str]]]:
    """Find the consistent delimited rows in a pasted block. Picks the delimiter
    that yields the most rows of the SAME field count (>=2), so an instruction line
    (different/zero field count) is dropped. Returns rows, or None if none found."""
    lines = [ln.strip() for ln in (message or "").splitlines() if ln.strip()]
    if len(lines) < 2:
        return None
    best: Optional[tuple[int, list[list[str]]]] = None
    for delim, regex in _DELIMS:
        rows = [_split_line(ln, delim, regex) for ln in lines]
        counts = [len(r) for r in rows if len(r) >= 2]
        if not counts:
            continue
        mode_len, mode_n = Counter(counts).most_common(1)[0]
        if mode_n >= 2 and (best is None or mode_n > best[0]):
            best = (mode_n, [r for r in rows if len(r) == mode_len])
    return best[1] if best else None


def _eligible(message: str, context: Optional[dict] = None) -> bool:
    from app.agent.skills import calculate as calc
    from app.agent.skills import routine_reminder as routine
    from app.agent.skills import style_learning_from_paste as paste

    msg = message or ""
    if paste._eligible(msg, context) or routine._eligible(msg, context):
        return False
    if calc._eligible(msg, context):
        return False
    if not _has_table_cue(msg):
        return False
    return _parse_tabular_block(msg) is not None


def run(message: str, conversation_id: str) -> Optional[dict]:
    """Parse the pasted rows, build the table through the qualified tool, and
    present the downloadable artifact. None to fall back if nothing parsed."""
    from app.agent import executor, progress

    rows = _parse_tabular_block(message or "")
    if not rows:
        return None
    fmt = "xlsx" if _wants_excel(message) else "csv"
    res = executor.run_tool("make_table",
                            {"rows": rows, "format": fmt, "task_id": conversation_id},
                            confirmed=False)
    if not res.success:
        return {"status": progress.PARTIAL,
                "friendly_message": res.error_message or "這份資料我做不成表格。",
                "steps": [], "confirmation": None, "context_update": {},
                "metrics": {"llm_rounds": 0, "tool_calls": 1},
                "meta": {"reason": "make_table_failed", "error_type": res.error_type}}
    d = res.data
    label = "Excel" if d.get("format") == "xlsx" else "CSV"
    from app.agent import persona

    friendly = (f"{persona.current_address_prefix()}已經幫你做成一份 {label} 表格，"
                f"共 {d.get('row_count', 0)} 列、{d.get('col_count', 0)} 欄，"
                f"可以在下方下載。\n{d.get('preview', '')}")
    return {
        "status": progress.DONE,
        "friendly_message": friendly,
        "steps": [],
        "confirmation": None,
        "context_update": {"artifacts": [d["artifact_id"]]},
        "metrics": {"llm_rounds": 0, "tool_calls": 1},
        "meta": {"reason": "make_table", "tool_loop": False,
                 "table": {k: d.get(k) for k in ("format", "row_count", "col_count")}},
    }


SKILL = SkillSpec(
    name="make_table",
    intent_description=(
        "使用者貼了一段有固定分隔(逗號/Tab/、/空白)的資料,要小言『整理成表格/做成 Excel/"
        "轉成 CSV』成一個可下載的檔案。本機做表、不搶電腦,產出檔案連結而非把表貼在訊息裡。"
    ),
    trigger_examples={
        "positive": ["幫我做成excel：\n名稱,數量\n蘋果,12\n香蕉,8",
                     "這些整理成表格\nA\t1\nB\t2", "轉成csv：蘋果、12 香蕉、8"],
        "negative": ["幫我寫一篇貼文", "幫我算這幾個的平均 35 42", "讀 C:\\a.xlsx",
                     "學我這些貼文的風格<貼了多篇>"],
    },
    preconditions=Preconditions(custom=_eligible),
    required_tools=("make_table",),
    steps=Steps.deterministic(HANDLER),
    output_contract="table_artifact",
    safety=Safety(risk="low", external_side_effect=False),
    priority_hint=64,
    enabled=True,
    kind="tool",
    tier=2,
    intent_key="make_table",
    requested_actions=("make_table",),
)
# Eligibility + execution both here; the router calls `run` on a tier-2 gate.
# Registered by registry.ensure_loaded().
