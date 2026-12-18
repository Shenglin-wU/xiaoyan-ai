"""Repeatable pre-release acceptance coordinator.

This automates source/package checks and optionally probes an installed runtime.
It explicitly leaves physical microphone, Windows sleep, and signed-in web tool
checks as manual evidence instead of claiming they passed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.runtime.release_requirements import (  # noqa: E402
    FIELD_LABELS,
    FIELD_LABELS_ZH,
    FIELD_REQUIREMENTS,
)


def _clean_output(value: str, limit: int) -> str:
    """Keep reports portable across Windows JSON readers and terminals."""
    cleaned = "".join(char for char in value if char in "\n\r\t" or ord(char) >= 32)
    return cleaned[-limit:]


def _run(name: str, args: list[str], timeout: int = 600) -> dict:
    try:
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        completed = subprocess.run(
            args,
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=timeout,
        )
        return {
            "name": name,
            "ok": completed.returncode == 0,
            "returncode": completed.returncode,
            "stdout_tail": _clean_output(completed.stdout, 6000),
            "stderr_tail": _clean_output(completed.stderr, 3000),
        }
    except Exception as exc:  # noqa: BLE001
        return {"name": name, "ok": False, "reason": f"{type(exc).__name__}: {exc}"}


def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _manual_required(root: Path = ROOT) -> list[dict]:
    """Return only physical/manual checks that are still missing.

    Source and package automation cannot prove these checks. When a current
    field-acceptance status report exists, use its missing list so already
    verified items, such as the skill marketplace cross-user check, do not keep
    showing as pending work.
    """
    status = _read_json(root / "reports" / "field-acceptance-status.json")
    missing = status.get("missing_checks") if isinstance(status.get("missing_checks"), list) else None
    if missing is None:
        missing = [{"check_id": check_id} for check_id, _label in FIELD_REQUIREMENTS]

    items: list[dict] = []
    for row in missing:
        if not isinstance(row, dict):
            continue
        check_id = str(row.get("check_id") or row.get("name") or "").strip()
        if not check_id:
            continue
        items.append({
            "check_id": check_id,
            "label": str(row.get("label") or FIELD_LABELS.get(check_id, check_id)),
            "label_zh": str(row.get("label_zh") or FIELD_LABELS_ZH.get(check_id, check_id)),
            "validation": str(row.get("validation") or "record_missing"),
            "record_command": row.get("record_command"),
        })
    return items


def run(*, installed: bool, zip_path: str = "", output_path: str = "") -> dict:
    python = sys.executable
    checks = [
        _run("architecture", [python, "scripts/architecture_health_check.py"]),
        _run("bootstrap_files", [python, "scripts/check_bootstrap_files.py"]),
        _run("release_readiness", [python, "scripts/release_readiness.py"] +
             (["--zip", zip_path] if zip_path else [])),
    ]
    skipped = []
    if (ROOT / "tests" / "unit").is_dir():
        checks.append(_run("acceptance_unit_tests", [
            python, "-m", "pytest", "-q",
            "tests/unit/test_voice_latency_metrics.py",
            "tests/unit/test_voice_fault_recovery.py",
            "tests/unit/test_upgrade_guard.py",
            "tests/unit/test_runtime_diagnostic_bundle.py",
            "tests/unit/test_orb_updater.py",
            "tests/unit/test_release_readiness.py",
        ]))
    else:
        skipped.append({
            "name": "acceptance_unit_tests",
            "reason": "not_applicable_in_clean_installed_package",
            "honesty": "source tests must pass before packaging and are intentionally not shipped",
        })
    if zip_path:
        checks.append(_run("package_coldstart", [
            python, "scripts/package_coldstart_smoke.py", "--zip", zip_path,
            "--output", "reports/package-coldstart-report.json",
        ], 120))
        checks.append(_run("package_update_state_continuity", [
            python, "scripts/package_update_smoke.py", "--zip", zip_path,
            "--output", "reports/package-update-report.json",
        ], 180))
    if installed:
        checks.append(_run("installed_runtime_smoke", [python, "scripts/production_smoke_check.py"], 60))
    manual_required = _manual_required(ROOT)
    passed = sum(1 for check in checks if check.get("ok"))
    automated_ok = all(check.get("ok") for check in checks)
    field_ready = not manual_required
    report = {
        "created_at": dt.datetime.now().isoformat(timespec="seconds"),
        "ok": automated_ok,
        "automated_ok": automated_ok,
        "field_ready": field_ready,
        "release_ready": automated_ok and field_ready,
        "automated_checks": checks,
        "summary": {
            "automated_passed": passed,
            "automated_total": len(checks),
            "not_applicable": len(skipped),
            "manual_required": len(manual_required),
            "field_ready": field_ready,
        },
        "not_applicable": skipped,
        "manual_required": manual_required,
        "honesty": (
            "ok/automated_ok only means automated package checks passed; "
            "release_ready requires manual_required to be empty"
        ),
    }
    if output_path:
        output = Path(output_path)
        if not output.is_absolute():
            output = ROOT / output
    else:
        mode = "installed" if installed else ("package" if zip_path else "source")
        output = ROOT / "reports" / f"production-acceptance-{mode}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report["report_path"] = str(output)
    return report


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    parser = argparse.ArgumentParser()
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--zip", default="")
    parser.add_argument("--output", default="")
    args = parser.parse_args()
    report = run(installed=args.installed, zip_path=args.zip, output_path=args.output)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
