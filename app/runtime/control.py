"""Tiny CLI the .bat launchers call (開發指令 Phase 1, §二).

    python -m app.runtime.control stop|status|enable-autostart|disable-autostart

Keeps the .bat files trivial + ASCII (no codepage issues) while the real logic
stays in service_manager. Stopping the supervisor terminates its process tree so
the managed uvicorn child stops too.
"""

from __future__ import annotations

import subprocess
import sys

from app.runtime import service_manager

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def stop() -> int:
    # A stop the owner asked for is not a crash. 停止小言.bat / 重啟小言.bat call this
    # and then force-close the orb, which never gets to record its own clean exit,
    # so every restart and every update was followed by 「小言上次異常關閉，是否傳送
    # 診斷資料？」. Recorded first, before anything is closed; a real crash (nothing
    # asked it to stop) is still reported.
    try:
        from app.runtime import problem_reporting

        problem_reporting.mark_clean_shutdown()
    except Exception:  # noqa: BLE001 - never block a stop over bookkeeping
        pass
    pid = service_manager.read_pid()
    if not pid or not service_manager.is_running():
        print("supervisor not running.")
        service_manager.release_lock()
        return 0
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       capture_output=True, text=True, encoding="mbcs", errors="replace",
                       creationflags=_NO_WINDOW)
    else:
        import os
        import signal

        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    # We just killed that pid, so clear its lock file even though we are a
    # different process (release_lock only removes our own / empty lock).
    try:
        service_manager.PID_FILE.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass
    print(f"stopped supervisor pid={pid}.")
    return 0


def status() -> int:
    st = service_manager.read_state()
    print("running:", service_manager.is_running(), "| pid:", service_manager.read_pid())
    print("state:", st.get("state"), "| restarts:", st.get("restart_count"),
          "| last_error:", st.get("last_error"))
    print("autostart_enabled:", service_manager.is_autostart_enabled())
    return 0


def main(argv: list[str]) -> int:
    cmd = (argv[0] if argv else "status").lower()
    if cmd == "stop":
        return stop()
    if cmd == "status":
        return status()
    if cmd == "enable-autostart":
        print(service_manager.install_autostart())
        return 0
    if cmd == "disable-autostart":
        print(service_manager.uninstall_autostart())
        return 0
    print(f"unknown command: {cmd}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
