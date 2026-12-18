"""Outer guard for the read-only live window diagnostic (prepared 2026-12-01).

Python imports this file at interpreter start (it is found through PYTHONPATH), BEFORE the
diagnostic script and before any module of the project. It is active only when
XIAOYAN_WINDIAG_GUARD_LOG names a log file. Kept in the repository as a file of its own
folder: nothing loads it unless that folder is put on PYTHONPATH on purpose.

The diagnostic may READ a short list of facts about windows. Everything else that could
touch the desktop is refused here, at the door to Windows itself, on ANY library handle
(`ctypes.windll.user32` or a private `ctypes.WinDLL("user32")`):

  user32      only the functions on the read list below. Not on it, so refused: every input
              (SendInput, keybd_event, mouse_event, SetCursorPos), every message (SendMessage,
              PostMessage), focus and foreground (SetForegroundWindow, SetFocus, SetActiveWindow,
              BringWindowToTop, AttachThreadInput), every change to a window (ShowWindow,
              SetWindowPos, MoveWindow, CloseWindow, DestroyWindow, SetWindowText), hooks, the
              clipboard, device contexts (a picture of the screen), child-window enumeration.
  dwmapi      only DwmGetWindowAttribute (is the window cloaked).
  kernel32    OpenProcess only with access 0x1000 (query limited information: the program's
              path and start time, nothing of its memory); never a process start, end or
              memory call.
  any other library reached through ctypes (oleacc, UI Automation, ole32, shell32, gdi32,
              advapi32, ntdll ...): everything.
  also        every network connection, every program start, os.startfile / os.system /
              os.kill, webbrowser, registry writes, PIL.ImageGrab, and the import of any
              library that sends input, automates windows or takes pictures of the screen.

Mode (XIAOYAN_WINDIAG_GUARD_MODE):
  dry         even the read list is refused: for the offline self-check and the unit tests.
  none        the read list without any window title (GetWindowTextW is refused).
  in_memory   the read list plus the three calls the project's own code makes
              (GetWindowTextW, GetWindowRect, IsWindow).

A refused call is NOT carried out: it is written to the log and the whole process ends at
once (exit code 97). Looking a function up, or setting its argument types, is not a call.
Every call that IS let through is counted by name and written to the log at the end.
"""

import os

_LOG = os.environ.get("XIAOYAN_WINDIAG_GUARD_LOG")
WINDIAG_GUARD = None

if _LOG:
    import atexit
    import ctypes
    import json
    import socket
    import subprocess
    import sys
    import time

    _MODE = os.environ.get("XIAOYAN_WINDIAG_GUARD_MODE", "dry")
    if _MODE not in ("dry", "none", "in_memory"):
        _MODE = "dry"
    _STATE = {"blocked": 0}
    _COUNTS: dict = {}

    USER32_HARMLESS = frozenset({
        "SetProcessDPIAware", "SetProcessDpiAwarenessContext", "GetDpiForSystem", "GetSystemMetrics",
        "IsProcessDPIAware", "GetProcessDpiAwarenessContext", "GetThreadDpiAwarenessContext"})
    USER32_READS = frozenset({
        "GetForegroundWindow", "GetAncestor", "EnumWindows", "GetTopWindow", "GetWindow", "IsWindowVisible",
        "IsIconic", "GetClassNameW", "GetWindowTextLengthW", "GetWindowThreadProcessId", "GetWindowLongW",
        "GetLastInputInfo"})
    USER32_PROJECT_READS = frozenset({"GetWindowTextW", "GetWindowRect", "IsWindow"})
    DWMAPI_READS = frozenset({"DwmGetWindowAttribute"})
    KERNEL32_NEVER = frozenset({
        "TerminateProcess", "CreateProcessW", "CreateProcessA", "WinExec", "WriteProcessMemory", "ReadProcessMemory",
        "VirtualAllocEx", "VirtualProtectEx", "CreateRemoteThread", "CreateRemoteThreadEx", "DebugActiveProcess",
        "SuspendThread", "ResumeThread", "TerminateThread", "GenerateConsoleCtrlEvent", "OpenThread",
        "SetThreadContext", "QueueUserAPC", "DuplicateHandle"})
    QUERY_LIMITED = 0x1000
    # Libraries of Python and the C runtime themselves; nothing of the desktop is in them.
    PLAIN_LIBRARIES = frozenset({"", "msvcrt", "ucrtbase", "vcruntime140", "python3", "python311", "python"})
    NEVER_IMPORT = ("comtypes", "pyautogui", "pynput", "pywinauto", "uiautomation", "mss", "playwright",
                    "win32api", "win32gui", "win32con", "win32process", "win32com", "pythoncom", "keyboard", "mouse")

    def _write(entry: dict) -> None:
        entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "pid": os.getpid(), **entry}
        with open(_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def _stop(what: str) -> None:
        """Not carried out; written down; the process ends now."""
        _STATE["blocked"] += 1
        _write({"event": "BLOCKED_AND_STOPPED", "what": what, "let_through_before": dict(_COUNTS)})
        os._exit(97)

    def _library(handle) -> str:
        name = os.path.basename(str(getattr(handle, "_name", "") or "")).lower()
        return name[:-4] if name.endswith(".dll") else name

    def _user32_allowed() -> frozenset:
        if _MODE == "dry":
            return USER32_HARMLESS
        if _MODE == "none":
            return USER32_HARMLESS | USER32_READS
        return USER32_HARMLESS | USER32_READS | USER32_PROJECT_READS

    def _verdict(library: str, name: str) -> str:
        """allow | count | check_access | refuse"""
        if library == "user32":
            if name in USER32_HARMLESS:
                return "allow"
            return "count" if name in _user32_allowed() else "refuse"
        if library == "dwmapi":
            return "count" if (_MODE != "dry" and name in DWMAPI_READS) else "refuse"
        if library == "kernel32":
            if name in KERNEL32_NEVER:
                return "refuse"
            if name == "OpenProcess":
                return "refuse" if _MODE == "dry" else "check_access"
            return "allow"
        return "allow" if library in PLAIN_LIBRARIES else "refuse"

    class _Through:
        """A function that is let through: counted by name, and for OpenProcess let through
        only when it asks for no more than the program's path and start time. Its argument
        and result types are set on the real function."""

        def __init__(self, real, label: str, check_access: bool):
            object.__setattr__(self, "_real", real)
            object.__setattr__(self, "_label", label)
            object.__setattr__(self, "_check_access", check_access)

        def __call__(self, *args):
            if self._check_access:
                wanted = args[0] if args else None
                wanted = getattr(wanted, "value", wanted)
                if wanted != QUERY_LIMITED:
                    _stop(f"{self._label}(access={wanted!r})")
            _COUNTS[self._label] = _COUNTS.get(self._label, 0) + 1
            return self._real(*args)

        def __setattr__(self, name, value):
            setattr(self._real, name, value)

        def __getattr__(self, name):
            return getattr(self._real, name)

    _real_getitem = ctypes.CDLL.__getitem__

    def _guarded_getitem(self, name):
        if not isinstance(name, str):
            return _real_getitem(self, name)
        library = _library(self)
        verdict = _verdict(library, name)
        if verdict == "refuse":
            def refused(*_a, **_k):
                _stop(f"{library}.{name}")
            refused.__name__ = f"refused_{library}_{name}"
            return refused
        real = _real_getitem(self, name)
        if verdict == "allow":
            return real
        return _Through(real, f"{library}.{name}", verdict == "check_access")

    ctypes.CDLL.__getitem__ = _guarded_getitem

    # -- no network at all
    def _no_connect(self, *_a, **_k):
        _stop("socket.connect")

    socket.socket.connect = _no_connect
    socket.socket.connect_ex = _no_connect

    # -- no program is started, ended or signalled. Python 3.11's own `platform` module runs
    # the `ver` command the first time it is asked for the Windows version; here it is told
    # there is no such answer, so it uses what the interpreter already knows - no program runs.
    import platform

    platform._syscmd_ver = lambda *_a, **_k: ("", "", "")

    class GuardedPopen(subprocess.Popen):
        def __init__(self, args=None, *a, **k):
            first = args[0] if isinstance(args, (list, tuple)) and args else args
            _stop(f"process:{os.path.basename(str(first or '')).lower() or '?'}")

    subprocess.Popen = GuardedPopen
    for _name in ("startfile", "system", "kill", "spawnv", "spawnve", "spawnl", "spawnle", "execv", "execve", "execl"):
        if hasattr(os, _name):
            setattr(os, _name, lambda *_a, _n=_name, **_k: _stop(f"os.{_n}"))
    try:
        import webbrowser

        webbrowser.open = lambda *_a, **_k: _stop("webbrowser.open")
    except Exception:  # noqa: BLE001
        pass
    try:
        import winreg

        for _name in ("SetValue", "SetValueEx", "CreateKey", "CreateKeyEx", "DeleteKey", "DeleteKeyEx", "DeleteValue"):
            setattr(winreg, _name, lambda *_a, _n=_name, **_k: _stop(f"winreg.{_n}"))
    except Exception:  # noqa: BLE001
        pass

    class _NeverImported:
        """A library that sends input, automates windows or takes pictures: not imported."""

        def find_spec(self, fullname, path=None, target=None):
            if fullname.split(".")[0] in NEVER_IMPORT:
                _stop(f"import:{fullname.split('.')[0]}")
            return None

    sys.meta_path.insert(0, _NeverImported())
    try:
        from PIL import ImageGrab

        ImageGrab.grab = lambda *_a, **_k: _stop("PIL.ImageGrab.grab")
        ImageGrab.grabclipboard = lambda *_a, **_k: _stop("PIL.ImageGrab.grabclipboard")
        _grab = "guarded"
    except Exception as exc:  # noqa: BLE001
        _grab = f"not importable ({type(exc).__name__})"

    WINDIAG_GUARD = {"mode": _MODE, "log": _LOG, "counts": _COUNTS,
                     "user32_let_through": sorted(_user32_allowed() - USER32_HARMLESS)}
    _write({"event": "GUARD_INSTALLED", "mode": _MODE, "argv": list(getattr(sys, "argv", []))[1:],
            "executable": os.path.basename(sys.executable),
            "before_project_import": not any(m == "app" or m.startswith("app.") or m.startswith("tests.") for m in sys.modules),
            "user32_let_through": sorted(_user32_allowed() - USER32_HARMLESS),
            "dwmapi_let_through": sorted(DWMAPI_READS) if _MODE != "dry" else [],
            "kernel32": "OpenProcess with access 0x1000 only; never " + ", ".join(sorted(KERNEL32_NEVER))
            if _MODE != "dry" else "OpenProcess refused; never " + ", ".join(sorted(KERNEL32_NEVER)),
            "refused": ["every other user32 / dwmapi function", "every other library through ctypes",
                        "socket.connect", "every program start", "os.startfile / system / kill / spawn / exec",
                        "webbrowser.open", "registry writes", f"PIL.ImageGrab: {_grab}",
                        "import of: " + ", ".join(NEVER_IMPORT)]})
    atexit.register(lambda: _write({"event": "PROCESS_ENDED_NORMALLY", "blocked": _STATE["blocked"],
                                    "let_through": dict(_COUNTS)}))
