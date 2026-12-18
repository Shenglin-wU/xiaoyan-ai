"""Privacy-safe voice latency history and percentile reporting.

Only timing, backend names, and coarse reason codes are stored. Transcripts,
audio, account data, and API payloads are deliberately excluded.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import threading
from pathlib import Path
from typing import Any

from app import RELEASE_VERSION, paths
from app.runtime import quality_session


_LOCK = threading.Lock()
_MAX_EVENTS = 500
_FILENAME = "voice_latency.jsonl"
_UNVERSIONED_RELEASE_VALUES = {None, "", "null", "none", "unknown"}
_AMBIENT_IGNORE_REASONS = {
    "ambient_ignored",
    "background_noise",
    "no_speech",
    "no_stt_result",
    "silence",
}


def _path() -> Path:
    return paths.LOGS_PATH / _FILENAME


def _release_version() -> str:
    return str(RELEASE_VERSION or "dev").strip() or "dev"


def _matches_current_release(row: dict[str, Any], current_version: str | None = None) -> bool:
    del current_version
    return quality_session.matches(row)


from app.runtime import numbers  # noqa: E402

_safe_number = numbers.non_negative


def _append(event: dict[str, Any]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "recorded_at": _dt.datetime.now().isoformat(timespec="seconds"),
        **event,
    }
    with _LOCK:
        existing: list[str] = []
        if path.exists() and path.stat().st_size < 2_000_000:
            existing = path.read_text(encoding="utf-8", errors="replace").splitlines()
        existing.append(json.dumps(row, ensure_ascii=True, separators=(",", ":")))
        path.write_text("\n".join(existing[-_MAX_EVENTS:]) + "\n", encoding="utf-8")


def record_recognition(*, success: bool, timing: dict[str, Any] | None = None,
                       race: dict[str, Any] | None = None, source: str = "",
                       reason: str = "", capture_mode: str = "",
                       device_id: str = "") -> None:
    timing = timing or {}
    queue_s = _safe_number(timing.get("queue_wait_s")) or 0.0
    stt_s = _safe_number(timing.get("stt_elapsed_s")) or 0.0
    metrics: dict[str, float] = {
        "speech_end_to_text_ms": round((queue_s + stt_s) * 1000, 1),
        "stt_total_ms": round(stt_s * 1000, 1),
        "stt_queue_ms": round(queue_s * 1000, 1),
    }
    for source_key, metric_key in (
        ("speech_start_to_partial_s", "speech_start_to_partial_ms"),
        ("speech_end_to_partial_s", "speech_end_to_partial_ms"),
        ("live_stt_s", "live_stt_ms"),
    ):
        value = _safe_number(timing.get(source_key))
        if value is not None:
            metrics[metric_key] = round(value * 1000, 1)
    hedge = _safe_number((race or {}).get("hedge_delay_s"))
    if hedge is not None:
        metrics["stt_hedge_delay_ms"] = round(hedge * 1000, 1)
    # How long before the sentence closed its recognition had already left.
    early = _safe_number((race or {}).get("early_lead_s"))
    if early is not None:
        metrics["stt_early_lead_ms"] = round(early * 1000, 1)
    for result in (race or {}).get("results") or []:
        backend = str(result.get("source") or "").lower()
        latency_s = _safe_number(result.get("latency_s"))
        if latency_s is None or latency_s <= 0:
            continue          # a recogniser that failed outright reports no time: 0 is not one
        # The cloud recogniser reports itself as 「dedicated:…」: under 「cloud」 alone its
        # time was never kept, and the field records could not say how long it takes.
        if backend.startswith(("cloud", "dedicated")):
            metrics["cloud_stt_ms"] = round(latency_s * 1000, 1)
        elif backend.startswith("local"):
            metrics["local_stt_ms"] = round(latency_s * 1000, 1)
    _append({
        "kind": "recognition",
        **quality_session.event_identity(create=True),
        "success": bool(success),
        "source": str(source or "")[:40],
        "reason": str(reason or "")[:80],
        "capture_mode": str(capture_mode or "")[:40],
        "device_id": str(device_id or "")[:32],
        "metrics": metrics,
    })


def record_response(*, text_to_response_ms: float | None = None,
                    response_to_tts_ms: float | None = None,
                    request_to_first_token_ms: float | None = None,
                    request_to_first_sentence_ms: float | None = None,
                    success: bool = True, capture_mode: str = "",
                    reason: str = "", request_id: str = "") -> None:
    metrics = {}
    for key, value in (
        ("text_to_response_ms", text_to_response_ms),
        ("response_to_tts_ms", response_to_tts_ms),
        ("request_to_first_token_ms", request_to_first_token_ms),
        ("request_to_first_sentence_ms", request_to_first_sentence_ms),
    ):
        number = _safe_number(value)
        if number is not None:
            metrics[key] = round(number, 1)
    if metrics or not success:
        _append({
            "kind": "response",
            "request_correlation_id": (
                hashlib.sha256(str(request_id).encode("utf-8")).hexdigest()[:16]
                if request_id else ""
            ),
            "success": bool(success),
            **quality_session.event_identity(create=True),
            "capture_mode": str(capture_mode or "")[:40],
            "reason": str(reason or "")[:80],
            "metrics": metrics,
        })


def _is_ambient_ignore(row: dict[str, Any]) -> bool:
    if row.get("kind") != "recognition":
        return False
    reason = str(row.get("reason") or "").strip().lower()
    if reason in _AMBIENT_IGNORE_REASONS:
        return True
    return (
        row.get("source") == "none"
        and not row.get("success")
        and reason in {"", "unknown"}
    )


_percentile = numbers.percentile


def events(limit: int = _MAX_EVENTS) -> list[dict[str, Any]]:
    path = _path()
    if not path.exists():
        return []
    rows = []
    with _LOCK:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-max(1, limit):]
    for line in lines:
        try:
            item = json.loads(line)
            if isinstance(item, dict):
                rows.append(item)
        except json.JSONDecodeError:
            continue
    return rows


def summary(limit: int = 200) -> dict[str, Any]:
    all_rows = events(limit)
    current_version = _release_version()
    physical_rows = [
        row for row in all_rows
        if row.get("capture_mode") == "physical_mic"
    ]
    active_session = quality_session.current(create=False)
    rows = [row for row in physical_rows if quality_session.matches(row, active_session)]
    legacy_unversioned = sum(
        1 for row in all_rows
        if str(row.get("release_version") or "").strip().lower() in _UNVERSIONED_RELEASE_VALUES
    )
    ambient_ignored = [row for row in rows if _is_ambient_ignore(row)]
    recognition = [
        row for row in rows
        if row.get("kind") == "recognition"
        and not _is_ambient_ignore(row)
    ]
    metrics: dict[str, list[float]] = {}
    for row in rows:
        for key, value in (row.get("metrics") or {}).items():
            number = _safe_number(value)
            if number is not None:
                metrics.setdefault(str(key), []).append(number)
    stats = {
        key: {
            "samples": len(values),
            "p50_ms": _percentile(values, 0.50),
            "p95_ms": _percentile(values, 0.95),
            "max_ms": round(max(values), 1),
        }
        for key, values in sorted(metrics.items())
    }
    failures = sum(1 for row in recognition if not row.get("success"))
    return {
        "event_count": len(rows),
        "recognition_count": len(recognition),
        "ambient_ignored_count": len(ambient_ignored),
        "recognition_failures": failures,
        "recognition_failure_rate": round(failures / len(recognition), 4) if recognition else None,
        "metrics": stats,
        "excluded_non_physical_events": len(all_rows) - len(rows),
        "legacy_unversioned_events": legacy_unversioned,
        "using_legacy_unversioned_fallback": False,
        "release_version": current_version,
        "git_commit": str((active_session or {}).get("git_commit") or ""),
        "quality_session_id": str((active_session or {}).get("quality_session_id") or ""),
        "privacy": "timings_only_no_audio_or_transcripts",
    }


def device_summary(limit: int = 500) -> dict[str, Any]:
    """Aggregate recognition reliability and latency by anonymous device id."""
    active_session = quality_session.current(create=False)
    rows = [
        row for row in events(limit)
        if row.get("kind") == "recognition"
        and row.get("capture_mode") == "physical_mic"
        and str(row.get("device_id") or "")
        and not _is_ambient_ignore(row)
        and quality_session.matches(row, active_session)
    ]
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(str(row["device_id"]), []).append(row)
    devices = []
    for key, items in sorted(grouped.items()):
        latencies = [
            float((item.get("metrics") or {}).get("speech_end_to_text_ms"))
            for item in items
            if _safe_number((item.get("metrics") or {}).get("speech_end_to_text_ms")) is not None
        ]
        failures = sum(1 for item in items if not item.get("success"))
        devices.append({
            "device_id": key,
            "recognitions": len(items),
            "failures": failures,
            "failure_rate": round(failures / len(items), 4) if items else None,
            "speech_end_to_text_p50_ms": _percentile(latencies, 0.50),
            "speech_end_to_text_p95_ms": _percentile(latencies, 0.95),
        })
    return {
        "devices": devices,
        "device_count": len(devices),
        "privacy": "anonymous_device_hash_and_timings_only",
    }


def response_summary(limit: int = 200) -> dict[str, Any]:
    """Summarize recent spoken-response start events for diagnostics.

    This intentionally stores and reports only counts, reason codes, capture
    modes, and latency percentiles. It never includes the spoken text or audio.
    Unlike the formal scorecard, this diagnostic includes typed/orb paths too so
    field testers can see why TTS samples are missing.
    """
    all_rows = [row for row in events(limit) if row.get("kind") == "response"]
    current_version = _release_version()
    active_session = quality_session.current(create=False)
    rows = [row for row in all_rows if quality_session.matches(row, active_session)]
    metrics: dict[str, list[float]] = {}
    reasons: dict[str, int] = {}
    capture_modes: dict[str, int] = {}
    physical_rows = [row for row in rows if row.get("capture_mode") == "physical_mic"]
    physical_tts_start_rows = [
        row for row in physical_rows
        if _safe_number((row.get("metrics") or {}).get("response_to_tts_ms")) is not None
    ]
    physical_missing_tts_start_rows = [
        row for row in physical_rows
        if _safe_number((row.get("metrics") or {}).get("response_to_tts_ms")) is None
    ]
    for row in rows:
        reason = str(row.get("reason") or ("ok" if row.get("success") else "unknown"))[:80]
        reasons[reason] = reasons.get(reason, 0) + 1
        mode = str(row.get("capture_mode") or "unknown")[:40]
        capture_modes[mode] = capture_modes.get(mode, 0) + 1
        for key, value in (row.get("metrics") or {}).items():
            number = _safe_number(value)
            if number is not None:
                metrics.setdefault(str(key), []).append(number)
    stats = {
        key: {
            "samples": len(values),
            "p50_ms": _percentile(values, 0.50),
            "p95_ms": _percentile(values, 0.95),
            "max_ms": round(max(values), 1),
        }
        for key, values in sorted(metrics.items())
    }
    successes = sum(1 for row in rows if row.get("success"))
    return {
        "response_count": len(rows),
        "success_count": successes,
        "failure_count": len(rows) - successes,
        "physical_response_count": len(physical_rows),
        "physical_tts_start_samples": len(physical_tts_start_rows),
        "physical_missing_tts_start_count": len(physical_missing_tts_start_rows),
        "metrics": stats,
        "reasons": [{"reason": key, "count": count}
                    for key, count in sorted(reasons.items(), key=lambda kv: (-kv[1], kv[0]))],
        "capture_modes": [{"capture_mode": key, "count": count}
                          for key, count in sorted(capture_modes.items(), key=lambda kv: (-kv[1], kv[0]))],
        "using_legacy_unversioned_fallback": False,
        "release_version": current_version,
        "git_commit": str((active_session or {}).get("git_commit") or ""),
        "quality_session_id": str((active_session or {}).get("quality_session_id") or ""),
        "privacy": "timings_and_reason_codes_only_no_text_or_audio",
    }
