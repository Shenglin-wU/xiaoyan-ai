"""Tool contract definitions and validation.

A tool may be exposed to the LLM only when EVERY contract field holds:
schema, route, payload mapper, real handler, runtime capability, integration
test, and (declared) result schema. validate_tool_contracts() runs at startup;
any failing tool is forced to exposed_to_llm=false with the reason logged.

Tool states:
  stable   — real + tested + exposed to the LLM
  beta     — handler exists, exposed only in test mode
  staged   — spec only, never exposed
  disabled — capability missing
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

from app.tools.results import ToolResult

# Local contract errors: if an EXPOSED tool ever returns one of these, the tool
# is locally broken — the loop stops immediately instead of letting the model
# spin. These must never reach a tool the LLM can call (that's a contract bug).
LOCAL_CONTRACT_ERRORS = (
    "unknown_action", "staged_not_wired", "handler_missing",
    "vision_unavailable", "unknown_tool", "not_implemented",
)

STABLE = "stable"
BETA = "beta"
STAGED = "staged"
DISABLED = "disabled"


def valid_json_schema(schema: object) -> bool:
    """Basic JSON-Schema sanity for a tool's parameters object."""
    if not isinstance(schema, dict):
        return False
    if schema.get("type") != "object":
        return False
    props = schema.get("properties", {})
    if not isinstance(props, dict):
        return False
    req = schema.get("required", [])
    if not isinstance(req, list):
        return False
    # every required key must be declared in properties
    return all(r in props for r in req)


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters_schema: dict
    handler: Optional[Callable[[dict], ToolResult]] = None
    capability: Callable[[], bool] = lambda: True
    payload_mapper: Optional[Callable[[dict], dict]] = None  # explicit, never name.replace
    risk_level: str = "low"
    state: str = STAGED
    has_integration_test: bool = False  # declares intent; real evidence comes from manifest
    domain: str = "general"
    # Explicit permission capability category (Module E2). When set, the permission
    # matrix uses THIS instead of guessing from the tool name. Values match
    # app.agent.tool_permission_matrix capabilities (media / external_commit /
    # compose / query / file / desktop / browser / other). Empty = infer from name.
    capability_category: str = ""

    def contract(self) -> dict:
        """Per-field contract status used for the startup audit.

        Every field is checked for real — no field passes by assumption. The
        integration-test field is backed by the test-generated manifest, not the
        hand-set boolean alone.
        """
        from app.tools import manifest

        has_schema = valid_json_schema(self.parameters_schema)
        has_mapper = callable(self.payload_mapper)        # explicit mapper required
        has_handler = callable(self.handler)
        has_route = has_handler and has_mapper            # routable == handler + mapper
        try:
            has_capability = bool(self.capability())
        except Exception:  # noqa: BLE001
            has_capability = False
        # Evidence = the tool declares a test AND the manifest has a passing
        # entry for the current app version.
        test_evidence = bool(self.has_integration_test) and manifest.has_passing_test(self.name)

        exposed = bool(
            has_schema and has_route and has_handler and has_capability
            and self.state == STABLE and test_evidence
        )
        return {
            "tool": self.name,
            "schema": has_schema,
            "route": has_route,
            "mapper": has_mapper,
            "handler": has_handler,
            "capability": has_capability,
            "integration_test": test_evidence,
            "state": self.state,
            "exposed_to_llm": exposed,
        }
