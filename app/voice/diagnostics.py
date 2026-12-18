"""Voice diagnostics for field testing.

This module turns low-level native-voice health into stable, user-readable
signals. It does not control the recognizer; it only explains why speech may be
slow or inaccurate.
"""

from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path
from typing import Any


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:  # noqa: BLE001
        return default


def summarize_native_health(health: dict[str, Any] | None) -> dict[str, Any]:
    h = health or {}
    try:
        from app.voice.stt import registry as stt_registry

        provider_status = stt_registry.status()
    except Exception:  # noqa: BLE001
        provider_status = {"providers": [], "runtime": {}, "local_model": {}}
    issues: list[str] = []
    advice: list[str] = []

    if not h.get("alive"):
        issues.append("voice_thread_not_running")
        advice.append("語音收聽執行緒沒有運作，請重啟語音常駐或重開小言。")
    if h.get("stale"):
        issues.append("voice_thread_stale")
        advice.append("語音收聽看起來卡住，建議自動重啟語音收聽。")

    cal = h.get("calibration") or {}
    status = cal.get("status")
    if status == "mic_too_quiet":
        issues.append("mic_too_quiet")
        advice.append("麥克風音量偏低，請調高 Windows 輸入音量或靠近麥克風。")
    elif status == "noisy_environment":
        issues.append("noisy_environment")
        advice.append("背景音偏高，請降低喇叭音量、環境聲或改用較近的麥克風。")
    elif status == "needs_samples":
        issues.append("insufficient_calibration_samples")

    confidence = h.get("last_confidence")
    if confidence is not None and _num(confidence) < 0.62:
        issues.append("last_low_confidence")
        advice.append("上次語音辨識信心偏低，建議小言先詢問確認，不要直接執行。")

    timing = h.get("last_voice_timing") or {}
    if _num(timing.get("queue_wait_s")) >= 1.0:
        issues.append("stt_queue_delay")
        advice.append("語音排隊等待偏久，可能是上一段辨識尚未完成或電腦負載偏高。")
    if _num(timing.get("stt_elapsed_s")) >= 2.0:
        issues.append("stt_elapsed_slow")
        advice.append("語音轉文字耗時偏長，請優先檢查雲端 STT 連線與本機 CPU。")
    if _num(timing.get("audio_duration_s")) >= 6.5:
        issues.append("vad_long_capture")
        advice.append("小言收音段偏長，可能是筆電底噪或回音讓系統較晚判定你已講完。")
    if _num(timing.get("dispatch_elapsed_s")) >= 1.2:
        issues.append("voice_dispatch_delay")
        advice.append("文字送出前等待偏久，可能是 VAD 合併等待或前一段語音尚未處理完。")

    cloud_reason = str(h.get("last_cloud_reason") or "")
    race = h.get("last_stt_race") or {}
    results = race.get("results") or []
    local_only = race.get("mode") == "local_only" or cloud_reason == "cloud_stt_unavailable"
    if local_only and (_num(timing.get("stt_elapsed_s")) >= 1.0 or _num(timing.get("audio_duration_s")) >= 4.0):
        issues.append("cloud_stt_not_available")
        advice.append("目前像是只用本機語音辨識；弱筆電會較慢，建議確認雲端 STT 金鑰與網路連線。")
    if results:
        slow = [r for r in results if _num(r.get("latency_s")) >= 2.2]
        failed = [r for r in results if not r.get("ok")]
        if slow:
            issues.append("slow_stt_backend")
            advice.append("有語音辨識後端耗時偏長，建議優先看雲端連線或本機 CPU 負載。")
        if failed and len(failed) == len(results):
            issues.append("all_stt_backends_failed")
            advice.append("雲端與本機辨識都失敗，請檢查金鑰、網路與本機語音套件。")
    if cloud_reason and cloud_reason not in {"ok", "cloud_stt_unavailable"}:
        issues.append("cloud_stt_issue")
        advice.append(f"雲端 STT 回報：{cloud_reason}。")

    if not issues:
        overall = "good"
    elif any(i in issues for i in ("voice_thread_not_running", "voice_thread_stale", "all_stt_backends_failed")):
        overall = "broken"
    elif any(i in issues for i in ("mic_too_quiet", "noisy_environment", "slow_stt_backend")):
        overall = "needs_attention"
    else:
        overall = "watch"

    return {
        "overall": overall,
        "issues": issues,
        "advice": advice,
        "signals": {
            "last_confidence": confidence,
            "last_stt_source": h.get("last_stt_source") or "",
            "last_cloud_reason": cloud_reason,
            "last_stt_race": race,
            "last_voice_timing": timing,
            "calibration": cal,
            "last_rms": h.get("last_rms"),
            "threshold": h.get("threshold"),
            "speech_end_ratio": h.get("speech_end_ratio"),
            "max_utter_s": h.get("max_utter_s"),
            "queue_size": h.get("queue_size"),
            "microphone": h.get("microphone") or {},
            "stt_provider": provider_status.get("runtime") or {},
            "stt_providers": provider_status.get("providers") or [],
            "local_stt_model": provider_status.get("local_model") or {},
        },
    }


def one_line(summary: dict[str, Any]) -> str:
    overall = (summary or {}).get("overall")
    advice = (summary or {}).get("advice") or []
    if overall == "good":
        return "語音診斷正常：麥克風、辨識與信心目前沒有明顯異常。"
    if advice:
        return "語音診斷：" + " ".join(str(x) for x in advice[:2])
    return "語音診斷：目前資料不足，請先講一句測試語音後再查看。"


def write_report(health: dict[str, Any] | None, *, log_path: str = "",
                 output_dir: str | Path | None = None) -> dict[str, Any]:
    """Write a compact diagnostics JSON file for real-machine testing."""
    if output_dir is None:
        from app import paths

        output_dir = paths.LOGS_PATH
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = summarize_native_health(health)
    log_tail = ""
    if log_path:
        try:
            data = Path(log_path).read_text(encoding="utf-8", errors="replace")
            log_tail = "\n".join(data.splitlines()[-160:])
        except Exception as exc:  # noqa: BLE001
            log_tail = f"log_unreadable: {type(exc).__name__}"
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = out_dir / f"voice_diagnostics_{stamp}.json"
    try:
        from app.voice import device_profile, latency_metrics

        device_profiles = device_profile.summary()
        per_device_latency = latency_metrics.device_summary()
    except Exception as exc:  # noqa: BLE001
        device_profiles = {"error": type(exc).__name__}
        per_device_latency = {"error": type(exc).__name__}
    payload = {
        "created_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "summary": summary,
        "health": health or {},
        "device_profiles": device_profiles,
        "per_device_latency": per_device_latency,
        "orb_voice_log_tail": log_tail,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "path": str(path), "summary": summary}
