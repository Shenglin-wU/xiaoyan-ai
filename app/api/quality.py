"""Shared API quality telemetry helpers.

The formal 90-point gate must count real client surfaces consistently.  Chat,
mobile relay, and voice entry points all reach the one agent router, but they
used to record latency/evidence differently.  Keep the recording boundary here
so every terminal API result carries the same source/client-mode metadata.
"""

from __future__ import annotations

import json
import time
from typing import Iterable

from app.logging_setup import get_logger
from app.runtime import quality_metrics

logger = get_logger("app.api.quality")


def ensure_total_elapsed(result: dict, started: float) -> None:
    """Attach end-to-end latency when a fast path did not create loop metrics."""
    if not isinstance(result, dict):
        return
    metrics = result.setdefault("metrics", {})
    if not isinstance(metrics, dict):
        metrics = {}
        result["metrics"] = metrics
    metrics.setdefault("total_elapsed_ms", round(
        max(0.0, (time.perf_counter() - started) * 1000), 3))


def record_result(result: dict, *, source: str = "local", client_mode: str = "",
                  request_id: str = "") -> None:
    """Record exactly one terminal API result; telemetry can never break chat."""
    try:
        intent = ((result.get("meta") or {}).get("quality_intent") or "unknown")
        # A request that does not say where it came from is not a person using the web
        # UI. Defaulting to "web" counted every script and every developer check against
        # the local API as field evidence for the release gate - 19 rows in two days, none
        # of them from a real user. Every real surface names itself (app.js / hud.js
        # "web", the orb "fast" / "voice_direct", the relay "remote_relay").
        mode = (client_mode or ("remote_relay" if source == "remote" else "unlabeled"))
        context = {
            "intent": intent,
            "quality_source": source,
            "quality_client_mode": mode,
        }
        if request_id:
            quality_metrics.record_turn(result, context, request_id=request_id)
        else:
            quality_metrics.record_turn(result, context)
    except Exception as exc:  # noqa: BLE001
        logger.info("quality metrics unavailable: %s", type(exc).__name__)


def stream_with_quality(frames: Iterable[str], *, source: str = "local",
                        client_mode: str = "", request_id: str = ""):
    """Pass SSE through unchanged and record only its final result envelope."""
    recorded = False
    started = time.perf_counter()
    for frame in frames:
        output_frame = frame
        if not recorded and isinstance(frame, str):
            line = next((item for item in frame.splitlines() if item.startswith("data: ")), "")
            if line:
                try:
                    payload = json.loads(line[6:])
                    if payload.get("event") == "result" and isinstance(payload.get("result"), dict):
                        ensure_total_elapsed(payload["result"], started)
                        record_result(
                            payload["result"], source=source,
                            client_mode=client_mode, request_id=request_id,
                        )
                        output_frame = frame.replace(
                            line,
                            "data: " + json.dumps(payload, ensure_ascii=False),
                            1,
                        )
                        recorded = True
                except (TypeError, ValueError):
                    pass
        yield output_frame
