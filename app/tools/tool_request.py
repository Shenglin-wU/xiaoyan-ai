"""request_tools — the model asks for a family of tools it was not handed.

A turn starts with the tools there is evidence for (app.agent.tool_selection). When
that guess is short, the model says which family it needs and the loop adds it for
the next round. This handler only validates the request; the loop owns the tool
surface and does the widening, so nothing here can reach past the turn's own
policy — a family withheld by tool_access_policy (code execution, say) stays
withheld however it is asked for.
"""

from __future__ import annotations

from app.agent import tool_selection
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_ASKABLE = sorted(f for f in tool_selection.FAMILIES if f != "code")


def _request(payload: dict) -> ToolResult:
    asked = [str(f).strip().lower() for f in (payload.get("families") or []) if str(f).strip()]
    valid = [f for f in asked if f in _ASKABLE]
    unknown = [f for f in asked if f not in _ASKABLE]
    if not valid:
        return results.fail(
            "unknown_tool_family",
            "沒有這類工具。可以要的類別是：" + tool_selection.catalog_text(),
            data={"unknown": unknown, "families": _ASKABLE})
    names = "、".join(tool_selection.FAMILY_PURPOSE[f] for f in valid)
    return results.ok(
        f"下一步就能用這些工具：{names}。現在直接去做。",
        data={"families": valid, "unknown": unknown},
        executed=True, verified=True, verification_evidence=["families_granted"])


def _map(args: dict) -> dict:
    fams = args.get("families") or args.get("family") or []
    if isinstance(fams, str):
        fams = [fams]
    return {"families": list(fams), "reason": str(args.get("reason") or "")}


_SPECS = [
    ToolSpec(
        name=tool_selection.REQUEST_TOOLS,
        description=(
            "這一回合先給你的是最可能用到的工具。如果要做的事需要清單上沒有的工具，"
            "不要說做不到，先呼叫這個取得那一類工具，下一步就能用。可以要的類別："
            + tool_selection.catalog_text()),
        parameters_schema={"type": "object", "properties": {
            "families": {"type": "array", "items": {"type": "string", "enum": _ASKABLE},
                         "description": "需要的工具類別，可以一次要多個"},
            "reason": {"type": "string", "description": "為什麼需要（一句話）"}},
            "required": ["families"]},
        handler=_request, capability=lambda: True, payload_mapper=_map,
        risk_level="low", state=STABLE, has_integration_test=True, domain="agent",
        capability_category="other",
    ),
]

for _spec in _SPECS:
    register(_spec)
