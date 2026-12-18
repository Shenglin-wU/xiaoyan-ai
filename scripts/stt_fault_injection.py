"""Offline Azure STT fault classification/circuit-breaker latency evidence.

This injects transport outcomes without using a real key, endpoint, transcript,
or microphone. It is code-path evidence only, never physical-microphone proof.
"""

from __future__ import annotations

import json
import statistics
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.voice.stt import azure_provider


class _Response:
    def __init__(self, status_code: int):
        self.status_code = status_code

    def json(self):
        return {}


class _Client:
    def __init__(self, *, status: int = 500, error: Exception | None = None):
        self.status = status
        self.error = error

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def post(self, *_args, **_kwargs):
        if self.error is not None:
            raise self.error
        return _Response(self.status)


def _percentile(samples: list[float], percentile: float) -> float:
    ordered = sorted(samples)
    index = min(len(ordered) - 1, max(0, int((len(ordered) - 1) * percentile)))
    return round(ordered[index], 3)


def run(*, samples: int = 30) -> dict:
    original = {
        "factory": azure_provider.http_client_factory.make_httpx_client,
        "enabled": azure_provider.internal_byok_enabled,
        "key": azure_provider.get_key,
        "region": azure_provider.get_region,
    }
    azure_provider.internal_byok_enabled = lambda: True
    azure_provider.get_key = lambda: "injected-non-secret"
    azure_provider.get_region = lambda: "eastasia"
    audio = np.zeros(1600, dtype=np.float32)
    report = {"evidence_type": "offline_transport_fault_injection", "samples": samples,
              "scenarios": {}}
    try:
        scenarios = {
            "401": lambda: _Client(status=401),
            "429": lambda: _Client(status=429),
            "timeout_exception": lambda: _Client(error=TimeoutError("injected")),
            "500": lambda: _Client(status=500),
        }
        for name, make_client in scenarios.items():
            elapsed = []
            reasons = []
            for _ in range(max(1, int(samples))):
                azure_provider._breaker.reset()
                azure_provider.http_client_factory.make_httpx_client = (
                    lambda **_kwargs: make_client())
                started = time.perf_counter()
                result = azure_provider.AzureSpeechSTT().transcribe(audio)
                elapsed.append((time.perf_counter() - started) * 1000.0)
                reasons.append(result.get("reason"))
            report["scenarios"][name] = {
                "p50_ms": round(statistics.median(elapsed), 3),
                "p95_ms": _percentile(elapsed, 0.95),
                "max_ms": round(max(elapsed), 3),
                "reason": reasons[-1],
            }

        azure_provider._breaker.reset()
        azure_provider.http_client_factory.make_httpx_client = (
            lambda **_kwargs: _Client(error=TimeoutError("injected")))
        provider = azure_provider.AzureSpeechSTT()
        provider.transcribe(audio)
        provider.transcribe(audio)
        elapsed = []
        reasons = []
        for _ in range(max(1, int(samples))):
            started = time.perf_counter()
            result = provider.transcribe(audio)
            elapsed.append((time.perf_counter() - started) * 1000.0)
            reasons.append(result.get("reason"))
        report["scenarios"]["open_circuit"] = {
            "p50_ms": round(statistics.median(elapsed), 3),
            "p95_ms": _percentile(elapsed, 0.95),
            "max_ms": round(max(elapsed), 3),
            "reason": reasons[-1],
        }
        return report
    finally:
        azure_provider.http_client_factory.make_httpx_client = original["factory"]
        azure_provider.internal_byok_enabled = original["enabled"]
        azure_provider.get_key = original["key"]
        azure_provider.get_region = original["region"]
        azure_provider._breaker.reset()


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
