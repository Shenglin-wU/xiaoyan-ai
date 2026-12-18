"""Boot a clean release ZIP twice without importing anything from the dev tree.

This is stronger than an import smoke test: it starts the packaged FastAPI app,
probes the live runtime endpoints, stops it, starts it again with the same fresh
data root, and verifies that runtime state never polluted the package directory.
It does not replace a physical clean-Windows installer test.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ZIP = ROOT / "dist" / "newxiaoyan-clean.zip"


def _tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted((item for item in root.rglob("*") if item.is_file()),
                       key=lambda item: item.relative_to(root).as_posix()):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    return digest.hexdigest()


def _has_unicode_and_space(path: Path) -> bool:
    value = str(path)
    return " " in value and any(ord(char) > 127 for char in value)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _json_get(url: str, timeout: float = 1.5) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 - localhost only
        return json.loads(response.read().decode("utf-8"))


def _wait_ready(port: int, process: subprocess.Popen, timeout: float) -> tuple[dict, float]:
    started = time.monotonic()
    last_error = "not_started"
    while time.monotonic() - started < timeout:
        if process.poll() is not None:
            raise RuntimeError(f"server_exited_{process.returncode}")
        try:
            health = _json_get(f"http://127.0.0.1:{port}/healthz")
            if health.get("ok"):
                return health, round(time.monotonic() - started, 3)
            last_error = "health_not_ok"
        except (OSError, ValueError, urllib.error.URLError) as exc:
            last_error = type(exc).__name__
        time.sleep(0.15)
    raise TimeoutError(f"health_timeout:{last_error}")


def _stop(process: subprocess.Popen, *, _platform: str | None = None) -> None:
    if process.poll() is not None:
        return
    platform = os.name if _platform is None else _platform
    if platform == "nt":
        # uvicorn may start TTS/player helpers that outlive the parent process and
        # keep generated WAV files locked.  Stop the complete process tree so an
        # update can replace or remove the old application/data directories.
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=12,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        time.sleep(0.2)
        return
    process.terminate()
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _boot_once(app_dir: Path, data_root: Path, logs_dir: Path, sequence: int,
               timeout: float) -> dict:
    port = _free_port()
    stdout_path = logs_dir / f"boot-{sequence}-stdout.log"
    stderr_path = logs_dir / f"boot-{sequence}-stderr.log"
    env = os.environ.copy()
    env.update({
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": str(app_dir),
        "XIAOYAN_DATA_ROOT": str(data_root),
        "XIAOYAN_BROWSER_RUNTIME": "auto",
        "XIAOYAN_STANDBY_VOICE": "0",
    })
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with stdout_path.open("w", encoding="utf-8") as stdout, \
            stderr_path.open("w", encoding="utf-8") as stderr:
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
             "--port", str(port), "--log-level", "warning"],
            cwd=app_dir,
            env=env,
            stdout=stdout,
            stderr=stderr,
            creationflags=flags,
        )
        try:
            health, ready_s = _wait_ready(port, process, timeout)
            status = _json_get(f"http://127.0.0.1:{port}/api/runtime/status", timeout=3)
            diagnostics = _json_get(
                f"http://127.0.0.1:{port}/api/runtime/quality-scorecard", timeout=3)
            return {
                "ok": bool(health.get("ok") and status.get("ok") and diagnostics.get("ok")),
                "ready_s": ready_s,
                "service_state": status.get("service_state"),
                "keepalive_running": bool((status.get("keepalive") or {}).get("running")),
                "quality_scorecard_available": diagnostics.get("ok") is True,
            }
        finally:
            _stop(process)


def _run_packaged_understanding_baseline(app_dir: Path, temp_root: Path) -> dict:
    """Run the benchmark from the extracted tree, never the developer checkout."""
    script = app_dir / "scripts" / "understanding_baseline.py"
    corpus = app_dir / "scripts" / "data" / "understanding_eval.json"
    if not script.is_file() or not corpus.is_file():
        return {"ok": False, "reason": "packaged_understanding_assets_missing"}
    report_path = temp_root / "understanding-package-report.json"
    env = os.environ.copy()
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONPATH": str(app_dir),
                "XIAOYAN_DATA_ROOT": str(temp_root / "understanding-runtime")})
    completed = subprocess.run(
        [sys.executable, str(script), "--corpus", str(corpus),
         "--output", str(report_path)],
        cwd=app_dir,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        report = {}
    return {
        "ok": completed.returncode == 0 and report.get("target_met") is True,
        "returncode": completed.returncode,
        "cases": report.get("cases"),
        "case_accuracy": report.get("case_accuracy"),
        "p95_ms": (report.get("latency_ms") or {}).get("p95"),
        "stderr_tail": completed.stderr[-1000:],
    }


def run(zip_path: Path, *, timeout: float = 35.0) -> dict:
    zip_path = zip_path.resolve()
    if not zip_path.is_file():
        return {"ok": False, "reason": "zip_missing", "zip": str(zip_path)}
    with tempfile.TemporaryDirectory(prefix="xiaoyan-package-smoke-") as temp:
        # Exercise the packaged app under the path shape used by many Windows
        # accounts. This catches quoting and path-encoding failures before a
        # physical clean-machine installer run.
        temp_root = Path(temp) / "中文 使用者 路徑"
        temp_root.mkdir(parents=True)
        extract_root = temp_root / "package"
        data_root = temp_root / "runtime"
        logs_dir = temp_root / "logs"
        logs_dir.mkdir(parents=True)
        with zipfile.ZipFile(zip_path) as archive:
            archive.extractall(extract_root)
        app_dir = extract_root / "newxiaoyan"
        if not (app_dir / "app" / "main.py").is_file():
            return {"ok": False, "reason": "packaged_app_missing", "zip": str(zip_path)}

        before = _tree_digest(app_dir)
        understanding_check = _run_packaged_understanding_baseline(app_dir, temp_root)
        boots = []
        try:
            boots.append(_boot_once(app_dir, data_root, logs_dir, 1, timeout))
            boots.append(_boot_once(app_dir, data_root, logs_dir, 2, timeout))
        except Exception as exc:  # noqa: BLE001
            tails = {}
            for log in logs_dir.glob("*.log"):
                tails[log.name] = log.read_text(encoding="utf-8", errors="replace")[-3000:]
            return {
                "ok": False,
                "reason": f"{type(exc).__name__}:{exc}",
                "boots": boots,
                "log_tails": tails,
            }
        after = _tree_digest(app_dir)
        package_unchanged = before == after
        runtime_created = (data_root / "db").is_dir()
        unicode_space_path_preflight = _has_unicode_and_space(temp_root)
        return {
            "ok": (all(item.get("ok") for item in boots) and package_unchanged
                   and runtime_created and unicode_space_path_preflight
                   and understanding_check.get("ok") is True),
            "zip": str(zip_path),
            "boots": boots,
            "packaged_understanding": understanding_check,
            "package_unchanged": package_unchanged,
            "runtime_external_to_package": runtime_created,
            "unicode_space_path_preflight": unicode_space_path_preflight,
            "honesty": "這是安裝包自動煙霧測試，不能取代實體 Windows 安裝、麥克風與登入網頁工具實測。",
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
