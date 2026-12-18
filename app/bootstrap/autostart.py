"""Starting 小言 when the owner logs on to Windows.

A per-logon Task Scheduler task (no admin, limited rights) that runs the launcher with
the bundled, signed pythonw.exe. Where an account may not create logon tasks, the
per-user Run key is used instead. Both are what ordinary desktop programs do; neither
goes through a script host.

Before 2026-11-20 the task ran `wscript.exe LaunchXiaoyan.vbs`, and the fallback was a
Startup-folder shortcut to the same script. Installing replaces both.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

TASK_NAME = "XiaoyanSupervisor"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "XiaoyanAI"
LAUNCHER_FILE = "XiaoyanLauncher.pyw"
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def launcher_python(root: Path) -> Path:
    """The windowless Python that starts 小言 for this install."""
    root = Path(root)
    for candidate in (root / "python311" / "pythonw.exe",
                      root / ".venv" / "Scripts" / "pythonw.exe"):
        if candidate.is_file():
            return candidate
    base = Path(getattr(sys, "_base_executable", "") or sys.executable)
    pyw = base.with_name("pythonw.exe")
    return pyw if pyw.is_file() else base


def launch_command(root: Path) -> str:
    """The command line every way of starting 小言 uses (shortcut, logon, wake timer)."""
    root = Path(root)
    args = ["-E", "-s", str(root / LAUNCHER_FILE)]
    if (root / "python311" / "python.exe").is_file():
        args.append("--packaged")
    # The program is always quoted: Task Scheduler XML and the Run key both split it off there.
    return f'"{launcher_python(root)}" ' + subprocess.list2cmdline(args)


def startup_shortcut_path() -> Path:
    appdata = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    return appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "Xiaoyan AI.lnk"


def _schtasks(args: list[str]) -> subprocess.CompletedProcess:
    exe = Path(os.environ.get("WINDIR") or r"C:\Windows") / "System32" / "schtasks.exe"
    return subprocess.run([str(exe), *args], capture_output=True, text=True, encoding="mbcs",
                          errors="replace", timeout=20, creationflags=_NO_WINDOW)


def create_args(root: Path) -> list[str]:
    return ["/Create", "/TN", TASK_NAME, "/TR", launch_command(root), "/SC", "ONLOGON",
            "/DELAY", "0000:10", "/RL", "LIMITED", "/F"]


def _set_run_key(command: str | None) -> bool:
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            if command is None:
                try:
                    winreg.DeleteValue(key, RUN_VALUE)
                except FileNotFoundError:
                    pass
            else:
                winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, command)
        return True
    except OSError:
        return False


def run_key_value() -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return str(winreg.QueryValueEx(key, RUN_VALUE)[0])
    except OSError:
        return ""


def install(root: Path) -> str:
    """Register logon start; returns "task_scheduler", "run_key" or "" (failed)."""
    if sys.platform != "win32":
        return ""
    root = Path(root)
    old_shortcut = startup_shortcut_path()        # from installs before 2026-11-20
    try:
        made = _schtasks(create_args(root)).returncode == 0 and \
            _schtasks(["/Query", "/TN", TASK_NAME]).returncode == 0
    except (OSError, subprocess.SubprocessError):
        made = False
    if made:
        _set_run_key(None)
        old_shortcut.unlink(missing_ok=True)
        return "task_scheduler"
    # Some managed accounts may not create ONLOGON tasks even with limited rights.
    if _set_run_key(launch_command(root)):
        old_shortcut.unlink(missing_ok=True)
        return "run_key"
    return ""


def remove() -> bool:
    if sys.platform != "win32":
        return False
    try:
        _schtasks(["/Delete", "/TN", TASK_NAME, "/F"])
    except (OSError, subprocess.SubprocessError):
        pass
    _set_run_key(None)
    startup_shortcut_path().unlink(missing_ok=True)
    return True


def enabled() -> bool:
    if sys.platform != "win32":
        return False
    try:
        if _schtasks(["/Query", "/TN", TASK_NAME]).returncode == 0:
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    return bool(run_key_value()) or startup_shortcut_path().is_file()
