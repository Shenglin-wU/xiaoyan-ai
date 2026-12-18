"""Promote a completed live standby soak report into formal release evidence."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
MIN_DURATION_S = 8 * 3600
MIN_SAMPLE_COUNT = 20
RESOURCE_FAILURE_PREFIX = "process_"


def _read(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _parse_time(value: object) -> dt.datetime | None:
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed


def _sample_span_s(samples: list[Any]) -> float | None:
    stamped = [
        _parse_time(sample.get("at"))
        for sample in samples
        if isinstance(sample, dict) and sample.get("at")
    ]
    stamped = [value for value in stamped if value is not None]
    if len(stamped) < 2:
        return None
    return (stamped[-1] - stamped[0]).total_seconds()


def _validate(report: dict[str, Any]) -> tuple[bool, str]:
    if not report:
        return False, "report_missing_or_invalid"
    if report.get("running") is not False:
        return False, "still_running"
    if report.get("ok") is not True:
        return False, "not_ok"
    try:
        duration_s = float(report.get("duration_s") or 0)
    except (TypeError, ValueError):
        duration_s = 0.0
    if duration_s < MIN_DURATION_S:
        return False, "duration_too_short"
    failures = report.get("failures")
    if not isinstance(failures, list):
        return False, "failures_missing"
    resource_failures = [
        str(item.get("reason") or "")
        for item in failures
        if isinstance(item, dict)
        and str(item.get("reason") or "").startswith(RESOURCE_FAILURE_PREFIX)
    ]
    if resource_failures:
        return False, "resource_failures_present"
    try:
        failure_count = int(report.get("failure_count") or len(failures))
    except (TypeError, ValueError):
        failure_count = -1
    if failure_count != 0 or failures:
        return False, "failures_present"
    samples = report.get("samples")
    if not isinstance(samples, list) or not samples:
        return False, "samples_missing"
    if len(samples) < MIN_SAMPLE_COUNT:
        return False, "sample_count_too_low"
    span_s = _sample_span_s(samples)
    if span_s is None:
        return False, "sample_timestamps_missing"
    if span_s < MIN_DURATION_S - 120:
        return False, "sample_span_too_short"
    resume_events = report.get("resume_events")
    if isinstance(resume_events, list):
        for event in resume_events:
            if isinstance(event, dict) and event.get("recovered") is False:
                return False, "resume_not_recovered"
    resource_summary = report.get("resource_summary")
    if not isinstance(resource_summary, dict) or not resource_summary.get("sample_count"):
        return False, "resource_summary_missing"
    last = samples[-1] if isinstance(samples[-1], dict) else {}
    if last.get("service_state") != "ready":
        return False, "last_state_not_ready"
    if last.get("keepalive_running") is not True:
        return False, "keepalive_not_running"
    if last.get("tts_available") is not True:
        return False, "tts_unavailable"
    try:
        restarts = int(last.get("supervisor_restart_count") or 0)
    except (TypeError, ValueError):
        restarts = 0
    if restarts != 0:
        return False, "supervisor_restarted"
    return True, "verified"


def promote(*, source: Path, destination: Path) -> dict[str, Any]:
    report = _read(source)
    ok, validation = _validate(report)
    same_path = False
    try:
        same_path = source.resolve() == destination.resolve()
    except OSError:
        same_path = str(source) == str(destination)
    result = {
        "ok": ok,
        "validation": validation,
        "source": str(source),
        "destination": str(destination),
        "same_path": same_path,
        "duration_s": report.get("duration_s"),
        "sample_count": report.get("sample_count", len(report.get("samples") or [])),
        "failure_count": report.get("failure_count", len(report.get("failures") or [])),
        "promoted_at": None,
    }
    if not ok:
        return result
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not same_path:
        shutil.copy2(source, destination)
    result["promoted_at"] = dt.datetime.now().isoformat(timespec="seconds")
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default="reports/standby-soak-live-current.json")
    parser.add_argument("--destination", default="reports/standby-soak-8h.json")
    args = parser.parse_args()
    source = Path(args.source)
    destination = Path(args.destination)
    if not source.is_absolute():
        source = ROOT / source
    if not destination.is_absolute():
        destination = ROOT / destination
    result = promote(source=source, destination=destination)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
