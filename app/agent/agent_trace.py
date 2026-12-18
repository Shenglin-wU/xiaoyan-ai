"""Unified Agent Trace (通用 Agent 核心 §九) — ONE diagnosable record every task produces,
so the "查看執行過程" panel shows what the brain saw, what the hands did, and what the
verifier concluded — never just "找到 16 個候選 / 讀不到欄位".

It is assembled from the real layer outputs (perception_hub / operation_gateway /
action_verifier / executor), so it reflects the actual run, not a narration. Pure dict
builder; site-agnostic.
"""

from __future__ import annotations

from typing import Any, Optional

# The canonical universal Agent Loop (named so it's one pipeline, not per-site scripts).
PIPELINE = ("intent_understanding", "task_state", "planner", "perception_layer",
            "operation_gateway", "action_executor", "action_verifier", "memory", "response")


def new(*, task_id: str = "", task_type: str = "", agent_type: str = "") -> dict[str, Any]:
    """A fresh trace with all §九 fields defaulted."""
    return {
        "task_id": task_id, "task_type": task_type, "agent_type": agent_type,
        "pipeline": list(PIPELINE),
        "gateway_used": False,
        "perception_sources": [],
        "dom_available": False, "dom_reason": "",
        "dom_candidates_count": 0, "uia_candidates_count": 0, "vision_candidates_count": 0,
        "perception_confidence": 0.0, "perception_decision": "unknown",
        "perception_conflicts": [],
        "selected_action": None, "action_executor_used": None,
        "verifier_result": None, "blocked_by": None, "why_failed": None,
        "next_fallback": None,
    }


def from_perception(tr: dict, obs: Optional[dict]) -> dict:
    """Fill the perception fields from a perception_hub.observe() result."""
    o = obs or {}
    tr["perception_sources"] = o.get("perception_sources", []) or []
    tr["dom_available"] = "dom" in tr["perception_sources"]
    tr["dom_reason"] = o.get("dom_reason", "")
    tr["dom_candidates_count"] = o.get("dom_candidates_count", 0)
    tr["uia_candidates_count"] = o.get("uia_candidates_count", 0)
    tr["vision_candidates_count"] = o.get("vision_candidates_count", 0)
    tr["perception_confidence"] = o.get("perception_confidence", 0.0)
    tr["perception_decision"] = o.get("perception_decision", "unknown")
    tr["perception_conflicts"] = o.get("perception_conflicts", []) or []
    if not tr["perception_sources"]:
        tr["next_fallback"] = tr["next_fallback"] or "uia_or_vision"
    return tr


def from_gateway(tr: dict, gw: Optional[dict]) -> dict:
    """Fill gateway fields from an operation_gateway result (carries gateway_trace)."""
    g = (gw or {}).get("gateway_trace") or {}
    tr["gateway_used"] = True
    if g.get("status") in ("blocked", "cancelled"):
        tr["blocked_by"] = g.get("why_failed")
    return tr


def set_action(tr: dict, *, selected: str = "", executor: str = "") -> dict:
    if selected:
        tr["selected_action"] = selected
    if executor:
        tr["action_executor_used"] = executor
    return tr


def set_verifier(tr: dict, result: Any) -> dict:
    tr["verifier_result"] = result
    return tr


def fail(tr: dict, why: str, *, next_fallback: str = "") -> dict:
    tr["why_failed"] = why
    if next_fallback:
        tr["next_fallback"] = next_fallback
    return tr
