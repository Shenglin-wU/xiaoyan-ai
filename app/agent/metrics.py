"""Task metrics (§17) — latency/round/token counters for one task run.

Pure data + a monotonic stopwatch helper. The loop fills these in and the UI's
"查看執行過程" panel can surface them; the normal reply card stays clean. No
wall-clock dependency beyond time.monotonic (safe to import anywhere).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict
from typing import Optional


@dataclass
class TaskMetrics:
    request_accepted_ms: Optional[int] = None
    intent_understood_ms: Optional[int] = None
    route_selected_ms: Optional[int] = None
    provider_started_ms: Optional[int] = None
    provider_first_token_ms: Optional[int] = None
    first_tool_started_ms: Optional[int] = None
    tool_completed_ms: Optional[int] = None
    verification_completed_ms: Optional[int] = None
    response_first_text_ms: Optional[int] = None
    tts_first_audio_ms: Optional[int] = None
    task_completed_ms: Optional[int] = None
    time_to_first_response_ms: Optional[int] = None
    understanding_latency_ms: Optional[int] = None
    strategy_selection_ms: Optional[int] = None
    planning_latency_ms: Optional[int] = None
    provider_latency_ms: int = 0
    tool_latency_ms: int = 0
    recovery_ms: Optional[int] = None        # §11: in-action recovery time
    extraction_ms: Optional[int] = None      # §11: data extraction time
    analysis_ms: Optional[int] = None        # §11: local computation time
    verification_latency_ms: int = 0
    response_composition_ms: Optional[int] = None
    total_elapsed_ms: Optional[int] = None
    # §三 media-task latency budget (filled by the loop; absent → not measured).
    time_to_ack_ms: Optional[int] = None              # request → first progress ack
    time_to_first_action_ms: Optional[int] = None     # request → first tool executed
    time_to_media_playing_ms: Optional[int] = None    # request → media confirmed playing
    llm_rounds: int = 0
    tool_calls: int = 0
    duplicate_observations: int = 0                   # repeated snapshot of an unchanged view
    tabs_created: int = 0                             # browser tabs 小言 opened this task
    strategy_switches: Optional[int] = None  # §11: how many strategies were tried
    prompt_input_tokens: int = 0
    tools_exposed: int = 0                            # tool definitions sent on the first round
    output_tokens: int = 0
    retries: int = 0
    cache_hits: int = 0
    # Each time a check sent the model back, by kind: rounds with no tool call behind them
    # could not be traced to the check that caused them (review, 2026-10-21).
    nudges: dict = field(default_factory=dict)
    _origin: float = field(default_factory=time.monotonic, repr=False, compare=False)

    def nudge(self, kind: str) -> None:
        self.nudges[kind] = int(self.nudges.get(kind, 0)) + 1

    def mark(self, field_name: str) -> int:
        """Set one milestone once, as milliseconds since task creation."""
        if field_name not in self.__dataclass_fields__ or field_name == "_origin":
            raise ValueError(f"unknown task milestone: {field_name}")
        current = getattr(self, field_name)
        if current is None:
            current = int((time.monotonic() - self._origin) * 1000)
            setattr(self, field_name, current)
        return int(current)

    def add_usage(self, usage: Optional[dict]) -> None:
        if not usage:
            return
        self.prompt_input_tokens += int(usage.get("input_tokens") or 0)
        self.output_tokens += int(usage.get("output_tokens") or 0)

    def to_dict(self) -> dict:
        values = {k: v for k, v in asdict(self).items()
                  if v is not None and k != "_origin"}
        aliases = {
            "input_received": "request_accepted_ms",
            "understanding_completed": "intent_understood_ms",
            "route_selected": "route_selected_ms",
            "provider_started": "provider_started_ms",
            "provider_first_token": "provider_first_token_ms",
            "tool_started": "first_tool_started_ms",
            "tool_completed": "tool_completed_ms",
            "verification_completed": "verification_completed_ms",
            "response_displayed": "response_first_text_ms",
            "tts_started": "tts_first_audio_ms",
            "task_completed": "task_completed_ms",
        }
        values["milestones_ms"] = {
            public: getattr(self, internal)
            for public, internal in aliases.items()
            if getattr(self, internal) is not None
        }
        return values


class Stopwatch:
    """Monotonic stopwatch; `lap()` returns ms since the last lap/start."""

    def __init__(self) -> None:
        self._start = time.monotonic()
        self._last = self._start

    def lap(self) -> int:
        now = time.monotonic()
        ms = int((now - self._last) * 1000)
        self._last = now
        return ms

    def total_ms(self) -> int:
        return int((time.monotonic() - self._start) * 1000)
