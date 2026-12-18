"""Privacy-safe product quality telemetry and the 90-point release scorecard.

Only coarse intent/route labels, status, timings, counters, and error codes are
stored. User messages, assistant text, URLs, account data, file paths, and tool
payloads are deliberately excluded.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import re
import threading
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

from app import RELEASE_VERSION, paths
from app.agent import progress
from app.runtime import quality_session


_LOCK = threading.Lock()
_FILENAME = "quality_metrics.jsonl"
_MAX_EVENTS = 1000
_SAFE_LABEL = re.compile(r"[^a-zA-Z0-9_.:-]+")
_TIMING_FIELDS = {
    "request_accepted_ms", "intent_understood_ms", "route_selected_ms",
    "provider_started_ms", "provider_first_token_ms", "first_tool_started_ms",
    "tool_completed_ms", "verification_completed_ms", "response_first_text_ms",
    "tts_first_audio_ms", "task_completed_ms",
    "time_to_first_response_ms", "understanding_latency_ms",
    "strategy_selection_ms", "planning_latency_ms", "provider_latency_ms",
    "tool_latency_ms", "verification_latency_ms", "response_composition_ms",
    "total_elapsed_ms", "time_to_ack_ms", "time_to_first_action_ms",
    "time_to_media_playing_ms",
}
_COUNT_FIELDS = {"llm_rounds", "tool_calls", "retries", "cache_hits",
                 "strategy_switches", "duplicate_observations", "tabs_created"}
_NON_FIELD_EVIDENCE_MODES = {"test", "automated", "benchmark", "acceptance", "ci"}
_FIELD_EVIDENCE_MODES = {"web", "fast", "voice_direct", "remote_relay"}
_UNVERSIONED_RELEASE_VALUES = {None, "", "null", "none", "unknown"}


def _path() -> Path:
    return paths.LOGS_PATH / _FILENAME


def _release_version() -> str:
    return str(RELEASE_VERSION or "dev").strip() or "dev"


def _matches_current_release(row: dict[str, Any], current_version: str | None = None) -> bool:
    del current_version
    return quality_session.matches(row)


# The turn statuses are Chinese words (progress.DONE = 「已完成」) and _label keeps only
# ASCII, so every row since this file began said status "unknown": a failed turn could not
# be told from one waiting on the owner (2026-11-09).
_STATUS_LABELS = {progress.DONE: "done", progress.PARTIAL: "partial", progress.FAILED: "failed",
                  progress.CANCELLED: "cancelled", progress.NEEDS_USER_ATTENTION: "needs_user",
                  progress.WAITING_CONFIRMATION: "waiting_confirmation"}


def _label(value: Any, default: str = "unknown") -> str:
    cleaned = _SAFE_LABEL.sub("_", str(value or "").strip().lower()).strip("_")
    return (cleaned or default)[:60]


from app.runtime import numbers  # noqa: E402

_number = numbers.non_negative


def _append(event: dict[str, Any]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {"recorded_at": dt.datetime.now().isoformat(timespec="seconds"), **event}
    encoded = json.dumps(row, ensure_ascii=True, separators=(",", ":"))
    with _LOCK:
        # One line appended; the file is cut back to the newest events only once it has
        # grown well past them. It was read and rewritten whole on every turn (833 KB,
        # ~12 ms before the reply returned; speed review, 2026-11-07).
        with path.open("a", encoding="utf-8") as fh:
            fh.write(encoded + "\n")
        if path.stat().st_size > 3_000_000:
            existing = path.read_text(encoding="utf-8", errors="replace").splitlines()
            path.write_text("\n".join(existing[-_MAX_EVENTS:]) + "\n", encoding="utf-8")


def record_turn(result: dict[str, Any], understanding: dict[str, Any] | None = None,
                *, request_id: str = "") -> None:
    """Record one terminal chat turn without retaining conversational content."""
    if not isinstance(result, dict):
        return
    understanding = understanding or {}
    status = result.get("status")
    if status == progress.WAITING_CONFIRMATION:
        return
    terminal = status in {progress.DONE, progress.PARTIAL, progress.FAILED,
                          progress.CANCELLED, progress.NEEDS_USER_ATTENTION}
    if not terminal:
        return

    metrics = result.get("metrics") or {}
    safe_metrics: dict[str, float | int] = {}
    for key in _TIMING_FIELDS:
        value = _number(metrics.get(key))
        if value is not None:
            safe_metrics[key] = value
    for key in _COUNT_FIELDS:
        value = _number(metrics.get(key))
        if value is not None:
            safe_metrics[key] = int(value)

    nudges = {str(k)[:24]: int(v) for k, v in (metrics.get("nudges") or {}).items()
              if isinstance(v, (int, float))}
    steps = result.get("steps") or []
    tool_steps = [step for step in steps if isinstance(step, dict) and step.get("tool")]
    executed = [step for step in tool_steps if step.get("success")]
    verified = [step for step in executed if step.get("verified")]
    failures = [step for step in tool_steps if not step.get("success")]
    last_error = failures[-1].get("error_type") if failures else result.get("error_type")
    meta = result.get("meta") or {}
    if meta.get("route") or result.get("route"):
        route = meta.get("route") or result.get("route")
    elif meta.get("tool_loop") is False:
        route = "deterministic_tool" if tool_steps else "direct_local"
    else:
        route = "tool_loop" if tool_steps else "direct"
    client_mode = _label(understanding.get("quality_client_mode"), "unknown")
    evidence_source = _label(understanding.get("quality_source"), "unknown")
    field_evidence = (
        client_mode in _FIELD_EVIDENCE_MODES
        and client_mode not in _NON_FIELD_EVIDENCE_MODES
    )

    direct_reason = _label(meta.get("reason"), "")
    intent_label = _label(understanding.get("intent"))
    if direct_reason.startswith("direct_"):
        intent_label = direct_reason

    identity = quality_session.event_identity(create=True)
    provider = meta.get("provider") or result.get("provider") or "none"
    request_id = str(request_id or "")
    tools = sorted({_label(step.get("tool")) for step in tool_steps})[:12]
    _append({
        "kind": "task_turn",
        "event_id": uuid.uuid4().hex,
        "request_correlation_id": (
            hashlib.sha256(request_id.encode("utf-8")).hexdigest()[:16]
            if request_id else ""
        ),
        **identity,
        "intent": intent_label,
        "route": _label(route),
        "provider": _label(provider, "none"),
        "execution_kind": "agent_loop" if meta.get("tool_loop") is not False else "deterministic",
        "tools": tools,
        "status": _STATUS_LABELS.get(status) or _label(status),
        "success": status == progress.DONE,
        "partial": status == progress.PARTIAL,
        "cancelled": status == progress.CANCELLED,
        "tool_steps": len(tool_steps),
        "executed_steps": len(executed),
        "verified_steps": len(verified),
        "error_type": _label(last_error, "none"),
        "evidence_source": evidence_source,
        "client_mode": client_mode,
        "field_evidence": field_evidence,
        "metrics": safe_metrics,
        "nudges": nudges,
    })


def events(limit: int = 500) -> list[dict[str, Any]]:
    path = _path()
    if not path.exists():
        return []
    with _LOCK:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-max(1, limit):]
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
            if isinstance(row, dict) and row.get("kind") == "task_turn":
                rows.append(row)
        except json.JSONDecodeError:
            continue
    return rows


_percentile = numbers.percentile


def summary(limit: int = 500) -> dict[str, Any]:
    all_rows = events(limit)
    current_version = _release_version()
    active_session = quality_session.current(create=False)
    field_rows = [
        row for row in all_rows
        if row.get("field_evidence") is True
    ]
    rows = [row for row in field_rows if quality_session.matches(row, active_session)]
    legacy_unversioned = sum(
        1 for row in all_rows
        if str(row.get("release_version") or "").strip().lower() in _UNVERSIONED_RELEASE_VALUES
    )
    completed = sum(1 for row in rows if row.get("success"))
    partial = sum(1 for row in rows if row.get("partial"))
    cancelled = sum(1 for row in rows if row.get("cancelled"))
    executed = sum(int(row.get("executed_steps") or 0) for row in rows)
    verified = sum(int(row.get("verified_steps") or 0) for row in rows)
    timing_values: dict[str, list[float]] = {}
    for row in rows:
        for key, value in (row.get("metrics") or {}).items():
            if key not in _TIMING_FIELDS:
                continue
            number = _number(value)
            if number is not None:
                timing_values.setdefault(key, []).append(number)
    timings = {key: {"samples": len(values),
                     "p50_ms": _percentile(values, 0.5),
                     "p95_ms": _percentile(values, 0.95),
                     "max_ms": round(max(values), 1)}
               for key, values in sorted(timing_values.items())}
    errors = Counter(row.get("error_type") for row in rows
                     if row.get("error_type") not in (None, "", "none"))
    intents = Counter(row.get("intent", "unknown") for row in rows)
    routes = Counter(row.get("route", "unknown") for row in rows)
    valid_intents = {name for name in intents if name not in {"", "unknown"}}
    valid_routes = {name for name in routes if name not in {"", "unknown"}}
    return {
        "task_count": len(rows),
        "completed": completed,
        "partial": partial,
        "cancelled": cancelled,
        "task_success_rate": round(completed / len(rows), 4) if rows else None,
        "executed_steps": executed,
        "verified_steps": verified,
        "verified_action_rate": round(verified / executed, 4) if executed else None,
        "timings": timings,
        "top_errors": [{"error_type": key, "count": count}
                       for key, count in errors.most_common(10)],
        "intent_mix": [{"intent": key, "count": count}
                       for key, count in intents.most_common(12)],
        "route_mix": [{"route": key, "count": count}
                      for key, count in routes.most_common(12)],
        "distinct_intents": len(valid_intents),
        "distinct_routes": len(valid_routes),
        "tool_backed_task_count": sum(1 for row in rows if int(row.get("tool_steps") or 0) > 0),
        "excluded_non_field_events": len(all_rows) - len(rows),
        "legacy_unversioned_events": legacy_unversioned,
        "using_legacy_unversioned_fallback": False,
        "release_version": current_version,
        "git_commit": str((active_session or {}).get("git_commit") or ""),
        "quality_session_id": str((active_session or {}).get("quality_session_id") or ""),
        "privacy": "no_messages_urls_accounts_paths_or_payloads",
    }


def scorecard(min_task_samples: int = 30, min_voice_samples: int = 20,
              min_intents: int = 5, min_routes: int = 3,
              min_verified_actions: int = 10, min_tts_samples: int = 10) -> dict[str, Any]:
    """Return honest release gates; no numerical score before evidence is sufficient."""
    from app.voice import latency_metrics

    task = summary()
    voice = latency_metrics.summary()
    total_timing = ((task.get("timings") or {}).get("total_elapsed_ms") or {})
    speech_timing = ((voice.get("metrics") or {}).get("speech_end_to_text_ms") or {})
    tts_timing = ((voice.get("metrics") or {}).get("response_to_tts_ms") or {})
    min_task_timing_samples = max(1, math.ceil(min_task_samples * 0.8))
    task_ready = (
        task["task_count"] >= min_task_samples
        and task.get("distinct_intents", 0) >= min_intents
        and task.get("distinct_routes", 0) >= min_routes
        and int(total_timing.get("samples") or 0) >= min_task_timing_samples
    )
    action_ready = task_ready and task.get("executed_steps", 0) >= min_verified_actions
    voice_ready = (
        voice["recognition_count"] >= min_voice_samples
        and int(speech_timing.get("samples") or 0) >= min_voice_samples
    )
    tts_ready = voice_ready and int(tts_timing.get("samples") or 0) >= min_tts_samples
    total_p95 = ((task.get("timings") or {}).get("total_elapsed_ms") or {}).get("p95_ms")
    speech_p95 = ((voice.get("metrics") or {}).get("speech_end_to_text_ms") or {}).get("p95_ms")
    tts_p95 = ((voice.get("metrics") or {}).get("response_to_tts_ms") or {}).get("p95_ms")
    gates = [
        _gate("task_success_rate", task_ready, task.get("task_success_rate"), 0.90, "gte"),
        _gate("verified_action_rate", action_ready, task.get("verified_action_rate"), 0.95, "gte"),
        _gate("task_total_p95_ms", task_ready, total_p95, 5000, "lte"),
        _gate("recognition_failure_rate", voice_ready,
              voice.get("recognition_failure_rate"), 0.05, "lte"),
        _gate("speech_end_to_text_p95_ms", voice_ready, speech_p95, 2500, "lte"),
        _gate("response_to_tts_p95_ms", tts_ready, tts_p95, 700, "lte"),
    ]
    ready = all(gate["evidence_ready"] for gate in gates)
    passed = sum(1 for gate in gates if gate.get("passed"))
    score = round(passed / len(gates) * 100, 1) if ready else None
    return {
        "target_score": 90,
        "measured_score": score,
        "evidence_ready": ready,
        "release_gate_passed": bool(ready and score is not None and score >= 90),
        "gates": gates,
        "sample_requirements": {
            "task_turns": min_task_samples,
            "distinct_intents": min_intents,
            "distinct_routes": min_routes,
            "task_total_latency_samples": min_task_timing_samples,
            "executed_tool_actions": min_verified_actions,
            "voice_recognitions": min_voice_samples,
            "voice_stt_latency_samples": min_voice_samples,
            "tts_start_latency_samples": min_tts_samples,
        },
        "sample_progress": {
            "task_turns": task["task_count"],
            "distinct_intents": task.get("distinct_intents", 0),
            "distinct_routes": task.get("distinct_routes", 0),
            "task_total_latency_samples": int(total_timing.get("samples") or 0),
            "executed_tool_actions": task.get("executed_steps", 0),
            "voice_recognitions": voice["recognition_count"],
            "voice_stt_latency_samples": int(speech_timing.get("samples") or 0),
            "tts_start_latency_samples": int(tts_timing.get("samples") or 0),
        },
        "missing_evidence": [
            name for name, required in {
                "task_turns": task["task_count"] >= min_task_samples,
                "distinct_intents": task.get("distinct_intents", 0) >= min_intents,
                "distinct_routes": task.get("distinct_routes", 0) >= min_routes,
                "task_total_latency_samples": int(total_timing.get("samples") or 0) >= min_task_timing_samples,
                "executed_tool_actions": task.get("executed_steps", 0) >= min_verified_actions,
                "voice_recognitions": voice["recognition_count"] >= min_voice_samples,
                "voice_stt_latency_samples": int(speech_timing.get("samples") or 0) >= min_voice_samples,
                "tts_start_latency_samples": int(tts_timing.get("samples") or 0) >= min_tts_samples,
            }.items() if not required
        ],
        "task_quality": task,
        "voice_quality": voice,
        "honesty": "score_is_null_until_minimum_real_samples_exist",
    }


def _gate(name: str, evidence_ready: bool, value: Any, target: float,
          direction: str) -> dict[str, Any]:
    number = _number(value)
    passed = None
    if evidence_ready and number is not None:
        passed = number >= target if direction == "gte" else number <= target
    return {"name": name, "value": number, "target": target,
            "direction": direction, "evidence_ready": evidence_ready and number is not None,
            "passed": passed}
