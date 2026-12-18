"""Outer guard for the one approved P0d held-out run (2026-12-01).

Python imports this file at interpreter start, BEFORE the evaluation script and before any
module of the project is imported (it is found through PYTHONPATH; nothing in the repository
is changed). It is active only when XIAOYAN_P0D_GUARD_LOG names a log file.

The frozen harness replaces the project's own functions for the length of each case and
counts attempts on the shared `ctypes.windll.user32` input functions. This guard sits
beneath all of that, at the door to Windows itself:

  - every user32 function not on a short list of harmless ones (DPI, metrics), on ANY
    library handle (`ctypes.windll.user32` or a private `ctypes.WinDLL("user32")`): window
    enumeration, the foreground window, window text / class / rectangle, focus, messages,
    input, the clipboard, hooks, device contexts;
  - oleacc (MSAA), uiautomationcore, dwmapi: everything; ole32 object creation (how UI
    Automation is reached); shell32 ShellExecute; gdi32 screen copies; PIL.ImageGrab;
  - a network connection outside the harness's own wire; a program start other than `git`
    (the evaluation script's own bookkeeping); os.startfile / os.system / webbrowser.

A call to any of them is NOT carried out: it is written to the log and the whole process is
ended at once (exit code 97) - a prohibited event stops the run. Looking a function up, or
setting its argument types, is not a call and does nothing.
"""

import os

_LOG = os.environ.get("XIAOYAN_P0D_GUARD_LOG")

if _LOG:
    import atexit
    import ctypes
    import json
    import socket
    import subprocess
    import sys
    import time

    _STATE = {"blocked": 0}
    USER32_HARMLESS = frozenset({
        "SetProcessDPIAware", "SetProcessDpiAwarenessContext", "GetDpiForSystem", "GetSystemMetrics",
        "GetDoubleClickTime", "MapVirtualKeyW", "VkKeyScanW", "GetKeyboardLayout", "IsProcessDPIAware",
        "GetProcessDpiAwarenessContext", "GetThreadDpiAwarenessContext", "SetThreadDpiAwarenessContext"})
    BLOCK_ALL = frozenset({"oleacc", "uiautomationcore", "dwmapi"})
    BLOCK_SOME = {
        "ole32": frozenset({"CoCreateInstance", "CoCreateInstanceEx", "CoGetClassObject"}),
        "shell32": frozenset({"ShellExecuteW", "ShellExecuteA", "ShellExecuteExW", "ShellExecuteExA"}),
        "gdi32": frozenset({"BitBlt", "StretchBlt", "GetPixel", "GetDIBits"}),
    }

    def _write(entry: dict) -> None:
        entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "pid": os.getpid(), **entry}
        with open(_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def _stop(what: str) -> None:
        """Not carried out; written down; the process ends now."""
        _STATE["blocked"] += 1
        _write({"event": "BLOCKED_AND_STOPPED", "what": what})
        os._exit(97)

    def _library(handle) -> str:
        name = os.path.basename(str(getattr(handle, "_name", "") or "")).lower()
        return name[:-4] if name.endswith(".dll") else name

    def _blocked(library: str, name: str) -> bool:
        if library == "user32":
            return name not in USER32_HARMLESS
        if library in BLOCK_ALL:
            return True
        return name in BLOCK_SOME.get(library, ())

    _real_getitem = ctypes.CDLL.__getitem__

    def _guarded_getitem(self, name):
        library = _library(self)
        if isinstance(name, str) and _blocked(library, name):
            def refused(*_a, **_k):
                _stop(f"{library}.{name}")
            refused.__name__ = f"refused_{library}_{name}"
            return refused
        return _real_getitem(self, name)

    ctypes.CDLL.__getitem__ = _guarded_getitem

    # -- network (the harness puts its own wire here for the length of the cases)
    def _no_connect(self, *_a, **_k):
        _stop("socket.connect")

    socket.socket.connect = _no_connect
    socket.socket.connect_ex = _no_connect

    # -- programs: only the script's own `git` bookkeeping may start.
    # Python's own `platform` module asks Windows for its version by running `ver` the first
    # time it is used, and keeps the answer. It is asked HERE, once, before the guard is in
    # place and before any module of the project is imported - so the guard itself needs no
    # exception for it (the first dry run of the preflight stopped on exactly that).
    import platform

    platform.uname()
    _RealPopen = subprocess.Popen

    class GuardedPopen(_RealPopen):
        def __init__(self, args=None, *a, **k):
            first = args[0] if isinstance(args, (list, tuple)) and args else args
            program = os.path.basename(str(first or "")).lower()
            if program not in ("git", "git.exe"):
                _stop(f"process:{program or '?'}")
            super().__init__(args, *a, **k)

    subprocess.Popen = GuardedPopen
    for _name in ("startfile", "system"):
        if hasattr(os, _name):
            setattr(os, _name, lambda *_a, _n=_name, **_k: _stop(f"os.{_n}"))
    try:
        import webbrowser

        webbrowser.open = lambda *_a, **_k: _stop("webbrowser.open")
    except Exception:  # noqa: BLE001
        pass
    try:
        from PIL import ImageGrab

        ImageGrab.grab = lambda *_a, **_k: _stop("PIL.ImageGrab.grab")
        ImageGrab.grabclipboard = lambda *_a, **_k: _stop("PIL.ImageGrab.grabclipboard")
        _grab = "guarded"
    except Exception as exc:  # noqa: BLE001
        _grab = f"not importable ({type(exc).__name__})"

    _write({"event": "GUARD_INSTALLED", "argv": list(getattr(sys, "argv", []))[1:],
            "executable": os.path.basename(sys.executable),
            "before_project_import": not any(m == "app" or m.startswith("app.") or m.startswith("tests.") for m in sys.modules),
            "user32": "every function except " + ", ".join(sorted(USER32_HARMLESS)),
            "also": sorted(BLOCK_ALL) + [f"{k}: {', '.join(sorted(v))}" for k, v in BLOCK_SOME.items()]
            + ["socket.connect", "process start other than git", "os.startfile", "os.system", "webbrowser.open",
               f"PIL.ImageGrab: {_grab}"]})
    atexit.register(lambda: _write({"event": "PROCESS_ENDED_NORMALLY", "blocked": _STATE["blocked"]}))
