"""Stop a running 小言 (before an update or uninstall, or from 停止小言.bat).

First the supervisor is asked to stop its whole tree; then any process of THIS install
still running - found by its command line naming the install folder - is ended.
Standard library only: the installer copies this file and procs.py out and runs them
with the Python the old install already has, before the new files are in place.

Before 2026-11-20 this was a PowerShell command line run with -ExecutionPolicy Bypass
that killed processes found through WMI - during installation, which behaviour-based
antivirus reads as a dropper ending security tools. It also ended any app.orb on the
computer, a development copy included; only this install's processes are ended now.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

try:
    from . import procs
except ImportError:                      # copied out by the installer
    import procs  # type: ignore

NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_NAMES = {"python.exe", "pythonw.exe", "node.exe"}


def data_root(root: Path) -> Path:
    if (root / "python311" / "python.exe").is_file() and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "XiaoyanAI" / "data"
    return Path(os.environ.get("XIAOYAN_DATA_ROOT") or root / "runtime")


def ours(root: Path) -> list[int]:
    """Processes of this install, never this one nor the one that started it."""
    key = os.path.normcase(str(Path(root).resolve())).rstrip("\\/") + os.sep
    me = os.getpid()
    table = procs.snapshot()
    parent = table.get(me, (0, ""))[0]
    out = []
    for pid, (_ppid, name) in table.items():
        if pid in (me, parent) or name.lower() not in _NAMES:
            continue
        line = os.path.normcase(procs.command_line(pid))
        if key in line or key.rstrip(os.sep) + '"' in line:
            out.append(pid)
    return out


def stop_install(root: Path, *, graceful_s: float = 20.0) -> list[int]:
    root = Path(root).resolve()
    env = dict(os.environ, PYTHONUTF8="1", XIAOYAN_DATA_ROOT=str(data_root(root)))
    venv_python = root / ".venv" / "Scripts" / "python.exe"
    if venv_python.is_file():
        try:
            subprocess.run([str(venv_python), "-X", "utf8", "-m", "app.runtime.control", "stop"],
                           cwd=root, env=env, capture_output=True, timeout=graceful_s,
                           creationflags=NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            pass
    ended = []
    for _ in range(2):
        left = ours(root)
        if not left:
            break
        for pid in left:
            ended += procs.terminate_tree(pid)
        time.sleep(0.4)
    try:
        (data_root(root) / "xiaoyan.pid").unlink(missing_ok=True)
    except OSError:
        pass
    return ended


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
    stop_install(target)
