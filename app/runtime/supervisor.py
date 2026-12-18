"""Supervisor (開發指令 Phase 1, §一/§二).

Keeps the 小言 API server (uvicorn) alive in the background: spawns it as a child
process, restarts it on crash with exponential backoff, and gives up on a crash
LOOP instead of restarting forever (§一.6). Single-instance via the service
manager's PID lock. Writes the service state file the tray / UI read.

Run as:  python -m app.runtime.supervisor

The restart/backoff math is a pure, unit-tested class so the policy is verified
without spawning real servers; the run loop uses it. The Agent Core, Interrupt
Channel and cancellation registry are untouched — the supervisor only manages the
*process*, never the task logic.
"""

from __future__ import annotations

import os
import json
import re
import signal
import subprocess
import sys
import time
import http.client
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Optional

from app import paths
from app.logging_setup import get_logger
from app.runtime import heartbeat, service_manager

logger = get_logger("app.runtime.supervisor")

HOST = "127.0.0.1"
PORT = 8800
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


@dataclass
class BackoffPolicy:
    """Exponential backoff with a crash-loop ceiling. Pure + testable."""
    base_s: float = 2.0
    factor: float = 2.0
    max_s: float = 60.0
    # If the child stays up at least this long, the crash is treated as isolated
    # and the backoff resets.
    stable_run_s: float = 30.0
    # Give up if more than this many restarts happen within the window.
    max_restarts_in_window: int = 5
    window_s: float = 120.0

    consecutive: int = 0
    _recent: list = field(default_factory=list)

    def delay(self) -> float:
        d = self.base_s * (self.factor ** max(0, self.consecutive - 1))
        return min(d, self.max_s)

    def record_exit(self, ran_for_s: float, now: float) -> None:
        if ran_for_s >= self.stable_run_s:
            self.consecutive = 0
        else:
            self.consecutive += 1
        self._recent.append(now)
        self._recent = [t for t in self._recent if now - t <= self.window_s]

    def crash_looping(self) -> bool:
        return len(self._recent) > self.max_restarts_in_window


@dataclass
class HealthWatchdog:
    """Detect a live-but-unresponsive API process without punishing cold start."""
    startup_grace_s: float = 20.0
    probe_interval_s: float = 2.0
    failure_threshold: int = 3
    # A slower laptop can briefly starve the API thread while Whisper, browser
    # startup, or antivirus scanning uses the CPU.  A few short probe timeouts do
    # not prove that the process is wedged.  Require a sustained outage before
    # recycling the child so an in-flight task is not killed and retried.
    minimum_outage_s: float = 30.0
    # A probe that CONNECTED but got no reply in time (TimeoutError) means the
    # process is up and its socket accepts; it is busy, not dead. On a slow
    # laptop (2026-11-03, another computer) local Whisper starved the API for
    # just over 30 s three times in an hour and each time the API was killed,
    # its ~20 s restart adding more load. Only a refused / broken connection
    # restarts after minimum_outage_s; slowness alone gets slow_outage_s.
    slow_outage_s: float = 120.0
    # A server that has not been ready once since it was launched is still STARTING:
    # nothing it fails is an outage until this long. Another computer (2026-11-15) took
    # 44 s for a normal start and 47 s just to begin logging under load; with 20 s of
    # grace plus 30 s of 「connection refused」 every new server was killed at 52-58 s,
    # before it could answer, three times in a row - each restart adding the load that
    # made the next start slower. A process that never comes up still goes after this.
    startup_allowance_s: float = 180.0
    only_slow: bool = True
    consecutive_failures: int = 0
    last_probe_at: float = 0.0
    ready_observed: bool = False
    last_detail: str = "not_probed"
    unhealthy_since: float = 0.0

    def due(self, now: float) -> bool:
        return self.last_probe_at <= 0 or now - self.last_probe_at >= self.probe_interval_s

    def record(self, *, ok: bool, now: float, started_at: float, detail: str = "") -> None:
        self.last_probe_at = now
        self.last_detail = detail or ("ok" if ok else "unreachable")
        if ok:
            self.ready_observed = True
            self.consecutive_failures = 0
            self.unhealthy_since = 0.0
            self.only_slow = True
            return
        if now - started_at >= self.startup_grace_s:
            if self.unhealthy_since <= 0:
                self.unhealthy_since = now
                self.only_slow = True
            if self.last_detail != "TimeoutError":
                self.only_slow = False
            self.consecutive_failures += 1

    def should_restart(self, now: float | None = None, *, started_at: float | None = None) -> bool:
        if self.consecutive_failures < self.failure_threshold or self.unhealthy_since <= 0:
            return False
        current = time.time() if now is None else now
        if (not self.ready_observed and started_at is not None
                and current - started_at < self.startup_allowance_s):
            return False                          # still starting up, not out of service
        needed = max(self.minimum_outage_s, self.slow_outage_s) if self.only_slow else self.minimum_outage_s
        return current - self.unhealthy_since >= needed


def _server_cmd() -> list[str]:
    return [_console_python_executable(), "-m", "uvicorn", "app.main:app",
            "--host", HOST, "--port", str(PORT)]


def _console_python_executable() -> str:
    """Use this environment without inheriting pythonw's missing stdio."""
    executable = sys.executable
    if sys.platform == "win32" and os.path.basename(executable).lower() == "pythonw.exe":
        console_python = os.path.join(os.path.dirname(executable), "python.exe")
        if os.path.isfile(console_python):
            return console_python
    return executable


def _popen_no_window_kwargs() -> dict:
    """Windows-only subprocess options to prevent transient black console windows."""
    return {"creationflags": _NO_WINDOW} if _NO_WINDOW else {}


def _installed_release_version() -> str:
    """Read the release on disk so a long-lived supervisor detects updates."""
    try:
        source = (paths.PROJECT_ROOT / "app" / "__init__.py").read_text(
            encoding="utf-8"
        )
        match = re.search(r'^RELEASE_VERSION\s*=\s*["\']([^"\']+)', source, re.M)
        return match.group(1).strip() if match else ""
    except Exception:  # noqa: BLE001
        return ""


def _health_probe(timeout: float = 1.5) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(f"http://{HOST}:{PORT}/healthz", timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict):
                return False, "malformed_health_payload"
            if response.status != 200 or not bool(payload.get("ok")):
                return False, f"http_{response.status}"
            running = str(payload.get("release_version") or "").strip()
            installed = _installed_release_version()
            if running and installed and running != installed:
                return True, f"version_mismatch:{running}->{installed}"
            return True, "ok"
    except (OSError, urllib.error.URLError, http.client.HTTPException, ValueError) as exc:
        # A half-written or garbled /healthz reply (IncompleteRead, bad JSON, bad
        # UTF-8) is an unhealthy probe, never an exception that kills the supervisor.
        return False, type(exc).__name__


def _orb_already_running() -> bool:
    """對話球是否已在跑(它綁 127.0.0.1:8806 當單例鎖)。綁得起來=沒有球在跑。"""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 8806))
        s.close()
        return False
    except OSError:
        return True


def _launch_orb() -> None:
    """Spawn the desktop 對話球 once the server is up. Skip if one is already running
    (避免每次 server 重啟就再 spawn 一個立刻自殺的球 → 反覆生系統 python 球的亂象)。
    Opt out with XIAOYAN_ORB=0."""
    if os.environ.get("XIAOYAN_ORB", "1") == "0":
        return
    if _orb_already_running():
        logger.info("orb already running (8806 held) — not spawning a duplicate")
        return
    try:
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        exe = pyw if os.path.exists(pyw) else sys.executable
        subprocess.Popen([exe, "-m", "app.orb"], cwd=str(paths.PROJECT_ROOT),
                         **_popen_no_window_kwargs())
        logger.info("launched desktop 對話球")
    except Exception as e:  # noqa: BLE001 — orb is optional UI; never kill the supervisor
        logger.info("orb not started: %s", e)


def _write_state(state: str, policy: BackoffPolicy, last_error: str = "") -> None:
    service_manager.write_state({
        "state": state,
        "pid": os.getpid(),
        "server_url": f"http://{HOST}:{PORT}",
        "restart_count": len(policy._recent),
        "consecutive_failures": policy.consecutive,
        "last_error": last_error,
        "started_at": heartbeat.aggregate()["service"].get("started_at"),
    })


def run(max_cycles: Optional[int] = None) -> int:
    """Supervisor main loop. `max_cycles` bounds the loop for tests; None = forever.
    Returns an exit code."""
    lock = service_manager.acquire_lock()
    if not lock["acquired"]:
        logger.error("another supervisor is already running (pid=%s)", lock["holder_pid"])
        return 3

    heartbeat.init(started_at=time.time())
    policy = BackoffPolicy()
    stopping = {"flag": False}

    def _on_signal(_sig, _frm):
        stopping["flag"] = True
    try:
        signal.signal(signal.SIGINT, _on_signal)
        signal.signal(signal.SIGTERM, _on_signal)
    except Exception:  # noqa: BLE001 — not all platforms/threads allow this
        pass

    # Best-effort system tray (§一.3-4). Runs in its own thread with a stop hook;
    # degrades to headless without crashing the supervisor.
    if max_cycles is None:
        try:
            import threading

            from app.runtime import tray

            threading.Thread(
                target=lambda: tray.run_tray(stop_cb=lambda: stopping.__setitem__("flag", True)),
                name="xiaoyan-tray", daemon=True).start()
        except Exception as e:  # noqa: BLE001
            logger.info("tray not started: %s", e)

    cycles = 0
    orb_started = {"flag": False}
    terminal_state = "stopping"
    terminal_error = ""
    try:
        while not stopping["flag"]:
            if max_cycles is not None and cycles >= max_cycles:
                break
            cycles += 1
            _write_state("starting", policy)
            logger.info("supervisor: launching API server %s", _server_cmd())
            started = time.time()
            try:
                proc = subprocess.Popen(_server_cmd(), cwd=str(paths.PROJECT_ROOT),
                                        **_popen_no_window_kwargs())
            except Exception as e:  # noqa: BLE001
                logger.error("failed to launch server: %s", e)
                heartbeat.record_restart(str(e))
                _write_state("error", policy, str(e))
                time.sleep(policy.delay())
                continue

            watchdog = HealthWatchdog(
                startup_grace_s=float(os.environ.get("XIAOYAN_SUPERVISOR_STARTUP_GRACE_S", "20")),
                probe_interval_s=float(os.environ.get("XIAOYAN_SUPERVISOR_HEALTH_INTERVAL_S", "2")),
                failure_threshold=max(1, int(os.environ.get("XIAOYAN_SUPERVISOR_HEALTH_FAILURES", "3"))),
                minimum_outage_s=max(
                    10.0,
                    float(os.environ.get("XIAOYAN_SUPERVISOR_MIN_OUTAGE_S", "30")),
                ),
                slow_outage_s=float(os.environ.get("XIAOYAN_SUPERVISOR_SLOW_OUTAGE_S", "120")),
                startup_allowance_s=float(os.environ.get("XIAOYAN_SUPERVISOR_STARTUP_ALLOWANCE_S", "180")),
            )
            forced_reason = ""
            # Wait for the child to exit, a stop signal, or a live-process health failure.
            while proc.poll() is None and not stopping["flag"]:
                now = time.time()
                restart_request = service_manager.consume_server_restart_request()
                if restart_request:
                    forced_reason = "restart_requested:%s" % (
                        restart_request.get("reason") or "api_unreachable"
                    )
                    logger.warning("API recycle requested by local client (%s)", forced_reason)
                    _terminate(proc)
                    break
                if watchdog.due(now):
                    healthy, detail = _health_probe()
                    was_ready = watchdog.ready_observed
                    watchdog.record(ok=healthy, now=now, started_at=started, detail=detail)
                    if healthy and detail.startswith("version_mismatch:"):
                        # Only the supervisor owns the API child lifecycle. A
                        # desktop client never kills/restarts a healthy process.
                        forced_reason = detail
                        logger.info("installed API changed; recycling child (%s)", detail)
                        _terminate(proc)
                        break
                    if healthy and not was_ready:
                        _write_state("ready", policy)
                        if max_cycles is None and not orb_started["flag"]:
                            orb_started["flag"] = True
                            _launch_orb()
                    elif watchdog.should_restart(now, started_at=started):
                        forced_reason = (
                            f"health_watchdog:{watchdog.last_detail}:"
                            f"failures={watchdog.consecutive_failures}"
                        )
                        logger.error("API process alive but unhealthy; restarting (%s)", forced_reason)
                        _terminate(proc)
                        break
                time.sleep(0.5)
            if stopping["flag"]:
                _terminate(proc)
                break

            ran_for = time.time() - started
            code = proc.returncode
            policy.record_exit(ran_for, time.time())
            exit_reason = forced_reason or f"server exited rc={code}"
            heartbeat.record_restart(f"{exit_reason} after {ran_for:.0f}s")
            logger.warning("%s after %.0fs (consecutive=%s)",
                           exit_reason, ran_for, policy.consecutive)

            if policy.crash_looping():
                logger.error("crash loop detected — giving up to avoid infinite restart")
                terminal_state = "error"
                terminal_error = "crash_loop"
                return 4

            delay = policy.delay()
            _write_state("restarting", policy, exit_reason)
            time.sleep(delay)
    finally:
        _write_state(terminal_state, policy, terminal_error)
        service_manager.release_lock()
    return 0


def _terminate(proc: "subprocess.Popen") -> None:
    try:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except Exception:  # noqa: BLE001
            proc.kill()
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    raise SystemExit(run())
