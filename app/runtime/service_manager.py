"""Service manager (開發指令 Phase 1, §二).

Owns the on-disk facts about the background service: a single-instance PID lock
(同一台電腦只能啟動一份 Supervisor) and a JSON state file the tray / UI read, plus
user-level autostart install/uninstall via Task Scheduler (no admin required — a
high-privilege Windows Service would be Session-0 isolated and break desktop UIA,
§二). All paths derive dynamically from app.paths.

The OS-mutating calls (schtasks) are isolated in tiny functions; their command
construction is pure + unit-tested, and they never need administrator rights.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

from app import paths
from app.bootstrap import autostart

TASK_NAME = "XiaoyanSupervisor"
MAC_LABEL = "com.xiaoyan.supervisor"      # launchd LaunchAgent label (per-logon)
_SERVICE_DIR = paths.DATA_ROOT / "service"
PID_FILE = _SERVICE_DIR / "supervisor.pid"
STATE_FILE = _SERVICE_DIR / "service_state.json"
RESTART_REQUEST_FILE = _SERVICE_DIR / "restart_request.json"


def _ensure_dir() -> None:
    _SERVICE_DIR.mkdir(parents=True, exist_ok=True)


# ---------- PID single-instance ----------
def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not h:
                return False
            try:
                # distinguish "still running" from "exited but handle reusable"
                code = ctypes.c_ulong()
                ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
                if code.value != 259:  # STILL_ACTIVE
                    return False
                image = _win_process_image(h)
            finally:
                ctypes.windll.kernel32.CloseHandle(h)
            # Windows reuses PIDs: after a reboot a stale supervisor.pid can name
            # an unrelated live process, which would block startup forever. The
            # supervisor is always a Python interpreter; when the image cannot be
            # read at all, trust the PID rather than risk two supervisors.
            return image is None or _is_python_image(image)
        except Exception:  # noqa: BLE001
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False  # no such process: the pid file is stale
    except PermissionError:
        return True  # exists, owned by someone else
    except OSError:
        return False


def _is_python_image(image_path: str) -> bool:
    name = os.path.basename(str(image_path).replace("\\", "/")).lower()
    return name.startswith("python")


def _win_process_image(handle) -> Optional[str]:  # pragma: no cover - Win32 only
    """Full image path of an open process handle, or None if it cannot be read."""
    try:
        import ctypes
        from ctypes import wintypes

        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buf))
        ok = ctypes.windll.kernel32.QueryFullProcessImageNameW(
            handle, 0, buf, ctypes.byref(size))
        return buf.value if ok else None
    except Exception:  # noqa: BLE001
        return None


def read_pid() -> Optional[int]:
    try:
        return int(PID_FILE.read_text(encoding="utf-8").strip())
    except Exception:  # noqa: BLE001
        return None


def is_running() -> bool:
    pid = read_pid()
    return bool(pid and _pid_alive(pid))


def acquire_lock(pid: Optional[int] = None) -> dict[str, Any]:
    """Claim the single-instance lock. Returns {acquired, holder_pid}."""
    _ensure_dir()
    me = pid or os.getpid()
    for _ in range(3):
        try:
            fd = os.open(str(PID_FILE), os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            try:
                os.write(fd, str(me).encode("utf-8"))
            finally:
                os.close(fd)
            return {"acquired": True, "holder_pid": me}
        except FileExistsError:
            existing = read_pid()
            if existing and _pid_alive(existing):
                if existing == me:
                    return {"acquired": True, "holder_pid": me}
                return {"acquired": False, "holder_pid": existing}
            try:
                PID_FILE.unlink(missing_ok=True)
            except FileNotFoundError:
                pass
            except Exception:  # noqa: BLE001
                existing = read_pid()
                return {"acquired": False, "holder_pid": existing}
    existing = read_pid()
    return {"acquired": False, "holder_pid": existing}


def release_lock() -> None:
    try:
        if read_pid() in (os.getpid(), None):
            PID_FILE.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


# ---------- service state file ----------
def write_state(state: dict[str, Any]) -> None:
    _ensure_dir()
    state = dict(state)
    state["updated_at"] = time.time()
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def read_state() -> dict[str, Any]:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def request_server_restart(reason: str = "api_unreachable") -> bool:
    """Ask the owning supervisor to recycle only its API child.

    The desktop orb is a child of the supervisor on Windows, so killing the
    supervisor process tree from the orb would also kill the orb itself.  A
    small on-disk control request keeps ownership correct and lets the existing
    supervisor terminate/restart its uvicorn child cleanly.
    """
    try:
        _ensure_dir()
        from app.files import atomic

        atomic.write_text(RESTART_REQUEST_FILE, json.dumps(
            {"reason": str(reason or "api_unreachable"), "requested_at": time.time()}, ensure_ascii=False))
        return True
    except Exception:  # noqa: BLE001
        return False


def consume_server_restart_request() -> dict[str, Any]:
    """Atomically consume one restart request; supervisor-only."""
    try:
        payload = json.loads(RESTART_REQUEST_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except Exception:  # noqa: BLE001
        payload = {"reason": "invalid_restart_request"}
    try:
        RESTART_REQUEST_FILE.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass
    return payload if isinstance(payload, dict) else {}


# ---------- autostart (Task Scheduler on Windows, launchd on macOS — both user-level) ----------
def _venv_python() -> Path:
    """The project venv python for the current OS (Windows Scripts/ vs POSIX bin/)."""
    if sys.platform == "win32":
        pyw = paths.PROJECT_ROOT / ".venv" / "Scripts" / "pythonw.exe"
        return pyw if pyw.exists() else (paths.PROJECT_ROOT / ".venv" / "Scripts" / "python.exe")
    return paths.PROJECT_ROOT / ".venv" / "bin" / "python"


def _supervisor_launch_cmd() -> str:
    """Stable per-logon command: the launcher, run by the install's own signed pythonw.exe.

    The installer may register autostart before the first-run Python environment exists,
    so the launcher (standard library only) prepares it, starts the supervisor and opens
    the orb. It used to be `wscript.exe LaunchXiaoyan.vbs` (a hidden PowerShell with
    -ExecutionPolicy Bypass), which some antivirus programs blocked (2026-11-20).
    """
    return autostart.launch_command(paths.PROJECT_ROOT)


# ---------- macOS launchd LaunchAgent (per-logon, has desktop access — needed for UIA) ----------
def mac_launch_agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{MAC_LABEL}.plist"


def build_launch_agent_plist(python: Optional[str] = None, project_root: Optional[str] = None,
                             log_path: Optional[str] = None) -> str:
    """Pure: the LaunchAgent plist XML. RunAtLoad (start at login) but NOT KeepAlive —
    the supervisor owns its own restart/backoff policy, mirroring the Windows onlogon task."""
    py = python or str(_venv_python())
    root = project_root or str(paths.PROJECT_ROOT)
    log = log_path or str(_SERVICE_DIR / "supervisor.out.log")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n'
        '<dict>\n'
        f'  <key>Label</key><string>{MAC_LABEL}</string>\n'
        '  <key>ProgramArguments</key>\n'
        f'  <array><string>{py}</string><string>-m</string>'
        '<string>app.runtime.supervisor</string></array>\n'
        f'  <key>WorkingDirectory</key><string>{root}</string>\n'
        '  <key>RunAtLoad</key><true/>\n'
        '  <key>ProcessType</key><string>Interactive</string>\n'
        f'  <key>StandardOutPath</key><string>{log}</string>\n'
        f'  <key>StandardErrorPath</key><string>{log}</string>\n'
        '</dict>\n'
        '</plist>\n'
    )


def _mac_install_autostart() -> dict[str, Any]:
    plist = mac_launch_agent_path()
    try:
        plist.parent.mkdir(parents=True, exist_ok=True)
        _ensure_dir()
        plist.write_text(build_launch_agent_plist(), encoding="utf-8")
        # reload: unload if present, then load -w (enable across logins)
        subprocess.run(["launchctl", "unload", str(plist)], capture_output=True, text=True, timeout=20)
        r = subprocess.run(["launchctl", "load", "-w", str(plist)],
                           capture_output=True, text=True, timeout=20)
        return {"ok": r.returncode == 0, "returncode": r.returncode,
                "detail": (r.stdout or r.stderr or "").strip()[:300], "plist": str(plist)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


def _mac_uninstall_autostart() -> dict[str, Any]:
    plist = mac_launch_agent_path()
    try:
        subprocess.run(["launchctl", "unload", "-w", str(plist)], capture_output=True, text=True, timeout=20)
        plist.unlink(missing_ok=True)
        return {"ok": True}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


def _mac_is_autostart_enabled() -> bool:
    if not mac_launch_agent_path().exists():
        return False
    try:
        r = subprocess.run(["launchctl", "list"], capture_output=True, text=True, timeout=20)
        return MAC_LABEL in (r.stdout or "")
    except Exception:  # noqa: BLE001
        return mac_launch_agent_path().exists()


def build_schtasks_create_args(task_name: str = TASK_NAME) -> list[str]:
    """Pure: the schtasks args to register a per-logon autostart task (no admin)."""
    return ["schtasks", "/create", "/tn", task_name, "/tr", _supervisor_launch_cmd(),
            "/sc", "onlogon", "/delay", "0000:10", "/rl", "limited", "/f"]


def build_schtasks_delete_args(task_name: str = TASK_NAME) -> list[str]:
    return ["schtasks", "/delete", "/tn", task_name, "/f"]


def build_schtasks_query_args(task_name: str = TASK_NAME) -> list[str]:
    return ["schtasks", "/query", "/tn", task_name]


def windows_startup_shortcut_path() -> Path:
    appdata = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    return appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "Xiaoyan AI.lnk"


# CREATE_NO_WINDOW:呼叫 schtasks.exe 時不彈黑色 console 視窗。少了這個,狀態頁每 ~2 秒查一次
# 自動啟動狀態(is_autostart_enabled)就會閃一個黑框(使用者:打開小言黑框一閃一閃)。
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_TEXT_KW = {
    "text": True,
    "encoding": "mbcs" if sys.platform == "win32" else "utf-8",
    "errors": "replace",
}


def install_autostart() -> dict[str, Any]:
    if sys.platform == "darwin":
        return _mac_install_autostart()
    if sys.platform != "win32":
        return {"ok": False, "reason": "autostart_unsupported_on_this_os"}
    try:
        method = autostart.install(paths.PROJECT_ROOT)
        return {"ok": bool(method), "method": method,
                "detail": method or "task scheduler and Run key both refused"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


def uninstall_autostart() -> dict[str, Any]:
    if sys.platform == "darwin":
        return _mac_uninstall_autostart()
    if sys.platform != "win32":
        return {"ok": False, "reason": "autostart_unsupported_on_this_os"}
    try:
        return {"ok": autostart.remove()}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


def is_autostart_enabled() -> bool:
    if sys.platform == "darwin":
        return _mac_is_autostart_enabled()
    if sys.platform != "win32":
        return False
    try:
        r = subprocess.run(build_schtasks_query_args(), capture_output=True, **_TEXT_KW,
                           timeout=20, creationflags=_NO_WINDOW)
        return (r.returncode == 0 or windows_startup_shortcut_path().is_file()
                or bool(autostart.run_key_value()))
    except Exception:  # noqa: BLE001
        return False
