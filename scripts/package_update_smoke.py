"""Verify durable state while replacing the whole packaged application tree.

Only the application directory is replaced; XIAOYAN_DATA_ROOT remains durable,
matching the installer's intended update boundary. This is not a substitute for
a physical Windows Installer upgrade test.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from package_coldstart_smoke import DEFAULT_ZIP, _free_port, _json_get, _stop, _wait_ready


def _environment(app_dir: Path, data_root: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.update({
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": str(app_dir),
        "XIAOYAN_DATA_ROOT": str(data_root),
        "XIAOYAN_BROWSER_RUNTIME": "auto",
        "XIAOYAN_STANDBY_VOICE": "0",
    })
    return env


def _start(app_dir: Path, data_root: Path, log_path: Path, timeout: float):
    port = _free_port()
    stream = log_path.open("w", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=app_dir, env=_environment(app_dir, data_root), stdout=stream,
        stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        _wait_ready(port, process, timeout)
    except Exception:
        _stop(process)
        stream.close()
        raise
    return process, stream, port


def _post(port: int, path: str, payload: dict) -> dict:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310 - localhost
        return json.loads(response.read().decode("utf-8"))


def _extract(zip_path: Path, target: Path) -> Path:
    with zipfile.ZipFile(zip_path) as archive:
        archive.extractall(target)
    app_dir = target / "newxiaoyan"
    if not (app_dir / "app" / "main.py").is_file():
        raise RuntimeError("packaged_app_missing")
    return app_dir


def _capture(app_dir: Path, data_root: Path) -> dict:
    command = (
        "import json; from app.runtime import upgrade_guard; "
        "print(json.dumps(upgrade_guard.capture_before_update("
        "current_version='old-package', target_version='new-package')))"
    )
    result = subprocess.run(
        [sys.executable, "-c", command], cwd=app_dir,
        env=_environment(app_dir, data_root), capture_output=True, text=True,
        encoding="utf-8", timeout=20, check=False,
    )
    if result.returncode:
        raise RuntimeError(f"capture_failed:{result.stderr[-500:]}")
    lines = [line for line in result.stdout.splitlines() if line.strip().startswith("{")]
    if not lines:
        raise RuntimeError("capture_result_missing")
    return json.loads(lines[-1])


def run(zip_path: Path, *, timeout: float = 35.0) -> dict:
    zip_path = zip_path.resolve()
    if not zip_path.is_file():
        return {"ok": False, "reason": "zip_missing", "zip": str(zip_path)}
    with tempfile.TemporaryDirectory(prefix="xiaoyan-update-smoke-") as temp:
        root = Path(temp)
        data_root = root / "durable-state"
        logs = root / "logs"
        logs.mkdir()
        old_app = _extract(zip_path, root / "old-package")
        process = stream = None
        try:
            process, stream, port = _start(old_app, data_root, logs / "old.log", timeout)
            seeded = [
                _post(port, "/api/settings/assistant-name", {"name": "UpdateTestAssistant"}),
                _post(port, "/api/settings/user-title", {"title": "UpdateTestOwner"}),
                _post(port, "/api/memory", {
                    "kind": "preference", "key": "update_test_music",
                    "value": "UpdateTestMusic",
                }),
            ]
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "reason": f"old_boot_or_seed_failed:{type(exc).__name__}:{exc}"}
        finally:
            if process:
                _stop(process)
            if stream:
                stream.close()

        # Synthetic credentials verify continuity; raw values never enter the report.
        auth_values = {
            "orb_auth.json": {"token": "update-test-token", "email": "update@test.invalid",
                              "device_id": "update-test-device"},
            "orb_key.json": {"saved": True},
            "orb_config.json": {"site": "https://twfzai.com"},
            "orb_state.json": {"name": "UpdateTestAssistant", "voice": True,
                               "voice_standby": False, "remote_control": True},
        }
        data_root.mkdir(parents=True, exist_ok=True)
        for name, value in auth_values.items():
            (data_root / name).write_text(json.dumps(value), encoding="utf-8")

        process = stream = None
        try:
            captured = _capture(old_app, data_root)
            new_app = _extract(zip_path, root / "new-package")
            process, stream, port = _start(new_app, data_root, logs / "new.log", timeout)
            settings = _json_get(f"http://127.0.0.1:{port}/api/settings", timeout=5)
            memories = _json_get(f"http://127.0.0.1:{port}/api/memory", timeout=5)
            preservation = _json_get(
                f"http://127.0.0.1:{port}/api/runtime/update-preservation", timeout=5
            ).get("update_preservation") or {}
        except Exception as exc:  # noqa: BLE001
            tails = {path.name: path.read_text(encoding="utf-8", errors="replace")[-2000:]
                     for path in logs.glob("*.log")}
            return {"ok": False, "reason": f"replacement_boot_failed:{type(exc).__name__}:{exc}",
                    "capture_ok": bool(locals().get("captured", {}).get("ok")),
                    "log_tails": tails}
        finally:
            if process:
                _stop(process)
            if stream:
                stream.close()

        auth_preserved = all(
            json.loads((data_root / name).read_text(encoding="utf-8")) == value
            for name, value in auth_values.items()
        )
        memory_preserved = any(
            item.get("key") == "update_test_music" and item.get("value") == "UpdateTestMusic"
            for item in memories.get("memories") or []
        )
        snapshot_text = (data_root / "upgrade-preservation.json").read_text(encoding="utf-8")
        snapshot_redacted = not any(secret in snapshot_text for secret in (
            "update-test-token", "update@test.invalid", "UpdateTestMusic", "UpdateTestOwner"
        ))
        checks = {
            "seed_requests_ok": all(item.get("ok") for item in seeded),
            "capture_ok": bool(captured.get("ok")),
            "assistant_name_preserved": settings.get("assistant_nickname") == "UpdateTestAssistant",
            "user_title_preserved": settings.get("user_title") == "UpdateTestOwner",
            "memory_preserved": memory_preserved,
            "desktop_auth_and_preferences_preserved": auth_preserved,
            "startup_preservation_check_ok": bool(preservation.get("ok")),
            "startup_result_persisted": bool(preservation.get("verified_at")),
            "snapshot_contains_no_raw_test_identity_or_memory": snapshot_redacted,
        }
        return {
            "ok": all(checks.values()), "zip": str(zip_path), "checks": checks,
            "preservation_check_count": len(preservation.get("checks") or []),
            "honesty": "這是 package tree 更新保留狀態測試，不能取代真實 Windows Installer 更新實測。",
        }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--zip", default=str(DEFAULT_ZIP))
    parser.add_argument("--timeout", type=float, default=35.0)
    parser.add_argument("--output", default="")
    args = parser.parse_args()
    report = run(Path(args.zip), timeout=args.timeout)
    if args.output:
        Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
