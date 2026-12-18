"""Outer guard for the P0f isolated live-operation test (prepared 2026-12-02, NOT run).

Python imports this file at interpreter start (found through PYTHONPATH), BEFORE the test script
and before any module of the project. Active only when XIAOYAN_P0F_GUARD_LOG names a log file.
Nothing loads it unless this folder is put on PYTHONPATH on purpose.

It is the last line under the project's own P0f rules: if a desktop tool's refusal failed, the
input it would send still does not reach a window that is not the test's own.

  user32      reads pass (counted). Every call that can send input or change a window is
              decided by p0f_guard_rules.decide: it passes only when every window it could land
              in belongs to a process named in the session's targets file AT THAT MOMENT
              (normally only the test Notepad; for the one click that opens the upload dialog,
              also the test's own isolated Chrome): SendInput / mouse_event only with the window
              in front AND the window under the cursor of such a process, keybd_event only with
              the window in front of one. Window destruction, hooks that act, the clipboard: never.
  dwmapi      DwmGetWindowAttribute only.
  kernel32    OpenProcess only for query-limited information (0x1000); never a process start,
              end, memory write or thread change.
  ntdll       NtQueryInformationProcess only (a process's command line, to prove the isolated
              Chrome's profile).
  any other library through ctypes (UI Automation's oleacc, ole32, shell32, gdi32 ...): refused.
  also        network only to this computer (the local test page); program starts only of the
              approved Chrome with a profile inside the run folder and of Notepad with a file of
              the run folder; os.startfile / system / kill / spawn / exec, webbrowser, registry
              writes, PIL.ImageGrab, and the import of UI Automation / input / screen-capture
              libraries: refused.

Mode (XIAOYAN_P0F_GUARD_MODE): dry - every call that reaches Windows is refused (the offline
self-check); live - the rules above; cleanup - the separate process that closes what the session
left (scripts/p0f_live_cleanup.py): reads, WM_CLOSE to a window it listed and EM_SETMODIFY into
the test Notepad, and only into Chrome or Notepad started after this run began
(XIAOYAN_P0F_RUN_STARTED); no input, no focus, no process start or end, no network, no comtypes.
A refused call is NOT carried out: it is written to the log and the whole process ends at once
(exit code 97). Looking a function up, or setting its argument types, is not a call.

The one UI Automation read (repair, 2026-12-02; live mode with XIAOYAN_P0F_UIA_PASSWORD_CHECK=1):
typing into the test Notepad asks UI Automation whether the focused field is a password field.
comtypes may then be imported; of ole32 / oleaut32 only what comtypes needs to load and to
convert values; the only object that may be created is CUIAutomation (checked again at
ole32.CoCreateInstance, by the class asked for), and it comes back wrapped by p0f_uia_readonly:
GetFocusedElement while a target process's window is in front and only for an element of a
target process, and of that element the IsPassword property only. Anything else stops.
"""

import os

_LOG = os.environ.get("XIAOYAN_P0F_GUARD_LOG")
P0F_GUARD = None

if _LOG:
    import atexit
    import ctypes
    import json
    import socket
    import subprocess
    import sys
    import time
    from ctypes import wintypes

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import p0f_guard_rules as rules                                         # noqa: E402

    _MODE = os.environ.get("XIAOYAN_P0F_GUARD_MODE", "dry")
    if _MODE not in ("dry", "live", "cleanup"):
        _MODE = "dry"
    _UIA_READ = _MODE == "live" and os.environ.get("XIAOYAN_P0F_UIA_PASSWORD_CHECK") == "1"
    try:
        _RUN_STARTED = float(os.environ.get("XIAOYAN_P0F_RUN_STARTED") or 0.0)
    except ValueError:
        _RUN_STARTED = 0.0
    _TARGETS = os.environ.get("XIAOYAN_P0F_TARGETS", "")
    _RUN_DIR = os.environ.get("XIAOYAN_P0F_RUN_DIR", "")
    _PROGRAMS = [p for p in os.environ.get("XIAOYAN_P0F_PROGRAMS", "").split(os.pathsep) if p]
    _STATE = {"blocked": 0}
    _COUNTS: dict = {}
    # A REHEARSAL (2026-12-02): with XIAOYAN_P0F_FAKE_STATE, every function the guard lets through
    # is answered by the made-up Windows in p0f_fake_windows.py, never by Windows. Only in live and
    # cleanup modes (the dry self-check reaches nothing anyway).
    _FAKE_STATE = os.environ.get("XIAOYAN_P0F_FAKE_STATE", "") if _MODE in ("live", "cleanup") else ""
    _FAKE = None
    # The one DPI rule: the session's process is made per-monitor DPI aware by the guard itself at
    # start; the project's single shcore.SetProcessDpiAwareness(2) is then answered, not carried out.
    _DPI = {"set_at_start": False, "aware": False, "how": "", "answered": 0}

    # Reads only. The DPI SETTERS were on this list until 2026-12-02 (13:08 run): they change this
    # process's state and are no longer let through - the guard sets the DPI mode itself, once, at
    # start (below), and answers the project's one shcore.SetProcessDpiAwareness call.
    USER32_HARMLESS = frozenset({
        "GetDpiForSystem", "GetSystemMetrics",
        "IsProcessDPIAware", "GetProcessDpiAwarenessContext", "GetThreadDpiAwarenessContext", "GetDpiForWindow"})
    USER32_READS = frozenset({
        "GetForegroundWindow", "GetAncestor", "EnumWindows", "EnumChildWindows", "GetTopWindow", "GetWindow",
        "IsWindowVisible", "IsIconic", "IsZoomed", "IsWindow", "IsWindowEnabled", "GetClassNameW",
        "GetWindowTextLengthW", "GetWindowTextW", "GetWindowThreadProcessId", "GetWindowLongW",
        "GetWindowLongPtrW", "GetWindowRect", "GetClientRect", "GetLastInputInfo", "WindowFromPoint",
        "ChildWindowFromPoint", "GetCursorPos", "GetDlgItem", "FindWindowExW", "FindWindowW", "GetParent",
        "GetDesktopWindow", "MonitorFromWindow", "GetMonitorInfoW", "ClientToScreen", "ScreenToClient",
        "GetGUIThreadInfo", "GetFocus", "GetActiveWindow", "MapVirtualKeyW", "VkKeyScanW", "GetKeyState",
        "GetAsyncKeyState", "GetKeyboardLayout", "GetDoubleClickTime"})
    DWMAPI_READS = frozenset({"DwmGetWindowAttribute"})
    NTDLL_READS = frozenset({"NtQueryInformationProcess"})
    KERNEL32_NEVER = frozenset({
        "TerminateProcess", "CreateProcessW", "CreateProcessA", "WinExec", "WriteProcessMemory", "ReadProcessMemory",
        "VirtualAllocEx", "VirtualProtectEx", "CreateRemoteThread", "CreateRemoteThreadEx", "DebugActiveProcess",
        "SuspendThread", "ResumeThread", "TerminateThread", "GenerateConsoleCtrlEvent", "OpenThread",
        "SetThreadContext", "QueueUserAPC", "DuplicateHandle"})
    QUERY_LIMITED = 0x1000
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

    # The guard's own readers: private handles, exact signatures, taken before anything is patched.
    _u = ctypes.WinDLL("user32")
    _u.GetForegroundWindow.restype = wintypes.HWND
    _u.GetAncestor.argtypes, _u.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
    _u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _u.GetWindowThreadProcessId.restype = wintypes.DWORD
    _u.WindowFromPoint.argtypes, _u.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
    _u.GetCursorPos.argtypes, _u.GetCursorPos.restype = [ctypes.POINTER(wintypes.POINT)], wintypes.BOOL
    _GA_ROOT = 2
    # Its own process reader (cleanup mode: is a window's process Chrome or Notepad started after
    # this run began?), also set up before anything is patched.
    _k = ctypes.WinDLL("kernel32")
    _k.OpenProcess.argtypes, _k.OpenProcess.restype = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE
    _k.CloseHandle.argtypes, _k.CloseHandle.restype = [wintypes.HANDLE], wintypes.BOOL
    _k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                              ctypes.POINTER(wintypes.DWORD)]
    _k.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    _k.GetProcessTimes.restype = wintypes.BOOL

    def _process_of(pid: int) -> tuple:
        """(image path, creation time as epoch seconds) - ("", 0.0) when it cannot be read."""
        h = _k.OpenProcess(0x1000, False, int(pid))
        if not h:
            return "", 0.0
        try:
            size = wintypes.DWORD(1024)
            buf = ctypes.create_unicode_buffer(1024)
            image = buf.value if _k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else ""
            times = [wintypes.FILETIME() for _ in range(4)]
            if not _k.GetProcessTimes(h, *[ctypes.byref(x) for x in times]):
                return image, 0.0
            ticks = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
            return image, ticks / 1e7 - 11644473600.0
        finally:
            _k.CloseHandle(h)

    def _pid_of_root(hwnd) -> int:
        try:
            root = _u.GetAncestor(int(hwnd), _GA_ROOT) or int(hwnd)
            pid = wintypes.DWORD(0)
            _u.GetWindowThreadProcessId(root, ctypes.byref(pid))
            return int(pid.value)
        except Exception:  # noqa: BLE001 - not placed: no process, never a match
            return 0

    def _foreground_pid() -> int:
        h = _u.GetForegroundWindow()
        return _pid_of_root(h) if h else 0

    def _pid_at(x: int, y: int) -> int:
        h = _u.WindowFromPoint(wintypes.POINT(int(x), int(y)))
        return _pid_of_root(h) if h else 0

    def _cursor_pid() -> int:
        pt = wintypes.POINT()
        if not _u.GetCursorPos(ctypes.byref(pt)):
            return 0
        return _pid_at(pt.x, pt.y)

    if _FAKE_STATE:
        # The rehearsal: the guard's own readers ask the made-up Windows too.
        import p0f_fake_windows as fake_windows                                  # noqa: E402

        _FAKE = fake_windows.FakeWindows(_FAKE_STATE, stop=_stop, role=_MODE)
        _process_of = _FAKE.process_of
        _pid_of_root = _FAKE.pid_of_root
        _foreground_pid = _FAKE.foreground_pid
        _pid_at = _FAKE.pid_at
        _cursor_pid = _FAKE.cursor_pid

    if _MODE == "live":
        # The DPI mode, set ONCE, here: before any project module runs and before this process
        # reads a single window coordinate, so every rectangle it reads and every point it clicks
        # are in the same (physical) pixels. It changes this process only - not Chrome, not any
        # window of the owner. Per-monitor v2 (-4), else per-monitor (-3) on older Windows 10.
        if _FAKE is not None:
            _DPI["set_at_start"] = bool(_FAKE.call("user32", "SetProcessDpiAwarenessContext", (-4,), None))
            _DPI["aware"] = _FAKE.call("user32", "GetAwarenessFromDpiAwarenessContext",
                                       (_FAKE.call("user32", "GetThreadDpiAwarenessContext", (), None),), None) == 2
        else:
            try:
                _u.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
                _u.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
                _u.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
                _u.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
                _u.GetAwarenessFromDpiAwarenessContext.restype = ctypes.c_int
                _DPI["set_at_start"] = bool(_u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
                                            or _u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-3)))
                _DPI["aware"] = _u.GetAwarenessFromDpiAwarenessContext(_u.GetThreadDpiAwarenessContext()) == 2
            except Exception:  # noqa: BLE001 - not set: the project's call is then refused, never carried out
                _DPI["aware"] = False
        _DPI["how"] = "per_monitor_at_start" if _DPI["aware"] else "not_set"

    def _library(handle) -> str:
        name = os.path.basename(str(getattr(handle, "_name", "") or "")).lower()
        return name[:-4] if name.endswith(".dll") else name

    def _verdict(library: str, name: str) -> str:
        """allow | count | decide | check_access | refuse"""
        if library == "user32":
            if name in USER32_HARMLESS:
                return "allow"
            if _MODE == "dry":
                return "refuse"
            if name in USER32_READS:
                return "count"
            return "cleanup" if _MODE == "cleanup" else "decide"
        if library == "dwmapi":
            return "count" if (_MODE != "dry" and name in DWMAPI_READS) else "refuse"
        if library == "ntdll":
            return "count" if (_MODE != "dry" and name in NTDLL_READS) else "refuse"
        if _UIA_READ and library in ("ole32", "oleaut32", "python dll"):
            verdict = rules.com_verdict(library, name)
            return {"allow": "count", "clsid": "clsid"}.get(verdict, "refuse")
        if library == "kernel32":
            if name in KERNEL32_NEVER:
                return "refuse"
            if name == "OpenProcess":
                return "refuse" if _MODE == "dry" else "check_access"
            return "allow"
        if library == "shcore" and name == rules.DPI_FUNCTION and _MODE == "live":
            return "dpi_once"
        return "allow" if library in PLAIN_LIBRARIES else "refuse"

    class _Through:
        """A function let through: counted; OpenProcess only for limited queries; an
        input-capable user32 function only when the rules say so at the moment of the call."""

        def __init__(self, real, library: str, name: str, how: str):
            object.__setattr__(self, "_real", real)
            object.__setattr__(self, "_library_name", library)
            object.__setattr__(self, "_name", name)
            object.__setattr__(self, "_how", how)

        def __call__(self, *args):
            label = f"{self._library_name}.{self._name}"
            if self._how == "check_access":
                wanted = args[0] if args else None
                wanted = getattr(wanted, "value", wanted)
                if wanted != QUERY_LIMITED:
                    _stop(f"{label}(access={wanted!r})")
            elif self._how == "decide":
                why = rules.decide(self._name, args, rules.load_targets(_TARGETS), pid_of_root=_pid_of_root,
                                   foreground_pid=_foreground_pid, cursor_pid=_cursor_pid, pid_at=_pid_at)
                if why:
                    _stop(f"{label}:{why}")
                label = ("read:" if rules.is_read_message(self._name, args) else "input:") + label
            elif self._how == "cleanup":
                why = rules.decide_cleanup(self._name, args, rules.load_targets(_TARGETS), pid_of_root=_pid_of_root,
                                           process_of=_process_of, run_started=_RUN_STARTED)
                if why:
                    _stop(f"{label}:{why}")
                label = "cleanup:" + label
            elif self._how == "clsid":
                first = args[0] if args else None
                if not rules.clsid_allowed(first):
                    _stop(f"{label}:class_not_allowed:{rules.guid_text(first) or '?'}")
                label = "uia:" + label
            elif self._how == "dpi_once":
                # Answered, never carried out: the process is already in the mode it asks for.
                why, answer = rules.dpi_answer(args, aware=_DPI["aware"], answered_before=_DPI["answered"])
                if why:
                    _stop(f"{label}:{why}")
                _DPI["answered"] += 1
                _COUNTS["dpi:" + label] = _COUNTS.get("dpi:" + label, 0) + 1
                return answer
            if self._how != "allow":
                _COUNTS[label] = _COUNTS.get(label, 0) + 1
            return self._carry_out(args)

        def _carry_out(self, args):
            return self._real(*args)

        def __setattr__(self, name, value):
            setattr(self._real, name, value)

        def __getattr__(self, name):
            return getattr(self._real, name)

    class _Rehearsed(_Through):
        """In a rehearsal: the same checks, then the made-up Windows answers. A function it has not
        modelled ends the rehearsal - nothing passes unlooked-at."""

        def __init__(self, library: str, name: str, how: str):
            super().__init__(None, library, name, how)
            object.__setattr__(self, "_attrs", {"restype": ctypes.c_int, "argtypes": None, "errcheck": None})

        def _carry_out(self, args):
            try:
                result = _FAKE.call(self._library_name, self._name, args, self)
            except fake_windows.Unmodelled as gap:
                _stop(f"unmodelled:{gap}")
            check = self._attrs.get("errcheck")
            return check(result, self, args) if check else result

        def __setattr__(self, name, value):
            self._attrs[name] = value
            if name == "restype":
                self._attrs["_restype_set"] = True

        def __getattr__(self, name):
            attrs = object.__getattribute__(self, "_attrs")
            if name in attrs:
                return attrs[name]
            raise AttributeError(name)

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
        if _FAKE is not None:
            if not fake_windows.exported(library, name):
                raise AttributeError(f"function '{name}' not found")
            return _Rehearsed(library, name, verdict)
        real = _real_getitem(self, name)
        if verdict == "allow":
            return real
        return _Through(real, library, name, verdict)

    ctypes.CDLL.__getitem__ = _guarded_getitem

    # -- network: this computer only
    _real_connect = socket.socket.connect
    _real_connect_ex = socket.socket.connect_ex

    def _connect(self, address):
        if _MODE != "live" or not rules.loopback(address):
            _stop("socket.connect")
        return _real_connect(self, address)

    def _connect_ex(self, address):
        if _MODE != "live" or not rules.loopback(address):
            _stop("socket.connect_ex")
        return _real_connect_ex(self, address)

    socket.socket.connect = _connect
    socket.socket.connect_ex = _connect_ex

    import platform

    platform._syscmd_ver = lambda *_a, **_k: ("", "", "")

    _RealPopen = subprocess.Popen

    class GuardedPopen(_RealPopen):
        def __init__(self, args=None, *a, **k):
            why = "dry" if _MODE != "live" else rules.program_allowed(args, _PROGRAMS, _RUN_DIR)
            if why:
                first = args[0] if isinstance(args, (list, tuple)) and args else args
                _stop(f"process:{os.path.basename(str(first or '')).lower() or '?'}:{why}")
            _COUNTS["process_started"] = _COUNTS.get("process_started", 0) + 1
            super().__init__(args, *a, **k)

        # Ending a program goes through _winapi.TerminateProcess, which ctypes never sees: refused
        # here (2026-12-02). Nothing in the session ends a program; cleanup only asks windows to close.
        def kill(self):
            _stop("process:end_requested")

        def terminate(self):
            _stop("process:end_requested")

        def send_signal(self, _sig):
            _stop("process:signal_requested")

    def _rehearsed_popen(args=None, *a, **k):
        why = "dry" if _MODE != "live" else rules.program_allowed(args, _PROGRAMS, _RUN_DIR)
        if why:
            first = args[0] if isinstance(args, (list, tuple)) and args else args
            _stop(f"process:{os.path.basename(str(first or '')).lower() or '?'}:{why}")
        _COUNTS["process_started"] = _COUNTS.get("process_started", 0) + 1
        return _FAKE.start_process(list(args))

    subprocess.Popen = _rehearsed_popen if _FAKE is not None else GuardedPopen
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

    _NEVER = tuple(n for n in NEVER_IMPORT if not (_UIA_READ and n == "comtypes"))

    class _NeverImported:
        def find_spec(self, fullname, path=None, target=None):
            if fullname.split(".")[0] in _NEVER:
                _stop(f"import:{fullname.split('.')[0]}")
            return None

    sys.meta_path.insert(0, _NeverImported())

    if _UIA_READ:
        import importlib.machinery

        import p0f_uia_readonly as uia_readonly                                  # noqa: E402

        def _uia_targets():
            return rules.load_targets(_TARGETS)

        class _ReducedAfterImport:
            """Loader of comtypes / comtypes.client: runs the module, then reduces it at once."""

            def __init__(self, loader, fullname):
                self._loader, self._fullname = loader, fullname

            def create_module(self, spec):
                return self._loader.create_module(spec)

            def exec_module(self, module):
                self._loader.exec_module(module)
                comtypes_mod = module if self._fullname == "comtypes" else sys.modules.get("comtypes")
                client = module if self._fullname == "comtypes.client" else None
                uia_readonly.restrict_comtypes(comtypes_mod, client, stop=_stop, targets=_uia_targets,
                                               foreground_pid=_foreground_pid)
                _COUNTS["uia:reduced:" + self._fullname] = 1

        class _ReduceComtypes:
            def find_spec(self, fullname, path=None, target=None):
                if fullname not in ("comtypes", "comtypes.client"):
                    return None
                spec = importlib.machinery.PathFinder.find_spec(fullname, path)
                if spec is None or spec.loader is None:
                    return spec
                spec.loader = _ReducedAfterImport(spec.loader, fullname)
                return spec

        sys.meta_path.insert(1, _ReduceComtypes())
    try:
        from PIL import ImageGrab

        ImageGrab.grab = lambda *_a, **_k: _stop("PIL.ImageGrab.grab")
        ImageGrab.grabclipboard = lambda *_a, **_k: _stop("PIL.ImageGrab.grabclipboard")
        _grab = "guarded"
    except Exception as exc:  # noqa: BLE001
        _grab = f"not importable ({type(exc).__name__})"

    P0F_GUARD = {"mode": _MODE, "log": _LOG, "counts": _COUNTS, "targets_file": _TARGETS, "uia_read": _UIA_READ,
                 "run_started": _RUN_STARTED, "rehearsal": _FAKE is not None, "dpi": dict(_DPI)}
    _write({"event": "GUARD_INSTALLED", "mode": _MODE, "argv": list(getattr(sys, "argv", []))[1:],
            "executable": os.path.basename(sys.executable),
            "before_project_import": not any(m == "app" or m.startswith("app.") or m.startswith("tests.")
                                             for m in sys.modules),
            "input_rule": ("cleanup: WM_CLOSE to listed windows, EM_SETMODIFY into the test Notepad, only Chrome or "
                           "Notepad started after the run began" if _MODE == "cleanup" else
                           "only into processes named in the targets file at the moment of the call"),
            "uia_read": "IsPassword of the focused element of a target process only" if _UIA_READ else "none",
            "rehearsal": _FAKE is not None, "dpi": dict(_DPI),
            "refused": ["window destruction / clipboard / hooks / BlockInput",
                        "every other library through ctypes (" + ("ole32/oleaut32 beyond what comtypes needs"
                                                                    if _UIA_READ else "UI Automation included") + ")",
                        "network except 127.0.0.1", "program starts except the approved Chrome and Notepad",
                        "os.startfile / system / kill / spawn / exec", "webbrowser.open", "registry writes",
                        f"PIL.ImageGrab: {_grab}", "import of: " + ", ".join(_NEVER)]})
    atexit.register(lambda: _write({"event": "PROCESS_ENDED_NORMALLY", "blocked": _STATE["blocked"],
                                    "let_through": dict(_COUNTS)}))
