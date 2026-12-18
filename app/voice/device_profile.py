"""Privacy-safe, per-microphone calibration and recognition statistics.

Profiles contain only coarse acoustic levels, counters, and timings. They never
store audio, transcripts, user names, device serial numbers, or account data.
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

from app import paths

_LOCK = threading.RLock()
_FILENAME = "voice_device_profiles.json"
_MAX_DEVICES = 12
_WRITER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="voice-profile")


def _path() -> Path:
    return paths.DATA_ROOT / "voice" / _FILENAME


def device_id(device_name: str) -> str:
    normalized = " ".join(str(device_name or "system default input").casefold().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) and number >= 0 else default


def _read() -> dict[str, Any]:
    path = _path()
    if not path.exists():
        return {"version": 1, "devices": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"version": 1, "devices": {}}
    if not isinstance(payload, dict) or not isinstance(payload.get("devices"), dict):
        return {"version": 1, "devices": {}}
    return payload


def _write(payload: dict[str, Any]) -> None:
    path = _path()
    from app.files import atomic

    atomic.write_text(path, json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True))


def load(device_name: str) -> dict[str, Any]:
    key = device_id(device_name)
    with _LOCK:
        row = dict((_read().get("devices") or {}).get(key) or {})
    return {"device_id": key, **row}


def _ema(previous: float, current: float, weight: float = 0.24) -> float:
    if previous <= 0:
        return current
    if current <= 0:
        return previous
    return previous * (1.0 - weight) + current * weight


def update_calibration(device_name: str, *, noise_floor: float, speech_level: float) -> dict[str, Any]:
    key = device_id(device_name)
    now = int(time.time())
    with _LOCK:
        payload = _read()
        devices = payload.setdefault("devices", {})
        row = dict(devices.get(key) or {})
        noise = _ema(_safe_float(row.get("noise_floor")), _safe_float(noise_floor))
        speech = _ema(_safe_float(row.get("speech_level")), _safe_float(speech_level))
        row.update({
            "noise_floor": round(noise, 6),
            "speech_level": round(speech, 6),
            "calibration_samples": int(row.get("calibration_samples") or 0) + 1,
            "updated_at": now,
        })
        devices[key] = row
        if len(devices) > _MAX_DEVICES:
            oldest = sorted(devices, key=lambda item: int(devices[item].get("updated_at") or 0))
            for stale in oldest[:len(devices) - _MAX_DEVICES]:
                devices.pop(stale, None)
        _write(payload)
    return recommendations(device_name)


def defer_calibration(device_name: str, *, noise_floor: float,
                      speech_level: float) -> Future:
    return _WRITER.submit(
        update_calibration,
        device_name,
        noise_floor=noise_floor,
        speech_level=speech_level,
    )


def record_recognition(device_name: str, *, success: bool, confidence: float = 0.0,
                       latency_ms: float = 0.0, reason: str = "") -> dict[str, Any]:
    key = device_id(device_name)
    with _LOCK:
        payload = _read()
        devices = payload.setdefault("devices", {})
        row = dict(devices.get(key) or {})
        total = int(row.get("recognitions") or 0) + 1
        failures = int(row.get("failures") or 0) + (0 if success else 1)
        avg_conf = _ema(
            _safe_float(row.get("average_confidence")),
            _safe_float(confidence),
            weight=min(0.25, 1.0 / max(1, total)),
        )
        avg_latency = _ema(
            _safe_float(row.get("average_latency_ms")),
            _safe_float(latency_ms),
            weight=min(0.25, 1.0 / max(1, total)),
        )
        row.update({
            "recognitions": total,
            "failures": failures,
            "average_confidence": round(avg_conf, 4),
            "average_latency_ms": round(avg_latency, 1),
            "last_reason": "".join(
                ch for ch in str(reason or "").lower() if ch.isalnum() or ch in "_-:"
            )[:60],
            "updated_at": int(time.time()),
        })
        devices[key] = row
        _write(payload)
    return recommendations(device_name)


def defer_recognition(device_name: str, *, success: bool, confidence: float = 0.0,
                      latency_ms: float = 0.0, reason: str = "") -> Future:
    return _WRITER.submit(
        record_recognition,
        device_name,
        success=success,
        confidence=confidence,
        latency_ms=latency_ms,
        reason=reason,
    )


def record_capture_success(device_name: str, *, sample_rate: float,
                           channels: int) -> dict[str, Any]:
    """Remember the last working native format without storing device names."""
    key = device_id(device_name)
    with _LOCK:
        payload = _read()
        devices = payload.setdefault("devices", {})
        row = dict(devices.get(key) or {})
        row.update({
            "capture_sample_rate": round(_safe_float(sample_rate), 1),
            "capture_channels": max(1, int(channels or 1)),
            "capture_success_at": int(time.time()),
            "updated_at": int(time.time()),
        })
        devices[key] = row
        _write(payload)
    return recommendations(device_name)


def last_successful_device_id() -> str:
    with _LOCK:
        devices = dict(_read().get("devices") or {})
    if not devices:
        return ""
    key, row = max(
        devices.items(), key=lambda item: int((item[1] or {}).get("capture_success_at") or 0)
    )
    return key if int((row or {}).get("capture_success_at") or 0) > 0 else ""


def recommendations(device_name: str) -> dict[str, Any]:
    row = load(device_name)
    noise = _safe_float(row.get("noise_floor"))
    speech = _safe_float(row.get("speech_level"))
    ratio = speech / noise if noise > 0 else (99.0 if speech > 0 else 0.0)
    gain = max(1.0, min(4.0, 0.06 / max(speech, 0.015)))
    target_peak = max(0.055, min(0.08, 0.055 * min(gain, 1.45)))
    return {
        **row,
        "speech_to_noise_ratio": round(ratio, 2),
        "recommended_threshold": round(max(0.005, min(0.12, noise * 3.2)), 6),
        "target_peak": round(target_peak, 5),
        "capture_gain": round(gain, 3),
        "privacy": "acoustic_levels_and_metrics_only_no_audio_no_transcripts",
    }


def summary() -> dict[str, Any]:
    with _LOCK:
        devices = dict(_read().get("devices") or {})
    return {
        "device_count": len(devices),
        "devices": [
            {"device_id": key, **dict(value or {})}
            for key, value in sorted(devices.items())
        ],
        "privacy": "acoustic_levels_and_metrics_only_no_audio_no_transcripts",
    }
