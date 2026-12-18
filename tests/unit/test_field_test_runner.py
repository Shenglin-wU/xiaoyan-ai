from __future__ import annotations

import importlib.util
from pathlib import Path


PATH = Path(__file__).resolve().parents[2] / "scripts" / "field_test_runner.py"
SPEC = importlib.util.spec_from_file_location("field_test_runner", PATH)
runner = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(runner)


def test_runner_has_exactly_50_voice_cases_and_no_private_payload():
    assert len(runner.VOICE_CASES) == 50
    assert len(runner.TTS_CASES) == 30
    assert len(runner.TASK_CASES) == 20
    payload = runner.new_session()
    assert "transcript" not in payload
    assert "audio" not in payload
    assert "email" not in payload


def test_summary_requires_real_sample_counts():
    payload = runner.new_session()
    for case in runner.VOICE_CASES[:48]:
        payload["voice"][case] = {"passed": True, "latency_ms": 500, "reason": "ok"}
    report = runner.summary(payload)
    assert report["voice_gate_48_of_50"] is False
    assert report["complete"] is False


def test_error_rates_are_calculated_without_persisting_text():
    cer, wer = runner.text_error_rates("幫我打開 YouTube", "幫我打開 YouTub")
    assert 0 < cer < 0.2
    assert 0 < wer <= 0.2
    payload = runner.new_session(device_class="laptop_builtin_mic")
    assert all("transcript" not in row for row in payload["voice"].values())
    assert payload["device_profile"]["device_class"] == "laptop_builtin_mic"


def test_prerecorded_voice_does_not_count_as_physical_evidence():
    payload = runner.new_session()
    payload["voice"][runner.VOICE_CASES[0]] = {
        "passed": True, "latency_ms": 300, "evidence": "prerecorded",
        "intent_correct": True, "cer": 0.0, "wer": 0.0,
    }
    report = runner.summary(payload)
    assert report["voice_recorded"] == 0
    assert report["intent_accuracy"] is None


def test_full_threshold_summary_and_local_file_route_isolation():
    payload = runner.new_session()
    for case in runner.VOICE_CASES:
        payload["voice"][case] = {
            "passed": True, "latency_ms": 1200, "reason": "ok",
            "evidence": "physical_mic", "intent_correct": True,
            "cer": 0.0, "wer": 0.0,
        }
    for case in runner.TTS_CASES:
        payload["tts"][case] = {
            "passed": True, "latency_ms": 300, "reason": "ok",
            "evidence": "physical_mic", "exactly_once": True,
            "duplicate_count": 0,
            "barge_in_ms": 250 if case.startswith("tts_barge_in") else None,
        }
    for case in runner.TASK_CASES:
        payload["tasks"][case] = {
            "passed": True, "latency_ms": 1500, "reason": "ok",
            "evidence": "physical_mic",
            "local_file_task": case in runner.LOCAL_FILE_CASES,
            "web_tool_calls": 0, "browser_tool_calls": 0,
        }
    report = runner.summary(payload)
    assert report["intent_accuracy"] == 1.0
    assert report["tts_duplicate_count"] == 0
    assert report["gates"]["local_file_route_isolated"] is True
    assert report["complete"] is True

    payload["tasks"]["find_desktop_file"]["web_tool_calls"] = 1
    assert runner.summary(payload)["gates"]["local_file_route_isolated"] is False
