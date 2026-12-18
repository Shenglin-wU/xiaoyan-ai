"""The values that mean 「nothing matched」, and the rule for reading them.

Three layers of the routing chain end with a fall-through:

    understanding.understand   -> intent  "chat_or_unknown"
    target_resolver.resolve    -> stage   "pure_chat"
    task_complexity.classify   -> reason  "semantic_response_required"

Each is produced when NO rule recognised the turn. None of them is a finding.

Reading one as a positive category is the single most expensive mistake this
codebase has made. Every instance produced either a fake success or a dead end:

  * `tool_access_policy` read the `pure_chat` stage as 「the user is just chatting」
    and removed all 75 tools. The model, still told by the system prompt that it
    operates this computer, answered MALFORMED_FUNCTION_CALL with empty text —
    which the user saw as 「這次的回應被截斷了」.
  * The same reading made 「幫我建一個純文字檔」, 「幫我做一個 Excel」 and
    「學這個技能」 arrive with nothing to act with, so the model could only promise.
  * `latency_policy` handed its tightest deadline to every unidentified turn,
    killing 「幫我寫一份社區停電通知草稿」 at 8.1s.
  * An L1 owner that could not deliver ended the turn instead of escalating.

The rule, and it is not subtle:

    A fall-through value may be used to ask 「did anything recognise this?」.
    It may NEVER be turned into a decision about what the turn IS.

Detecting 「we do not know」 is exactly what these values are for — inheriting a
previous intent, scoring confidence lower, deciding to ask. Converting 「we do not
know」 into 「therefore it is conversation」 is the error.

`scripts/architecture_health_check.py` fails the build on a new raw comparison
against these literals, so the next one has to be justified rather than typed.
"""

from __future__ import annotations

from typing import Any

UNRESOLVED_INTENT = "chat_or_unknown"
UNRESOLVED_STAGE = "pure_chat"
UNRESOLVED_REASON = "semantic_response_required"

SENTINELS = (UNRESOLVED_INTENT, UNRESOLVED_STAGE, UNRESOLVED_REASON)


def intent_unresolved(understanding: dict[str, Any] | None) -> bool:
    """True when understanding could not name the intent."""
    return str((understanding or {}).get("intent") or "").strip() == UNRESOLVED_INTENT


def stage_unresolved(resolution: dict[str, Any] | None) -> bool:
    """True when the target resolver found no site, app or publish target."""
    r = resolution or {}
    return UNRESOLVED_STAGE in (str(r.get("action_stage") or ""),
                                str(r.get("target_type") or ""))


def reason_unresolved(decision: Any) -> bool:
    """True when the complexity classifier matched no rule."""
    reason = getattr(decision, "reason", None)
    if reason is None and isinstance(decision, dict):
        reason = decision.get("reason")
    return str(reason or "").strip() == UNRESOLVED_REASON
