"""TaskContext (賈維斯化 §三) — one structured context per user-entry task, carried
from natural-language goal → planner → tool selection → local controller → verify →
response. Surfaced in 查看執行過程 (§八). Pure data; serializable.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional


@dataclass
class TaskContext:
    task_id: str = ""
    user_goal: str = ""
    intent: str = ""
    risk_level: str = "low"               # low | medium | high
    requires_confirmation: bool = False
    planner_used: bool = False
    planner_status: str = ""              # ai_planner | local_fallback | stop_confirm
    provider_health: str = ""             # brain_state code (ok/tls_error/missing_key/…)
    fallback_used: bool = False
    llm_rounds: int = 0
    tool_calls: int = 0
    local_action_count: int = 0
    search_count: int = 0
    tabs_created: int = 0
    candidate_count: int = 0
    selected_candidate: Optional[str] = None
    click_method: str = ""
    active_backend: str = ""
    stage: str = "idle"
    verification_evidence: list = field(default_factory=list)
    why_stopped: str = ""
    result: str = "pending"               # success | partial | failed | needs_confirmation

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def from_text(task_id: str, user_goal: str, *, risk_level: str = "low",
              intent: str = "") -> TaskContext:
    return TaskContext(task_id=task_id, user_goal=user_goal, intent=intent or "",
                       risk_level=risk_level,
                       requires_confirmation=risk_level == "high")
