"""Wait for a live standby soak to finish, then promote and refresh reports.

This script does not weaken the formal 8h gate. It delegates validation to
promote_standby_soak.py and only automates the operator steps after a completed
soak is already verifiable.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
DEFAULT_TARGET_DURATION_S = 8 * 3600
DEFAULT_SOURCE = ROOT / "reports" / "standby-soak-live-current.json"
DEFAULT_DESTINATION = ROOT / "reports" / "standby-soak-8h.json"
DEFAULT_STATUS = ROOT / "reports" / "standby-soak-auto-promote.json"
DEFAULT_LOCK = ROOT / "runtime" / "locks" / "auto_promote_standby_soak.lock"
REFRESH_COMMANDS = [
    ["scripts/field_acceptance_packet.py"],
    ["scripts/formal_release_gate.py"],
    ["scripts/release_gap_summary.py"],
    [
        "scripts/production_acceptance.py",
        "--zip",
        "dist/newxiaoyan-clean.zip",
        "--output",
        "reports/production-acceptance-package.json",
    ],
    ["scripts/release_dashboard.py"],
]


def _load_promoter():
    path = SCRIPTS / "promote_standby_soak.py"
    spec = importlib.util.spec_from_file_location("promote_standby_soak", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot_load_promote_standby_soak")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _last_sample_at(report: dict[str, Any]) -> str | None:
    samples = report.get("samples")
    if not isinstance(samples, list) or not samples:
        return None
    last = samples[-1]
    return str(last.get("at")) if isinstance(last, dict) and last.get("at") else None


def _parse_time(value: object) -> dt.datetime | None:
    if value is None:
        return None
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(dt.timezone.utc).replace(tzinfo=None)
    return parsed


def _select_effective_source(source: Path, destination: Path) -> tuple[Path, dict[str, Any], str]:
    candidates: list[tuple[Path, dict[str, Any], dt.datetime | None]] = []
    for path in (source, destination):
        report = _read_json(path)
        if report:
            candidates.append((path, report, _parse_time(_last_sample_at(report))))
    if not candidates:
        return source, {}, "source_missing"
    with_times = [item for item in candidates if item[2] is not None]
    if not with_times:
        first = candidates[0]
        return first[0], first[1], "first_valid_report"
    selected = max(with_times, key=lambda item: item[2] or dt.datetime.min)
    return selected[0], selected[1], "latest_sample_at"


def _live_status(report: dict[str, Any]) -> dict[str, Any]:
    samples = report.get("samples") if isinstance(report.get("samples"), list) else []
    failures = report.get("failures") if isinstance(report.get("failures"), list) else []
    target_duration = report.get("target_duration_s") or DEFAULT_TARGET_DURATION_S
    return {
        "running": report.get("running"),
        "ok": report.get("ok"),
        "target_duration_s": target_duration,
        "duration_s": report.get("duration_s"),
        "sample_count": report.get("sample_count", len(samples)),
        "failure_count": report.get("failure_count", len(failures)),
        "last_sample_at": _last_sample_at(report),
    }


def _run_refresh_commands(*, python_exe: str, commands: list[list[str]]) -> list[dict[str, Any]]:
    results = []
    for command in commands:
        full = [python_exe, *command]
        completed = subprocess.run(
            full,
            cwd=ROOT,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=120,
        )
        results.append({
            "command": full,
            "returncode": completed.returncode,
            "stdout_tail": completed.stdout[-1200:],
            "stderr_tail": completed.stderr[-1200:],
        })
        if completed.returncode != 0:
            break
    return results


def check_once(*, source: Path = DEFAULT_SOURCE,
               destination: Path = DEFAULT_DESTINATION,
               refresh: bool = True,
               python_exe: str = sys.executable) -> dict[str, Any]:
    promoter = _load_promoter()
    effective_source, report, source_selection = _select_effective_source(source, destination)
    promoted = promoter.promote(source=effective_source, destination=destination)
    refresh_results: list[dict[str, Any]] = []
    refresh_ok = None
    if promoted.get("ok") is True and refresh:
        refresh_results = _run_refresh_commands(
            python_exe=python_exe,
            commands=REFRESH_COMMANDS,
        )
        refresh_ok = all(row.get("returncode") == 0 for row in refresh_results)
    return {
        "schema_version": 1,
        "checked_at": dt.datetime.now().isoformat(timespec="seconds"),
        "source": str(source),
        "effective_source": str(effective_source),
        "source_selection": source_selection,
        "destination": str(destination),
        "live_status": _live_status(report),
        "promotion": promoted,
        "refresh_requested": refresh,
        "refresh_ok": refresh_ok,
        "refresh_results": refresh_results,
    }


def wait_and_promote(*, source: Path, destination: Path, status_path: Path,
                     poll_s: float, timeout_s: float, refresh: bool,
                     python_exe: str = sys.executable) -> dict[str, Any]:
    deadline = time.monotonic() + max(0.0, timeout_s)
    last: dict[str, Any] = {}
    while True:
        last = check_once(
            source=source,
            destination=destination,
            refresh=refresh,
            python_exe=python_exe,
        )
        last["waiting"] = last["promotion"].get("ok") is not True
        status_path.parent.mkdir(parents=True, exist_ok=True)
        status_path.write_text(json.dumps(last, ensure_ascii=False, indent=2), encoding="utf-8")
        if last["promotion"].get("ok") is True:
            return last
        if time.monotonic() >= deadline:
            last["timed_out"] = True
            status_path.write_text(json.dumps(last, ensure_ascii=False, indent=2), encoding="utf-8")
            return last
        time.sleep(max(1.0, poll_s))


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


def _resolve(path: str) -> Path:
    value = Path(path)
    return value if value.is_absolute() else ROOT / value


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default=str(DEFAULT_SOURCE.relative_to(ROOT)))
    parser.add_argument("--destination", default=str(DEFAULT_DESTINATION.relative_to(ROOT)))
    parser.add_argument("--status", default=str(DEFAULT_STATUS.relative_to(ROOT)))
    parser.add_argument("--poll", type=float, default=60.0)
    parser.add_argument("--timeout", type=float, default=8 * 3600)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--no-refresh", action="store_true")
    parser.add_argument("--lock", default=str(DEFAULT_LOCK.relative_to(ROOT)))
    args = parser.parse_args()

    source = _resolve(args.source)
    destination = _resolve(args.destination)
    status_path = _resolve(args.status)
    lock = _resolve(args.lock)
    lock_fd = _acquire_instance_lock(lock)
    if lock_fd is None:
        previous = _read_json(status_path)
        result = dict(previous) if previous else {}
        result.update({
            "schema_version": 1,
            "checked_at": dt.datetime.now().isoformat(timespec="seconds"),
            "already_running": True,
            "lock": str(lock),
            "operator_status": "watcher_already_running",
        })
        result.setdefault("promotion", {"ok": False, "validation": "already_running"})
        if isinstance(result.get("promotion"), dict):
            result["promotion"].setdefault("ok", False)
            result["promotion"].setdefault("validation", "already_running")
        status_path.parent.mkdir(parents=True, exist_ok=True)
        status_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    try:
        if args.once:
            result = check_once(
                source=source,
                destination=destination,
                refresh=not args.no_refresh,
                python_exe=sys.executable,
            )
            status_path.parent.mkdir(parents=True, exist_ok=True)
            status_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            result = wait_and_promote(
                source=source,
                destination=destination,
                status_path=status_path,
                poll_s=args.poll,
                timeout_s=args.timeout,
                refresh=not args.no_refresh,
                python_exe=sys.executable,
            )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["promotion"].get("ok") is True else 1
    finally:
        _release_instance_lock(lock, lock_fd)


if __name__ == "__main__":
    raise SystemExit(main())
