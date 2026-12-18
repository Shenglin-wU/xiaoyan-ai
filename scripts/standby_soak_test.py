"""Monitor an installed Xiaoyan runtime through a long standby period.

The monitor is suspend-aware: a large sampling gap is recorded as a probable
sleep/resume event, then the next health result proves whether Xiaoyan recovered.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.request
from pathlib import Path


BASE = "http://127.0.0.1:8800"
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOCK = ROOT / "runtime" / "locks" / "standby_soak_test.lock"
_MIN_RESOURCE_SAMPLES = 20
_MEMORY_GROWTH_MB = 256.0
_MEMORY_GROWTH_FACTOR = 2.5
_HANDLE_GROWTH = 1000
_HANDLE_GROWTH_FACTOR = 3.0
_THREAD_GROWTH = 100
_THREAD_GROWTH_FACTOR = 3.0
_SUSTAINED_RESOURCE_SAMPLES = 3


def _get(path: str, timeout: float = 4.0) -> tuple[bool, dict | str, float]:
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(BASE + path, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
        return True, json.loads(raw), round((time.perf_counter() - started) * 1000, 1)
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}", round((time.perf_counter() - started) * 1000, 1)


def _failure_reasons(*, health_ok: bool, status_ok: bool, voice_ok: bool,
                     status: dict | str, voice: dict | str,
                     latency_ok: bool = True, quality_ok: bool = True,
                     initial_restart_count: int | None = None) -> list[str]:
    reasons = []
    if not health_ok or not status_ok:
        reasons.append("runtime_unreachable")
    if not voice_ok:
        reasons.append("voice_diagnostics_unreachable")
    if not latency_ok:
        reasons.append("voice_latency_unreachable")
    if not quality_ok:
        reasons.append("quality_scorecard_unreachable")
    keepalive = status.get("keepalive") or {} if isinstance(status, dict) else {}
    supervisor = status.get("supervisor") or {} if isinstance(status, dict) else {}
    if status_ok and keepalive.get("running") is False:
        reasons.append("keepalive_not_running")
    if status_ok and status.get("supervised") is True and supervisor.get("state") == "error":
        reasons.append("supervisor_error")
    restart_count = supervisor.get("restart_count")
    if (initial_restart_count is not None and isinstance(restart_count, int)
            and restart_count > initial_restart_count):
        reasons.append("supervisor_unexpected_restart")
    subsystems = _subsystem_map(status.get("subsystems")) if isinstance(status, dict) else {}
    for name in ("api", "agent_loop", "voice"):
        state = str((subsystems.get(name) or {}).get("state") or "")
        if state in {"stale", "error"}:
            reasons.append(f"subsystem_{name}_{state}")
    if isinstance(voice, dict):
        voice_keepalive = voice.get("keepalive") or {}
        if voice_keepalive.get("running") is False:
            reasons.append("voice_keepalive_not_running")
        checks = voice.get("checks") or {}
        tts = voice.get("tts") or {}
        if checks.get("voice_reply_enabled") is True and tts.get("available") is not True:
            reasons.append("tts_unavailable_while_voice_reply_enabled")
    return list(dict.fromkeys(reasons))


def _subsystem_map(raw) -> dict[str, dict]:
    if isinstance(raw, dict):
        return {str(name): value for name, value in raw.items() if isinstance(value, dict)}
    if isinstance(raw, list):
        return {
            str(item.get("name") or ""): item
            for item in raw
            if isinstance(item, dict) and item.get("name")
        }
    return {}


def _resource_threshold_reasons(*, baseline: dict, current: dict) -> list[str]:
    reasons = []
    base_mem = float(baseline.get("private_mb") or baseline.get("working_set_mb") or 0)
    now_mem = float(current.get("private_mb") or current.get("working_set_mb") or 0)
    if (base_mem > 0 and now_mem - base_mem >= _MEMORY_GROWTH_MB
            and now_mem >= base_mem * _MEMORY_GROWTH_FACTOR):
        reasons.append("process_memory_growth")
    base_handles = int(baseline.get("handle_count") or 0)
    now_handles = int(current.get("handle_count") or 0)
    if (base_handles > 0 and now_handles - base_handles >= _HANDLE_GROWTH
            and now_handles >= base_handles * _HANDLE_GROWTH_FACTOR):
        reasons.append("process_handle_growth")
    base_threads = int(baseline.get("python_thread_count") or 0)
    now_threads = int(current.get("python_thread_count") or 0)
    if (base_threads > 0 and now_threads - base_threads >= _THREAD_GROWTH
            and now_threads >= base_threads * _THREAD_GROWTH_FACTOR):
        reasons.append("process_thread_growth")
    return reasons


def _resource_failure_reasons(*, baseline: dict, current: dict,
                              recent_samples: list[dict] | None = None,
                              sample_count: int) -> list[str]:
    if sample_count < _MIN_RESOURCE_SAMPLES or not baseline or not current:
        return []
    current_reasons = _resource_threshold_reasons(baseline=baseline, current=current)
    if not current_reasons:
        return []
    if recent_samples is None:
        return current_reasons
    window = recent_samples[-_SUSTAINED_RESOURCE_SAMPLES:]
    if len(window) < _SUSTAINED_RESOURCE_SAMPLES:
        return []
    sustained = []
    for reason in current_reasons:
        if all(reason in _resource_threshold_reasons(
                baseline=baseline,
                current={
                    "private_mb": s.get("process_private_mb"),
                    "working_set_mb": s.get("process_working_set_mb"),
                    "handle_count": s.get("process_handle_count"),
                    "python_thread_count": s.get("process_thread_count"),
                }) for s in window):
            sustained.append(reason)
    return sustained


def _resource_summary(samples: list[dict], baseline: dict) -> dict:
    def values(key: str) -> list[float]:
        return [float(s[key]) for s in samples if isinstance(s.get(key), (int, float))]

    result = {"baseline": baseline or {}, "sample_count": len(samples)}
    for key in ("process_working_set_mb", "process_private_mb",
                "process_handle_count", "process_thread_count"):
        vals = values(key)
        if vals:
            result[key] = {
                "first": vals[0],
                "last": vals[-1],
                "peak": max(vals),
                "growth": round(vals[-1] - vals[0], 1),
            }
    return result


def _write_soak_report(output: Path, payload: dict) -> None:
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    last_error: OSError | None = None
    for attempt in range(4):
        tmp = output.with_name(f".{output.name}.{os.getpid()}.{attempt}.tmp")
        try:
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(output)
            return
        except OSError as exc:
            last_error = exc
            try:
                tmp.unlink()
            except OSError:
                pass
            time.sleep(0.1 * (attempt + 1))
    if last_error:
        raise last_error


def _last_sample_at(samples: list[dict]) -> str | None:
    if not samples:
        return None
    last = samples[-1] if isinstance(samples[-1], dict) else {}
    raw = last.get("at") if isinstance(last, dict) else None
    return str(raw) if raw else None


def _live_report_payload(*, started_wall: float, target_duration_s: float, samples: list[dict],
                         failures: list[dict], resume_events: list[dict],
                         resource_baseline: dict) -> dict:
    """Build the in-progress report with the same top-level counters as final.

    Operators and dashboard scripts should not need to inspect the full samples
    array just to know whether the monitor is alive and how much evidence exists.
    """
    return {
        "running": True,
        "monitor_pid": os.getpid(),
        "started_at": dt.datetime.fromtimestamp(started_wall).isoformat(timespec="seconds"),
        "target_duration_s": round(float(target_duration_s), 1),
        "duration_s": round(time.time() - started_wall, 1),
        "sample_count": len(samples),
        "failure_count": len(failures),
        "resume_event_count": len(resume_events),
        "last_sample_at": _last_sample_at(samples),
        "samples": samples,
        "failures": failures,
        "resume_events": resume_events,
        "resource_summary": _resource_summary(samples, resource_baseline),
    }


def run(*, duration_s: float, interval_s: float, output: Path) -> dict:
    if not output.is_absolute():
        output = ROOT / output
    started_wall = time.time()
    deadline = time.monotonic() + max(1.0, duration_s)
    previous_wall = started_wall
    samples = []
    failures = []
    resume_events = []
    initial_restart_count = None
    resource_baseline = {}
    resource_failures_seen: set[str] = set()
    interrupted = False
    interrupt_reason = ""
    try:
        while time.monotonic() < deadline:
            now_wall = time.time()
            gap = now_wall - previous_wall
            if len(samples) > 0 and gap > max(interval_s * 2.5, interval_s + 15):
                resume_events.append({"detected_at": now_wall, "sampling_gap_s": round(gap, 1)})
            previous_wall = now_wall
            health_ok, health, health_ms = _get("/healthz", timeout=3.0)
            status_ok, status, status_ms = _get("/api/runtime/status", timeout=4.0)
            voice_ok, voice, voice_ms = _get("/api/voice/diagnostics", timeout=5.0)
            latency_ok, latency, latency_ms = _get("/api/runtime/voice-latency", timeout=4.0)
            quality_ok, quality, quality_ms = _get("/api/runtime/quality-scorecard", timeout=4.0)

            keepalive = status.get("keepalive") or {} if isinstance(status, dict) else {}
            voice_latency = latency.get("voice_latency") or {} if isinstance(latency, dict) else {}
            scorecard = quality.get("quality_scorecard") or {} if isinstance(quality, dict) else {}
            tts = voice.get("tts") or {} if isinstance(voice, dict) else {}
            supervisor = status.get("supervisor") or {} if isinstance(status, dict) else {}
            resources = status.get("process_resources") or {} if isinstance(status, dict) else {}
            if not resource_baseline and resources.get("available") is True:
                resource_baseline = {
                    key: resources.get(key)
                    for key in ("working_set_mb", "private_mb", "handle_count", "python_thread_count")
                }
            if initial_restart_count is None and isinstance(supervisor.get("restart_count"), int):
                initial_restart_count = supervisor["restart_count"]
            subsystems = _subsystem_map(status.get("subsystems")) if isinstance(status, dict) else {}
            sample = {
                "at": dt.datetime.now().isoformat(timespec="seconds"),
                "health_ok": health_ok,
                "health_latency_ms": health_ms,
                "status_ok": status_ok,
                "status_latency_ms": status_ms,
                "voice_diagnostics_ok": voice_ok,
                "voice_diagnostics_latency_ms": voice_ms,
                "voice_latency_ok": latency_ok,
                "voice_latency_endpoint_ms": latency_ms,
                "quality_scorecard_ok": quality_ok,
                "quality_scorecard_endpoint_ms": quality_ms,
                "service_state": status.get("service_state") if isinstance(status, dict) else "",
                "keepalive_running": keepalive.get("running"),
                "keepalive_last_success_age_s": keepalive.get("last_success_age_s"),
                "desktop_available": status.get("desktop_available") if isinstance(status, dict) else None,
                "voice_subsystem_state": (subsystems.get("voice") or {}).get("state"),
                "tts_available": tts.get("available"),
                "tts_selected": tts.get("selected"),
                "supervisor_state": supervisor.get("state"),
                "supervisor_restart_count": supervisor.get("restart_count"),
                "recognition_count": voice_latency.get("recognition_count"),
                "recognition_failure_rate": voice_latency.get("recognition_failure_rate"),
                "measured_quality_score": scorecard.get("measured_score"),
                "process_working_set_mb": resources.get("working_set_mb"),
                "process_private_mb": resources.get("private_mb"),
                "process_handle_count": resources.get("handle_count"),
                "process_thread_count": resources.get("python_thread_count"),
                "process_cpu_time_s": resources.get("process_cpu_time_s"),
            }
            samples.append(sample)
            reasons = _failure_reasons(
                health_ok=health_ok, status_ok=status_ok, voice_ok=voice_ok,
                status=status, voice=voice, latency_ok=latency_ok, quality_ok=quality_ok,
                initial_restart_count=initial_restart_count)
            for reason in reasons:
                failures.append({"at": sample["at"], "reason": reason})
            resource_reasons = _resource_failure_reasons(
                baseline=resource_baseline,
                current=resources,
                recent_samples=samples,
                sample_count=len(samples),
            )
            for reason in resource_reasons:
                if reason not in resource_failures_seen:
                    resource_failures_seen.add(reason)
                    failures.append({"at": sample["at"], "reason": reason})
            if resume_events and "recovered" not in resume_events[-1]:
                recovered = not reasons and sample["service_state"] == "ready"
                resume_events[-1]["recovered"] = recovered
                resume_events[-1]["recovery_sample_at"] = sample["at"]
                if not recovered:
                    failures.append({"at": sample["at"], "reason": "resume_recovery_failed"})
            _write_soak_report(output, _live_report_payload(
                started_wall=started_wall,
                target_duration_s=duration_s,
                samples=samples,
                failures=failures,
                resume_events=resume_events,
                resource_baseline=resource_baseline,
            ))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(interval_s, remaining))
    except KeyboardInterrupt:
        interrupted = True
        interrupt_reason = "keyboard_interrupt"
        failures.append({"at": dt.datetime.now().isoformat(timespec="seconds"), "reason": interrupt_reason})
    except Exception as exc:  # noqa: BLE001
        interrupted = True
        interrupt_reason = f"{type(exc).__name__}: {exc}"
        failures.append({"at": dt.datetime.now().isoformat(timespec="seconds"),
                         "reason": "monitor_exception",
                         "detail": interrupt_reason[:240]})
    report = {
        "ok": not failures,
        "running": False,
        "monitor_pid": os.getpid(),
        "interrupted": interrupted,
        "interrupt_reason": interrupt_reason,
        "target_duration_s": round(float(duration_s), 1),
        "duration_s": round(time.time() - started_wall, 1),
        "sample_count": len(samples),
        "failure_count": len(failures),
        "resume_event_count": len(resume_events),
        "samples": samples,
        "failures": failures,
        "resume_events": resume_events,
        "resource_summary": _resource_summary(samples, resource_baseline),
    }
    _write_soak_report(output, report)
    return report


def _acquire_instance_lock(path: Path) -> int | None:
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    try:
        fd = os.open(str(path), flags)
    except FileExistsError:
        return None
    os.write(fd, str(os.getpid()).encode("ascii", errors="ignore"))
    return fd


def _release_instance_lock(path: Path, fd: int) -> None:
    try:
        os.close(fd)
    finally:
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    parser = argparse.ArgumentParser()
    parser.add_argument("--hours", type=float, default=8.0)
    parser.add_argument("--seconds", type=float, default=0.0)
    parser.add_argument("--interval", type=float, default=30.0)
    parser.add_argument("--output", default="standby-soak-report.json")
    parser.add_argument("--lock", default=str(DEFAULT_LOCK.relative_to(ROOT)))
    args = parser.parse_args()
    lock = Path(args.lock)
    if not lock.is_absolute():
        lock = ROOT / lock
    lock_fd = _acquire_instance_lock(lock)
    if lock_fd is None:
        print(json.dumps({
            "ok": False,
            "already_running": True,
            "lock": str(lock),
            "message": "standby soak monitor is already running",
        }, ensure_ascii=False, indent=2))
        return 2
    duration = args.seconds if args.seconds > 0 else args.hours * 3600
    try:
        report = run(duration_s=duration, interval_s=max(1.0, args.interval), output=Path(args.output))
        print(json.dumps({key: value for key, value in report.items() if key != "samples"},
                         ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1
    finally:
        _release_instance_lock(lock, lock_fd)


if __name__ == "__main__":
    raise SystemExit(main())
