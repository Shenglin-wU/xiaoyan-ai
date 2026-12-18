from __future__ import annotations

import json

from app.voice import device_profile


def test_device_profile_persists_calibration_without_device_name_or_audio(tmp_path, monkeypatch):
    path = tmp_path / "profiles.json"
    monkeypatch.setattr(device_profile, "_path", lambda: path)

    result = device_profile.update_calibration(
        "Internal Microphone Array",
        noise_floor=0.004,
        speech_level=0.05,
    )

    assert result["speech_to_noise_ratio"] == 12.5
    assert result["capture_gain"] >= 1.0
    raw = path.read_text(encoding="utf-8")
    assert "Internal Microphone Array" not in raw
    assert "audio" not in raw.lower()
    assert len(json.loads(raw)["devices"]) == 1


def test_device_profile_tracks_reliability_and_latency(tmp_path, monkeypatch):
    path = tmp_path / "profiles.json"
    monkeypatch.setattr(device_profile, "_path", lambda: path)
    device_profile.record_recognition(
        "Notebook Mic", success=True, confidence=0.82, latency_ms=610, reason="ok"
    )
    result = device_profile.record_recognition(
        "Notebook Mic", success=False, confidence=0.41, latency_ms=1200,
        reason="low_confidence",
    )

    assert result["recognitions"] == 2
    assert result["failures"] == 1
    assert result["last_reason"] == "low_confidence"


def test_device_id_is_stable_and_anonymous():
    first = device_profile.device_id("Microphone Array")
    second = device_profile.device_id(" microphone   array ")
    assert first == second
    assert "microphone" not in first
    assert len(first) == 16
