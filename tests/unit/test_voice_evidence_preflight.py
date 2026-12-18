from __future__ import annotations

import importlib.util
import json
from pathlib import Path


_PATH = Path(__file__).resolve().parents[2] / "scripts" / "voice_evidence_preflight.py"
_SPEC = importlib.util.spec_from_file_location("voice_evidence_preflight", _PATH)
preflight = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(preflight)


MOJIBAKE_MARKERS = ("\ufffd", "嚙", "銝", "隤", "獢", "蝑", "暻", "撖阡")


def _contains_mojibake(text: str) -> bool:
    return any(marker in text for marker in MOJIBAKE_MARKERS)


def _voice_summary(*, recognitions=0, tts_samples=0, failure_rate=0.0,
                   speech_p95=1000, tts_p95=300):
    metrics = {
        "speech_end_to_text_ms": {"samples": recognitions, "p95_ms": speech_p95},
    }
    if tts_samples:
        metrics["response_to_tts_ms"] = {"samples": tts_samples, "p95_ms": tts_p95}
    return {
        "recognition_count": recognitions,
        "recognition_failure_rate": failure_rate,
        "metrics": metrics,
    }


def _response_summary(*, count=0, modes=None, physical_count=0,
                      physical_missing_tts_start=0):
    return {
        "response_count": count,
        "physical_response_count": physical_count,
        "physical_missing_tts_start_count": physical_missing_tts_start,
        "capture_modes": [
            {"capture_mode": mode, "count": 1} for mode in (modes or [])
        ],
        "reasons": [{"reason": "ok", "count": count}] if count else [],
    }


def _native_status(*, available=True, alive=True, microphone_open=True, overall="good"):
    return {
        "source": "desktop_orb_native_voice",
        "available": available,
        "alive": alive,
        "stale": False,
        "microphone_open": microphone_open,
        "last_submit_age_s": 3.0,
        "last_stt_source": "cloud",
        "last_cloud_reason": "ok",
        "summary": {"overall": overall, "issues": [], "advice": []},
    }


def test_voice_evidence_preflight_source_is_readable():
    text = _PATH.read_text(encoding="utf-8")
    assert "請用桌面對話球的實體麥克風" in text
    assert "請以桌面球實際授權狀態" in text
    assert not _contains_mojibake(text)


def test_voice_evidence_preflight_reports_missing_physical_samples():
    report = preflight.build_report(
        voice_summary=_voice_summary(recognitions=2, tts_samples=0, failure_rate=0.5),
        response_summary=_response_summary(),
        runtime_status={"settings": {"voice_reply": True}},
        native_status=_native_status(),
    )

    assert report["passed"] is False
    assert "physical_mic_recognition_samples_missing" in report["blockers"]
    assert "physical_mic_tts_start_samples_missing" in report["blockers"]
    assert "recognition_failure_rate_high" in report["warnings"]
    assert any("實體麥克風" in item for item in report["next_actions"])
    assert report["privacy"].startswith("counts_timings")
    assert not _contains_mojibake(json.dumps(report, ensure_ascii=False))


def test_voice_evidence_preflight_flags_voice_reply_disabled():
    report = preflight.build_report(
        voice_summary=_voice_summary(recognitions=20, tts_samples=0),
        response_summary=_response_summary(),
        runtime_status={"settings": {"voice_reply": False}},
        native_status=_native_status(),
    )

    assert "voice_reply_disabled" in report["blockers"]
    assert any("語音回覆" in item for item in report["next_actions"])


def test_voice_evidence_preflight_reports_runtime_voice_state():
    report = preflight.build_report(
        voice_summary=_voice_summary(recognitions=2, tts_samples=0),
        response_summary=_response_summary(),
        runtime_status={
            "mic_authorized": False,
            "standby_enabled": False,
            "continuous_enabled": False,
            "label": "語音未授權",
            "settings": {"voice_reply": True},
        },
        native_status=_native_status(available=False, alive=False, microphone_open=False,
                                     overall="unknown"),
    )

    assert report["runtime"] == {
        "source": "server_voice_runtime_settings",
        "mic_authorized": False,
        "standby_enabled": False,
        "continuous_enabled": False,
        "label": "語音未授權",
    }
    assert report["native_voice"]["available"] is False
    assert "voice_runtime_mic_not_authorized_or_closed" not in report["warnings"]
    assert "voice_runtime_standby_disabled" not in report["warnings"]
    assert "voice_runtime_continuous_disabled" not in report["warnings"]
    assert "native_voice_health_unavailable_from_this_process" in report["warnings"]
    assert "server_voice_runtime_state_not_authoritative_for_native_orb" in report["warnings"]
    assert any("桌面球實際授權狀態" in item for item in report["next_actions"])


def test_voice_evidence_preflight_does_not_misread_server_runtime_when_native_orb_is_ready():
    report = preflight.build_report(
        voice_summary=_voice_summary(recognitions=20, tts_samples=10),
        response_summary=_response_summary(count=10, modes=["physical_mic"]),
        runtime_status={
            "mic_authorized": False,
            "standby_enabled": False,
            "continuous_enabled": False,
            "label": "語音未授權",
            "settings": {"voice_reply": True},
        },
        native_status=_native_status(),
    )

    assert "voice_runtime_mic_not_authorized_or_closed" not in report["warnings"]
    assert "voice_runtime_standby_disabled" not in report["warnings"]
    assert "voice_runtime_continuous_disabled" not in report["warnings"]
    assert report["native_voice"]["available"] is True
    assert report["native_voice"]["microphone_open"] is True


def test_voice_evidence_preflight_flags_non_physical_tts_modes():
    report = preflight.build_report(
        voice_summary=_voice_summary(recognitions=20, tts_samples=0),
        response_summary=_response_summary(count=5, modes=["web_tts", "api_speak"]),
        runtime_status={"settings": {"voice_reply": True}},
        native_status=_native_status(),
    )

    assert "tts_samples_exist_but_not_from_physical_mic" in report["warnings"]
    assert "web_tts" in report["tts"]["diagnostic_capture_modes"]
    assert any("不要只用文字或 API 測試" in item for item in report["next_actions"])


def test_voice_evidence_preflight_distinguishes_no_physical_reply_rows():
    report = preflight.build_report(
        voice_summary=_voice_summary(recognitions=20, tts_samples=0),
        response_summary=_response_summary(count=3, modes=["typed"], physical_count=0),
        runtime_status={"settings": {"voice_reply": True}},
        native_status=_native_status(),
    )

    assert "no_physical_mic_reply_rows" in report["warnings"]
    assert report["tts"]["physical_response_count"] == 0
    assert report["tts"]["physical_missing_tts_start_count"] == 0


def test_voice_evidence_preflight_flags_physical_reply_without_tts_start():
    report = preflight.build_report(
        voice_summary=_voice_summary(recognitions=20, tts_samples=0),
        response_summary=_response_summary(
            count=2,
            modes=["physical_mic"],
            physical_count=2,
            physical_missing_tts_start=2,
        ),
        runtime_status={"settings": {"voice_reply": True}},
        native_status=_native_status(),
    )

    assert "physical_mic_reply_rows_missing_tts_start" in report["warnings"]
    assert report["tts"]["physical_response_count"] == 2
    assert report["tts"]["physical_missing_tts_start_count"] == 2


def test_voice_evidence_preflight_passes_with_enough_fast_physical_samples():
    report = preflight.build_report(
        voice_summary=_voice_summary(recognitions=22, tts_samples=11, failure_rate=0.0,
                                     speech_p95=1300, tts_p95=450),
        response_summary=_response_summary(count=11, modes=["physical_mic"]),
        runtime_status={"settings": {"voice_reply": True}},
        native_status=_native_status(),
    )

    assert report["passed"] is True
    assert report["blockers"] == []
    assert report["warnings"] == []


def test_voice_evidence_preflight_main_writes_json(monkeypatch, tmp_path):
    monkeypatch.setattr(
        preflight.latency_metrics,
        "summary",
        lambda: _voice_summary(recognitions=22, tts_samples=11),
    )
    monkeypatch.setattr(
        preflight.latency_metrics,
        "response_summary",
        lambda: _response_summary(count=11, modes=["physical_mic"]),
    )
    monkeypatch.setattr(preflight.voice_runtime, "status",
                        lambda: {"settings": {"voice_reply": True}})
    monkeypatch.setattr(preflight, "_native_voice_status", lambda: _native_status())

    output = tmp_path / "voice.json"

    assert preflight.main(["--output", str(output)]) == 0
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["passed"] is True
    assert not _contains_mojibake(json.dumps(payload, ensure_ascii=False))
