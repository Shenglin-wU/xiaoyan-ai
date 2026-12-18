"""Privacy-safe physical field acceptance runner.

The runner calculates text accuracy in memory but persists only case ids,
scores, coarse reason codes, timings, and an anonymous device profile.  It
never stores audio, transcripts, accounts, URLs, or filesystem paths.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import platform
import re
import sys
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import paths
from app.runtime import quality_session


VOICE_CASES = [
    "wake_dynamic_name", "taiwan_place_yangmei", "taiwan_place_zhongli",
    "open_youtube", "play_music", "open_line", "open_folder", "open_file",
    "weather", "time", "screenshot", "create_pdf", "stop", "cancel", "pause",
    "short_greeting", "long_request", "background_noise", "barge_in",
    "repeat_same_command_1", "repeat_same_command_2",
] + [f"traditional_zh_{index:02d}" for index in range(1, 30)]

TTS_CASES = [f"tts_exactly_once_{index:02d}" for index in range(1, 21)] + [
    f"tts_barge_in_{index:02d}" for index in range(1, 11)
]

TASK_CASES = [
    "open_youtube_play_music", "open_line", "open_folder", "open_file",
    "weather", "time", "screenshot", "create_pdf", "new_task_replaces_old",
    "backend_disconnect_recovery", "restart_preserves_login_and_title",
    "find_desktop_file", "find_download_file", "find_document_file",
    "find_picture_file", "open_settings", "open_browser", "open_calculator",
    "show_downloads", "show_documents",
]

LOCAL_FILE_CASES = {
    "find_desktop_file", "find_download_file", "find_document_file",
    "find_picture_file",
}

WINDOWS_MATRIX = [
    "windows_10_clean", "windows_11_clean", "chinese_or_space_user_path",
    "laptop_builtin_microphone", "desktop_external_microphone", "sleep_resume",
    "slow_or_interrupted_network", "upgrade_from_0_1_14", "uninstall_cleanup",
]


def _path() -> Path:
    return paths.LOGS_PATH / "field_test_session.json"


def _safe_code(value: str, *, limit: int = 60) -> str:
    return "".join(ch for ch in str(value or "").lower()
                   if ch.isalnum() or ch in "_-:")[:limit]


def _device_profile(device_class: str = "unspecified") -> dict[str, str]:
    safe_class = _safe_code(device_class, limit=40) or "unspecified"
    windows = _safe_code(platform.release(), limit=24) or "unknown"
    machine = _safe_code(platform.machine(), limit=24) or "unknown"
    digest = hashlib.sha256(f"{safe_class}|{windows}|{machine}".encode("utf-8")).hexdigest()[:16]
    return {
        "anonymous_profile_id": digest,
        "device_class": safe_class,
        "windows_release": windows,
        "architecture": machine,
    }


def new_session(*, device_class: str = "unspecified") -> dict[str, Any]:
    identity = quality_session.event_identity(create=True)
    return {
        "schema_version": 2,
        "field_session_id": uuid.uuid4().hex,
        **identity,
        "device_profile": _device_profile(device_class),
        "started_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "voice": {},
        "tts": {},
        "tasks": {},
        "windows_matrix": {},
        "privacy": "case_ids_scores_timings_and_anonymous_device_only_no_transcripts_audio_accounts_urls_or_paths",
    }


def save(payload: dict[str, Any]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")


def load() -> dict[str, Any]:
    try:
        payload = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        payload = new_session()
        save(payload)
    for section in ("voice", "tts", "tasks", "windows_matrix"):
        payload.setdefault(section, {})
    payload.setdefault("device_profile", _device_profile())
    return payload


def _distance(left: list[str], right: list[str]) -> int:
    previous = list(range(len(right) + 1))
    for index, left_item in enumerate(left, 1):
        current = [index]
        for right_index, right_item in enumerate(right, 1):
            current.append(min(
                current[-1] + 1,
                previous[right_index] + 1,
                previous[right_index - 1] + (left_item != right_item),
            ))
        previous = current
    return previous[-1]


def text_error_rates(reference: str, hypothesis: str) -> tuple[float, float]:
    """Calculate CER/WER without retaining either text."""
    ref_chars = list("".join(str(reference or "").split()))
    hyp_chars = list("".join(str(hypothesis or "").split()))
    cer = _distance(ref_chars, hyp_chars) / max(1, len(ref_chars))
    token_pattern = re.compile(r"[A-Za-z0-9]+|[\u3400-\u9fff]")
    ref_words = token_pattern.findall(str(reference or "").lower())
    hyp_words = token_pattern.findall(str(hypothesis or "").lower())
    wer = _distance(ref_words, hyp_words) / max(1, len(ref_words))
    return round(cer, 4), round(wer, 4)


def record(section: str, case_id: str, passed: bool, *, latency_ms: float | None,
           reason: str = "", evidence: str = "physical_mic", **metrics: Any) -> dict[str, Any]:
    allowed = {
        "voice": set(VOICE_CASES), "tts": set(TTS_CASES),
        "tasks": set(TASK_CASES), "windows_matrix": set(WINDOWS_MATRIX),
    }
    if case_id not in allowed[section]:
        raise ValueError("unknown_case_id")
    payload = load()
    row: dict[str, Any] = {
        "passed": bool(passed),
        "latency_ms": round(float(latency_ms), 1) if latency_ms is not None else None,
        "reason": _safe_code(reason),
        "evidence": _safe_code(evidence, limit=24) or "unknown",
    }
    numeric_fields = {
        "cer", "wer", "barge_in_ms", "duplicate_count", "web_tool_calls",
        "browser_tool_calls", "request_count", "bubble_count", "task_count",
    }
    boolean_fields = {"intent_correct", "local_file_task", "exactly_once"}
    for key in numeric_fields:
        if metrics.get(key) is not None:
            row[key] = round(float(metrics[key]), 4)
    for key in boolean_fields:
        if metrics.get(key) is not None:
            row[key] = bool(metrics[key])
    if section == "tasks" and case_id in LOCAL_FILE_CASES:
        row["local_file_task"] = True
    payload[section][case_id] = row
    save(payload)
    return payload


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * fraction) - 1))
    return round(ordered[index], 1)


def summary(payload: dict[str, Any]) -> dict[str, Any]:
    voice = [row for row in (payload.get("voice") or {}).values()
             if row.get("evidence", "physical_mic") == "physical_mic"]
    voice_passed = sum(1 for row in voice if row.get("passed"))
    intent_rows = [row for row in voice if row.get("intent_correct") is not None]
    intent_correct = sum(1 for row in intent_rows if row.get("intent_correct"))
    voice_latencies = [float(row["latency_ms"]) for row in voice
                       if row.get("latency_ms") is not None]
    cer_values = [float(row["cer"]) for row in voice if row.get("cer") is not None]
    wer_values = [float(row["wer"]) for row in voice if row.get("wer") is not None]

    tts = [row for row in (payload.get("tts") or {}).values()
           if row.get("evidence", "physical_mic") == "physical_mic"]
    duplicate_count = int(sum(float(row.get("duplicate_count") or 0) for row in tts))
    barge_values = [float(row["barge_in_ms"]) for row in tts
                    if row.get("barge_in_ms") is not None]

    tasks = list((payload.get("tasks") or {}).values())
    task_passed = sum(1 for row in tasks if row.get("passed"))
    task_latencies = [float(row["latency_ms"]) for row in tasks
                      if row.get("latency_ms") is not None]
    local_file_isolated = all(
        float(row.get("web_tool_calls") or 0) == 0
        and float(row.get("browser_tool_calls") or 0) == 0
        for row in tasks if row.get("local_file_task")
    )

    voice_rejection_rate = ((len(voice) - voice_passed) / len(voice)) if voice else None
    intent_accuracy = (intent_correct / len(intent_rows)) if intent_rows else None
    stt_p95 = _percentile(voice_latencies, 0.95)
    task_p95 = _percentile(task_latencies, 0.95)
    barge_p95 = _percentile(barge_values, 0.95)
    gates = {
        "voice_samples_50": len(voice) == 50,
        "intent_accuracy_ge_90pct": intent_accuracy is not None and intent_accuracy >= 0.90,
        "rejection_rate_lt_8pct": voice_rejection_rate is not None and voice_rejection_rate < 0.08,
        "speech_to_text_p95_lt_2500ms": stt_p95 is not None and stt_p95 < 2500,
        "tts_exactly_once_30": len(tts) == 30 and duplicate_count == 0
                              and all(row.get("exactly_once") for row in tts),
        "barge_in_p95_lt_500ms": len(barge_values) >= 10 and barge_p95 is not None and barge_p95 < 500,
        "local_tasks_19_of_20": len(tasks) == 20 and task_passed >= 19,
        "local_task_p95_lt_3000ms": task_p95 is not None and task_p95 < 3000,
        "local_file_route_isolated": local_file_isolated,
    }
    identity = {key: payload.get(key) for key in
                ("release_version", "git_commit", "quality_session_id", "field_session_id")}
    identity_bound = all(identity.values()) and bool(payload.get("device_profile", {}).get("anonymous_profile_id"))
    return {
        "identity_bound": bool(identity_bound),
        "voice_recorded": len(voice),
        "voice_accepted": voice_passed,
        "voice_rejection_rate": round(voice_rejection_rate, 4) if voice_rejection_rate is not None else None,
        "intent_accuracy": round(intent_accuracy, 4) if intent_accuracy is not None else None,
        "cer_mean": round(sum(cer_values) / len(cer_values), 4) if cer_values else None,
        "wer_mean": round(sum(wer_values) / len(wer_values), 4) if wer_values else None,
        "stt_p50_ms": _percentile(voice_latencies, 0.50),
        "stt_p95_ms": stt_p95,
        "tts_recorded": len(tts),
        "tts_duplicate_count": duplicate_count,
        "barge_in_p50_ms": _percentile(barge_values, 0.50),
        "barge_in_p95_ms": barge_p95,
        "task_recorded": len(tasks),
        "task_passed": task_passed,
        "task_p50_ms": _percentile(task_latencies, 0.50),
        "task_p95_ms": task_p95,
        "windows_matrix_recorded": len(payload.get("windows_matrix") or {}),
        "gates": gates,
        "complete": bool(identity_bound) and all(gates.values()),
        # Compatibility field retained for existing release tooling.
        "voice_gate_48_of_50": len(voice) == 50 and voice_passed >= 48,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--init", action="store_true")
    parser.add_argument("--show", action="store_true")
    parser.add_argument("--device-class", default="unspecified")
    parser.add_argument("--section", choices=("voice", "tts", "tasks", "windows_matrix"))
    parser.add_argument("--case")
    parser.add_argument("--pass", dest="passed", action="store_true")
    parser.add_argument("--fail", dest="failed", action="store_true")
    parser.add_argument("--latency-ms", type=float)
    parser.add_argument("--reason", default="")
    parser.add_argument("--evidence", choices=("physical_mic", "prerecorded", "synthetic"),
                        default="physical_mic")
    parser.add_argument("--expected-text")
    parser.add_argument("--recognized-text")
    parser.add_argument("--intent-correct", action="store_true")
    parser.add_argument("--intent-wrong", action="store_true")
    parser.add_argument("--duplicate-count", type=int, default=0)
    parser.add_argument("--barge-in-ms", type=float)
    parser.add_argument("--web-tool-calls", type=int, default=0)
    parser.add_argument("--browser-tool-calls", type=int, default=0)
    args = parser.parse_args()

    if args.init:
        payload = new_session(device_class=args.device_class)
        save(payload)
    elif args.section and args.case and (args.passed or args.failed):
        extra: dict[str, Any] = {
            "duplicate_count": args.duplicate_count,
            "barge_in_ms": args.barge_in_ms,
            "web_tool_calls": args.web_tool_calls,
            "browser_tool_calls": args.browser_tool_calls,
        }
        if args.section == "voice" and args.expected_text is not None \
                and args.recognized_text is not None:
            extra["cer"], extra["wer"] = text_error_rates(
                args.expected_text, args.recognized_text)
        if args.section == "voice" and (args.intent_correct or args.intent_wrong):
            extra["intent_correct"] = bool(args.intent_correct)
        if args.section == "tts":
            extra["exactly_once"] = args.duplicate_count == 0 and bool(args.passed)
        payload = record(
            args.section, args.case, args.passed,
            latency_ms=args.latency_ms, reason=args.reason,
            evidence=args.evidence, **extra,
        )
    else:
        payload = load()

    print(json.dumps({
        "identity": {key: payload.get(key) for key in
                     ("release_version", "git_commit", "quality_session_id", "field_session_id")},
        "device_profile": payload.get("device_profile"),
        "summary": summary(payload),
        "next_cases": {
            "voice": [case for case in VOICE_CASES if case not in payload["voice"]][:5],
            "tts": [case for case in TTS_CASES if case not in payload["tts"]][:5],
            "tasks": [case for case in TASK_CASES if case not in payload["tasks"]][:5],
            "windows_matrix": [case for case in WINDOWS_MATRIX
                               if case not in payload["windows_matrix"]][:5],
        },
        "privacy": payload.get("privacy"),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
