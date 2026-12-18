"""Execution budget (開發指令 §3) — bound LLM rounds / strategy switches /
source failures / repeated actions / time, so a task converges fast and never
spins. The point is NOT to raise the step cap to hide a runaway; it is to stop
exploring once data is obtained, mark dead sources, and switch strategy.

Pure + offline-testable. The loop consults it each round; the router seeds it.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

DEFAULTS = {
    "max_llm_rounds": 6,
    "max_strategy_switches": 3,
    "max_source_failures": 3,
    "soft_time_limit_ms": 30000,
    "hard_time_limit_ms": 60000,
}


@dataclass
class ExecutionBudget:
    max_llm_rounds: int = DEFAULTS["max_llm_rounds"]
    max_strategy_switches: int = DEFAULTS["max_strategy_switches"]
    max_source_failures: int = DEFAULTS["max_source_failures"]
    soft_time_limit_ms: int = DEFAULTS["soft_time_limit_ms"]
    hard_time_limit_ms: int = DEFAULTS["hard_time_limit_ms"]

    rounds: int = 0
    strategy_switches: int = 0
    source_failures: int = 0
    repeated_actions: int = 0
    _t0: float = field(default_factory=time.monotonic)
    dead_sources: set = field(default_factory=set)

    # Publish/outcome tasks legitimately need more decision rounds than a simple
    # query; the loop can extend the round budget for them.
    def for_publish(self) -> "ExecutionBudget":
        self.max_llm_rounds = max(self.max_llm_rounds, 8)
        return self

    def record_round(self) -> None:
        self.rounds += 1

    def record_strategy_switch(self) -> None:
        self.strategy_switches += 1

    def record_source_failure(self, url: str = "") -> None:
        self.source_failures += 1
        if url:
            self.dead_sources.add(url)

    def is_dead_source(self, url: str) -> bool:
        return url in self.dead_sources

    def record_repeat(self) -> None:
        """Count a repeated action for the execution trace.

        There used to be a max_repeated_action setting beside this counter, and
        should_stop never looked at it — a number that read like an enforced rule and
        governed nothing. The real repeat guard is LOOP_REPEAT_LIMIT in the loop, which
        stops an identical signature after three tries and switches strategy. Rather
        than add a second, conflicting limit, the counter stays as what it actually
        is: something the 查看執行過程 panel reports.
        """
        self.repeated_actions += 1

    def elapsed_ms(self) -> int:
        return int((time.monotonic() - self._t0) * 1000)

    def over_hard_time(self) -> bool:
        return self.elapsed_ms() >= self.hard_time_limit_ms

    def should_stop(self) -> tuple[bool, str]:
        """Return (stop, reason). Reason is a machine code the loop narrates."""
        if self.over_hard_time():
            return True, "hard_time_limit"
        if self.rounds >= self.max_llm_rounds:
            return True, "max_llm_rounds"
        if self.strategy_switches > self.max_strategy_switches:
            return True, "max_strategy_switches"
        if self.source_failures > self.max_source_failures:
            return True, "max_source_failures"
        return False, ""

    def to_dict(self) -> dict:
        return {"max_llm_rounds": self.max_llm_rounds, "rounds": self.rounds,
                "strategy_switches": self.strategy_switches,
                "source_failures": self.source_failures,
                "repeated_actions": self.repeated_actions,
                "elapsed_ms": self.elapsed_ms(),
                "dead_sources": sorted(self.dead_sources)}


def from_understanding(understanding: Optional[dict] = None) -> ExecutionBudget:
    b = ExecutionBudget()
    if (understanding or {}).get("content_task_level") in ("publish_content", "schedule_content"):
        b.for_publish()
    return b
