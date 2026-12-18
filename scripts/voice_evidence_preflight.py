"""Preflight formal voice evidence without creating fake samples.

This script is for field-test operators. It explains why the formal release
gate still lacks physical voice evidence. It only reads privacy-safe latency
metrics and runtime settings; it never records audio, transcripts, accounts, or
paths, and it never fabricates ``physical_mic`` samples.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("XIAOYAN_JSON_STDOUT", "1")
sys.path.insert(0, str(ROOT))

from app.voice import latency_metrics, runtime as voice_runtime  # noqa: E402


MIN_RECOGNITIONS = 20
MIN_TTS_STARTS = 10
MAX_RECOGNITION_FAILURE_RATE = 0.05
MAX_SPEECH_TO_TEXT_P95_MS = 2500
MAX_RESPONSE_TO_TTS_P95_MS = 700


def _metric(summary: dict[str, Any], name: str) -> dict[str, Any]:
    return (summary.get("metrics") or {}).get(name) or {}


def _num(value: Any, default: float | None = None) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _capture_modes(response_summary: dict[str, Any]) -> set[str]:
    return {
        str(item.get("capture_mode") or "")
        for item in (response_summary.get("capture_modes") or [])
        if item.get("capture_mode")
    }


def _native_voice_status() -> dict[str, Any]:
    """Best-effort desktop orb native microphone health.

    This only works in the process that owns the desktop orb. When this script is
    run as a separate CLI, the native instance is usually unavailable; that is a
    diagnostic limitation, not proof that the user's microphone is broken.
    """
    try:
        from app.orb import voice_native
        from app.voice import diagnostics as voice_diagnostics

        inst = getattr(voice_native.NativeVoice, "_instance", None)
        if not inst or not hasattr(inst, "health"):
            return {
                "source": "desktop_orb_native_voice",
                "available": False,
                "reason": "native_voice_instance_not_in_this_process",
                "summary": {"overall": "unknown", "issues": [], "advice": []},
            }
        health = inst.health()
        summary = voice_diagnostics.summarize_native_health(health)
        mic = health.get("microphone") or {}
        return {
            "source": "desktop_orb_native_voice",
            "available": True,
            "alive": bool(health.get("alive")),
            "stale": bool(health.get("stale")),
            "microphone_open": bool(mic.get("open")),
            "last_submit_age_s": health.get("last_submit_age_s"),
            "last_stt_source": health.get("last_stt_source") or "",
            "last_cloud_reason": health.get("last_cloud_reason") or "",
            "summary": summary,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "source": "desktop_orb_native_voice",
            "available": False,
            "reason": f"{type(exc).__name__}",
            "summary": {"overall": "unknown", "issues": [], "advice": []},
        }


def _append_runtime_actions(
    *,
    next_actions: list[str],
    warnings: list[str],
    mic_authorized: bool | None,
    standby_enabled: bool | None,
    continuous_enabled: bool | None,
    native_available: bool,
    native_voice_ready: bool,
) -> None:
    if not native_available:
        warnings.append("native_voice_health_unavailable_from_this_process")
        next_actions.append(
            "這個 CLI preflight 不能直接讀到桌面球內的 native voice 實例；"
            "請在實體桌面球中測試語音，並用診斷包確認麥克風狀態。"
        )
        if mic_authorized is False or standby_enabled is False or continuous_enabled is False:
            warnings.append("server_voice_runtime_state_not_authoritative_for_native_orb")
            next_actions.append(
                "CLI 只能看到 server voice runtime 設定；"
                "請以桌面球實際授權狀態與診斷包為準。"
            )
        return

    if mic_authorized is False and not native_voice_ready:
        warnings.append("voice_runtime_mic_not_authorized_or_closed")
        next_actions.append(
            "語音 runtime 顯示麥克風未授權或未開啟；"
            "請檢查 Windows 麥克風權限與桌面球語音設定。"
        )
    if standby_enabled is False and not native_voice_ready:
        warnings.append("voice_runtime_standby_disabled")
        next_actions.append("語音待機目前未啟用；若要測試叫醒與連續對話，請先開啟語音待機。")
    if continuous_enabled is False and not native_voice_ready:
        warnings.append("voice_runtime_continuous_disabled")
        next_actions.append("連續語音目前未啟用；請開啟後再收集短句與連續指令樣本。")


def build_report(
    *,
    voice_summary: dict[str, Any] | None = None,
    response_summary: dict[str, Any] | None = None,
    runtime_status: dict[str, Any] | None = None,
    native_status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    voice_summary = voice_summary if isinstance(voice_summary, dict) else latency_metrics.summary()
    response_summary = (
        response_summary if isinstance(response_summary, dict)
        else latency_metrics.response_summary()
    )
    runtime_status = runtime_status if isinstance(runtime_status, dict) else voice_runtime.status()
    native_status = native_status if isinstance(native_status, dict) else _native_voice_status()

    recognition_count = int(voice_summary.get("recognition_count") or 0)
    failure_rate = _num(voice_summary.get("recognition_failure_rate"))
    speech_p95 = _num(_metric(voice_summary, "speech_end_to_text_ms").get("p95_ms"))
    tts_metric = _metric(voice_summary, "response_to_tts_ms")
    tts_samples = int(tts_metric.get("samples") or 0)
    tts_p95 = _num(tts_metric.get("p95_ms"))
    settings = runtime_status.get("settings") or {}
    voice_reply_enabled = bool(settings.get("voice_reply", True))
    mic_authorized_raw = runtime_status.get("mic_authorized")
    standby_enabled_raw = runtime_status.get("standby_enabled")
    continuous_enabled_raw = runtime_status.get("continuous_enabled")
    mic_authorized = None if mic_authorized_raw is None else bool(mic_authorized_raw)
    standby_enabled = None if standby_enabled_raw is None else bool(standby_enabled_raw)
    continuous_enabled = None if continuous_enabled_raw is None else bool(continuous_enabled_raw)
    modes = _capture_modes(response_summary)
    response_count = int(response_summary.get("response_count") or 0)
    physical_response_count = int(response_summary.get("physical_response_count") or 0)
    physical_missing_tts_start_count = int(
        response_summary.get("physical_missing_tts_start_count") or 0
    )
    native_available = bool(native_status.get("available"))
    native_alive = bool(native_status.get("alive"))
    native_mic_open = bool(native_status.get("microphone_open"))
    native_overall = str((native_status.get("summary") or {}).get("overall") or "unknown")
    native_voice_ready = native_available and native_alive and native_mic_open and native_overall not in {
        "broken",
        "needs_attention",
    }

    blockers: list[str] = []
    warnings: list[str] = []
    next_actions: list[str] = []

    if recognition_count < MIN_RECOGNITIONS:
        blockers.append("physical_mic_recognition_samples_missing")
        next_actions.append(
            f"請用桌面對話球的實體麥克風再收集 {MIN_RECOGNITIONS - recognition_count} 筆語音辨識樣本。"
        )
    if tts_samples < MIN_TTS_STARTS:
        blockers.append("physical_mic_tts_start_samples_missing")
        next_actions.append(
            f"請透過實體麥克風觸發小言回覆，再收集 {MIN_TTS_STARTS - tts_samples} 筆回覆開始朗讀延遲樣本。"
        )
        if physical_response_count <= 0:
            warnings.append("no_physical_mic_reply_rows")
            next_actions.append(
                "目前沒有任何 physical_mic 回覆列；請用桌面球麥克風講一句會讓小言回覆的指令，等文字回覆出現並開始朗讀。"
            )
        elif physical_missing_tts_start_count:
            warnings.append("physical_mic_reply_rows_missing_tts_start")
            next_actions.append(
                f"已有 {physical_response_count} 筆 physical_mic 回覆列，"
                f"但其中 {physical_missing_tts_start_count} 筆沒有開始朗讀時間；"
                "請檢查語音回覆開關、輸出裝置與 TTS provider。"
            )
    if not voice_reply_enabled:
        blockers.append("voice_reply_disabled")
        next_actions.append("請開啟小言語音回覆，否則無法收集 response_to_tts_ms 朗讀延遲樣本。")

    _append_runtime_actions(
        next_actions=next_actions,
        warnings=warnings,
        mic_authorized=mic_authorized,
        standby_enabled=standby_enabled,
        continuous_enabled=continuous_enabled,
        native_available=native_available,
        native_voice_ready=native_voice_ready,
    )

    if native_available and native_overall in {"broken", "needs_attention"}:
        warnings.append("native_voice_needs_attention")
        for item in list((native_status.get("summary") or {}).get("advice") or [])[:2]:
            next_actions.append(str(item))
    if response_count and "physical_mic" not in modes:
        warnings.append("tts_samples_exist_but_not_from_physical_mic")
        next_actions.append(
            "目前 TTS 樣本不是由 physical_mic 觸發；請用桌面球麥克風實測，不要只用文字或 API 測試。"
        )
    if failure_rate is not None and failure_rate > MAX_RECOGNITION_FAILURE_RATE:
        warnings.append("recognition_failure_rate_high")
        next_actions.append("語音辨識失敗率偏高；請檢查麥克風、背景噪音、雲端 STT 與本機 STT fallback。")
    if speech_p95 is not None and speech_p95 > MAX_SPEECH_TO_TEXT_P95_MS:
        warnings.append("speech_end_to_text_p95_slow")
        next_actions.append("STT 延遲偏高；請檢查雲端 STT latency、CPU 負載與 VAD 結束等待時間。")
    if tts_p95 is not None and tts_p95 > MAX_RESPONSE_TO_TTS_P95_MS:
        warnings.append("response_to_tts_p95_slow")
        next_actions.append("TTS 開始朗讀延遲偏高；請檢查語音引擎預熱、音檔快取與 provider fallback。")
    if not next_actions:
        next_actions.append("語音樣本與延遲已達標；請重新執行 formal_release_gate.py。")

    passed = (
        not blockers
        and recognition_count >= MIN_RECOGNITIONS
        and tts_samples >= MIN_TTS_STARTS
        and (failure_rate is None or failure_rate <= MAX_RECOGNITION_FAILURE_RATE)
        and (speech_p95 is None or speech_p95 <= MAX_SPEECH_TO_TEXT_P95_MS)
        and (tts_p95 is None or tts_p95 <= MAX_RESPONSE_TO_TTS_P95_MS)
    )
    return {
        "schema_version": 1,
        "passed": passed,
        "blockers": blockers,
        "warnings": warnings,
        "voice_reply_enabled": voice_reply_enabled,
        "runtime": {
            "source": "server_voice_runtime_settings",
            "mic_authorized": mic_authorized,
            "standby_enabled": standby_enabled,
            "continuous_enabled": continuous_enabled,
            "label": str(runtime_status.get("label") or "")[:40],
        },
        "native_voice": {
            "source": native_status.get("source") or "desktop_orb_native_voice",
            "available": native_available,
            "alive": native_status.get("alive"),
            "stale": native_status.get("stale"),
            "microphone_open": native_status.get("microphone_open"),
            "last_submit_age_s": native_status.get("last_submit_age_s"),
            "last_stt_source": native_status.get("last_stt_source") or "",
            "last_cloud_reason": native_status.get("last_cloud_reason") or "",
            "summary": native_status.get("summary") or {},
            "reason": native_status.get("reason") or "",
        },
        "recognition": {
            "count": recognition_count,
            "required": MIN_RECOGNITIONS,
            "failure_rate": failure_rate,
            "target_failure_rate": MAX_RECOGNITION_FAILURE_RATE,
            "speech_end_to_text_p95_ms": speech_p95,
            "target_speech_end_to_text_p95_ms": MAX_SPEECH_TO_TEXT_P95_MS,
        },
        "tts": {
            "physical_start_samples": tts_samples,
            "required": MIN_TTS_STARTS,
            "response_to_tts_p95_ms": tts_p95,
            "target_response_to_tts_p95_ms": MAX_RESPONSE_TO_TTS_P95_MS,
            "diagnostic_response_count_all_modes": response_count,
            "physical_response_count": physical_response_count,
            "physical_missing_tts_start_count": physical_missing_tts_start_count,
            "diagnostic_capture_modes": sorted(modes),
            "diagnostic_reasons": response_summary.get("reasons") or [],
        },
        "next_actions": next_actions,
        "privacy": "counts_timings_modes_and_reason_codes_only_no_audio_no_transcripts_no_accounts_no_paths",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="reports/voice-evidence-preflight.json")
    parser.add_argument("--enforce", action="store_true")
    args = parser.parse_args(argv)
    report = build_report()
    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if args.enforce and report.get("passed") is not True else 0


if __name__ == "__main__":
    raise SystemExit(main())
