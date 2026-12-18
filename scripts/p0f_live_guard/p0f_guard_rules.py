"""The decisions of the P0f live-operation guard, as pure functions (prepared 2026-12-02).

sitecustomize.py in this folder installs the guard at interpreter start and asks these
functions about every call that could send input or change a window. They take what they need
to know as plain values or reader functions, so every rule is tested offline without Windows
(tests/unit/test_p0f_live_operation.py). Nothing here imports the project.

The rule for input: an input-capable call goes through only when EVERY window it could land in
belongs to a process the session has named in its targets file at that moment - normally only
the test's own Notepad; for the one click that opens the upload dialog, also the test's own
isolated Chrome. No targets file, an unreadable one, or a window that cannot be placed: refused.
"""

from __future__ import annotations

import json
import ntpath
from typing import Callable, Optional

# Messages that only read.
WM_GETTEXT, WM_GETTEXTLENGTH = 0x000D, 0x000E
READ_MESSAGES = frozenset({WM_GETTEXT, WM_GETTEXTLENGTH})
WM_CLOSE = 0x0010
# Messages that change something: only into a target process's window.
CHANGE_MESSAGES = frozenset({0x000C,      # WM_SETTEXT
                             0x00B9,      # EM_SETMODIFY
                             0x00B1,      # EM_SETSEL
                             0x00C2,      # EM_REPLACESEL
                             0x00F5,      # BM_CLICK
                             0x0100, 0x0101, 0x0102,      # WM_KEYDOWN / WM_KEYUP / WM_CHAR
                             WM_CLOSE})
MESSAGE_FUNCS = frozenset({"SendMessageW", "PostMessageW", "SendMessageTimeoutW", "SendNotifyMessageW"})
# Functions whose first argument is the window they act on.
WINDOW_FUNCS = frozenset({"SetForegroundWindow", "BringWindowToTop", "ShowWindow", "SetFocus", "SetActiveWindow",
                          "SetWindowPos", "MoveWindow", "EnableWindow"})
# Functions that send input wherever the system routes it: the window in front AND under the cursor
# (mouse_event is how the project's mouse driver clicks, tagged as its own).
INPUT_FUNCS = frozenset({"SendInput", "mouse_event"})
# Keyboard input goes to the window in front.
KEY_FUNCS = frozenset({"keybd_event"})
POINT_FUNCS = frozenset({"SetCursorPos"})
# Never, whatever the targets: input that cannot be tagged, hooks that act, window destruction.
NEVER = frozenset({"DestroyWindow", "CloseWindow", "SetWindowTextW",
                   "SetWindowLongW", "SetWindowLongPtrW", "BlockInput", "SetWindowsHookExW", "ExitWindowsEx",
                   "SetClipboardData", "EmptyClipboard", "OpenClipboard", "LockWorkStation", "SwitchDesktop",
                   # The DPI setters change this process's state; the guard sets the mode itself at
                   # start and answers shcore.SetProcessDpiAwareness (dpi_answer) - 2026-12-02.
                   "SetProcessDPIAware", "SetProcessDpiAwarenessContext", "SetThreadDpiAwarenessContext"})


def load_targets(path: str) -> Optional[dict]:
    """{"input_pids": [...], "close_handles": [...]} as the session wrote it; None when there
    is no readable targets file (then nothing input-capable goes through)."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:  # noqa: BLE001 - not readable: no targets
        return None
    if not isinstance(data, dict):
        return None
    try:
        return {"input_pids": {int(p) for p in data.get("input_pids") or [] if int(p) > 0},
                "close_handles": {str(int(h)) for h in data.get("close_handles") or [] if int(h) > 0}}
    except (TypeError, ValueError):
        return None


def _as_int(value) -> int:
    value = getattr(value, "value", value)
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def decide(name: str, args: tuple, targets: Optional[dict], *, pid_of_root: Callable[[int], int],
           foreground_pid: Callable[[], int], cursor_pid: Callable[[], int],
           pid_at: Callable[[int, int], int]) -> str:
    """"" when this call may go through; otherwise why not. `pid_of_root(hwnd)`: the process of
    the top-level window that holds hwnd (0 when not known). Only called for user32 functions
    that can send input or change a window; reads never reach here."""
    if name in NEVER:
        return "never"
    if targets is None:
        return "no_targets"
    pids = targets["input_pids"]
    if name in MESSAGE_FUNCS:
        hwnd = _as_int(args[0]) if args else 0
        msg = _as_int(args[1]) if len(args) > 1 else -1
        if msg in READ_MESSAGES:
            return ""
        if msg == WM_CLOSE and str(hwnd) in targets["close_handles"]:
            return ""
        if msg not in CHANGE_MESSAGES:
            return f"message_not_allowed:{msg}"
        return "" if hwnd and pid_of_root(hwnd) in pids else "message_outside_the_targets"
    if name in WINDOW_FUNCS:
        hwnd = _as_int(args[0]) if args else 0
        return "" if hwnd and pid_of_root(hwnd) in pids else "window_outside_the_targets"
    if name in INPUT_FUNCS:
        if not pids:
            return "no_input_target"
        if foreground_pid() not in pids:
            return "foreground_outside_the_targets"
        if cursor_pid() not in pids:
            return "cursor_outside_the_targets"
        return ""
    if name in KEY_FUNCS:
        if not pids:
            return "no_input_target"
        return "" if foreground_pid() in pids else "foreground_outside_the_targets"
    if name in POINT_FUNCS:
        if len(args) < 2:
            return "point_unknown"
        return "" if pid_at(_as_int(args[0]), _as_int(args[1])) in pids else "point_outside_the_targets"
    if name == "AttachThreadInput":
        return "" if pids else "no_input_target"
    return "not_on_the_list"


def program_allowed(args, allowed_programs: list[str], run_dir: str) -> str:
    """"" when this program start is one of the session's own; otherwise why not. Notepad is
    started with a file of the run folder; Chrome only from an approved install with a profile
    inside the run folder (the isolated launcher's own checks run before this)."""
    if not isinstance(args, (list, tuple)) or not args:
        return "program_not_a_list"
    first = ntpath.normcase(ntpath.normpath(str(args[0])))
    allowed = {ntpath.normcase(ntpath.normpath(p)) for p in allowed_programs if p}
    if first not in allowed:
        return "program_not_allowed"
    run = ntpath.normcase(ntpath.normpath(run_dir)).rstrip("\\") + "\\"
    if ntpath.basename(first) == "chrome.exe":
        profiles = [a for a in args[1:] if str(a).startswith("--user-data-dir=")]
        if len(profiles) != 1:
            return "chrome_without_one_profile"
        folder = ntpath.normcase(ntpath.normpath(str(profiles[0]).split("=", 1)[1]))
        return "" if folder.startswith(run) else "chrome_profile_outside_the_run"
    if ntpath.basename(first) == "notepad.exe":
        files = [ntpath.normcase(ntpath.normpath(str(a))) for a in args[1:]]
        return "" if len(files) == 1 and files[0].startswith(run) else "notepad_file_outside_the_run"
    return "program_not_allowed"


def loopback(address) -> bool:
    host = address[0] if isinstance(address, tuple) and address else address
    return str(host).strip("[]").lower() in ("127.0.0.1", "::1", "localhost")


# ---------------------------------------------------------------------------------------------
# The one UI Automation read the live session needs (repair, 2026-12-02)
# ---------------------------------------------------------------------------------------------
# Typing into the test Notepad goes through app/safety/credential_guard.focused_is_password: it
# asks UI Automation whether the focused field is a password field (IsPassword, 30019) and
# refuses to type when it is. The first live run (11:10) stopped there: the guard refused to
# import comtypes at all. The check must stay on, so the guard now lets exactly that read
# through and nothing else:
#   * comtypes may be imported (live mode, only when the launcher asks for it);
#   * of ole32 / oleaut32 only what comtypes needs to load and to convert values, never anything
#     that creates objects other than the UI Automation object, opens running objects, registers
#     anything or invokes by name;
#   * the only COM object that may be created is CUIAutomation, as IUIAutomation, on this
#     computer; it is handed back wrapped (p0f_uia_readonly): the wrapper offers ONE method,
#     GetFocusedElement - only while the window in front belongs to a target process, and the
#     element it returns must belong to one too - and the element offers ONE property,
#     IsPassword. Anything else stops the process.

CLSID_CUIAUTOMATION = "{FF48DBA4-60EF-4201-AA87-54103EEF594E}"
CLSID_CUIAUTOMATION8 = "{E22AD333-B25F-460C-83D0-0581107395C9}"
UIA_CLSIDS = frozenset({CLSID_CUIAUTOMATION, CLSID_CUIAUTOMATION8})
IID_IUIAUTOMATION = "{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}"
UIA_ISPASSWORD = 30019
UIA_PROCESSID = 30002
UIA_PROPERTIES_ALLOWED = frozenset({UIA_ISPASSWORD})
UIA_WRAPPER_MODULE = "UIAutomationClient"

# What comtypes looks up while it is imported and while it converts a VARIANT (measured on
# comtypes 1.4.16 with a logging lookup; no COM object created).
OLE32_ALLOWED = frozenset({"CoInitialize", "CoInitializeEx", "CoUninitialize", "CoTaskMemFree", "StringFromCLSID",
                           "CLSIDFromString", "ProgIDFromCLSID", "CLSIDFromProgID", "CoCreateGuid"})
OLEAUT32_ALLOWED = frozenset({"SysFreeString", "SysAllocStringLen", "VariantClear", "VariantCopy", "VariantCopyInd",
                              "VariantChangeType", "GetErrorInfo", "SafeArrayAccessData", "SafeArrayUnaccessData",
                              "SafeArrayCreateVectorEx", "SafeArrayCreateEx", "SafeArrayCreate",
                              "SafeArrayCreateVector", "SafeArrayGetVartype", "SafeArrayGetElement",
                              "SafeArrayDestroy", "SafeArrayDestroyData", "SafeArrayGetDim", "SafeArrayGetLBound",
                              "SafeArrayGetUBound", "SafeArrayLock", "SafeArrayPtrOfIndex", "SafeArrayUnlock",
                              "SafeArrayGetIID", "SafeArrayDestroyDescriptor"})
# Looked up by comtypes at import; any call of them stops the process.
OLE_NEVER_CALLED = frozenset({"CoGetClassObject", "CoCreateInstanceEx", "CoGetObject", "RegisterActiveObject",
                              "RevokeActiveObject", "GetActiveObject", "CreateErrorInfo", "SetErrorInfo",
                              "GetRecordInfoFromTypeInfo", "GetRecordInfoFromGuids", "LoadRegTypeLib",
                              "LoadTypeLibEx", "LoadTypeLib", "UnRegisterTypeLib", "RegisterTypeLib",
                              "CreateTypeLib2", "QueryPathOfRegTypeLib", "DispGetIDsOfNames", "DispInvoke",
                              "CoAddRefServerProcess", "CoReleaseServerProcess", "CoWaitForMultipleHandles"})


def com_verdict(library: str, name: str) -> str:
    """allow | clsid (ole32.CoCreateInstance: decided by the class asked for) | refuse - for the
    COM libraries, while the one UI Automation read is enabled."""
    if library == "ole32":
        if name == "CoCreateInstance":
            return "clsid"
        return "allow" if name in OLE32_ALLOWED else "refuse"
    if library == "oleaut32":
        return "allow" if name in OLEAUT32_ALLOWED else "refuse"
    if library == "python dll":
        return "allow"            # the interpreter's own C API (comtypes asks for one helper)
    return "refuse"


def guid_text(value) -> str:
    """The GUID a byref(GUID) / GUID / string stands for, upper case with braces; "" if none."""
    value = getattr(value, "_obj", value)
    try:
        text = str(value).strip()
    except Exception:  # noqa: BLE001
        return ""
    if not text.startswith("{"):
        text = "{" + text + "}"
    return text.upper() if len(text) == 38 else ""


def clsid_allowed(value) -> bool:
    return guid_text(value) in UIA_CLSIDS


def uia_focus_allowed(foreground_pid: int, element_pid: int, targets: Optional[dict]) -> str:
    """"" when the focused element may be read: the window in front AND the element both belong to
    a process the session has named as an input target at this moment."""
    if targets is None:
        return "no_targets"
    pids = targets["input_pids"]
    if not pids:
        return "no_input_target"
    if int(foreground_pid or 0) not in pids:
        return "uia_foreground_outside_the_targets"
    if int(element_pid or 0) not in pids:
        return "uia_element_outside_the_targets"
    return ""


# ---------------------------------------------------------------------------------------------
# Cleanup mode (repair, 2026-12-02): the separate process that closes what the session left
# ---------------------------------------------------------------------------------------------
# It may only ask windows to close, as their own close button does (WM_CLOSE), and tell the test
# Notepad that its text need not be saved (EM_SETMODIFY). Never input, focus, a window move, a
# process start or end. And a window is closed only when its process is Chrome or Notepad that
# was started after this run began - an owner's program started earlier can never be a target,
# whatever the supervisor wrote.
WM_GETTEXT_ONLY = READ_MESSAGES
EM_SETMODIFY = 0x00B9
CLEANUP_PROGRAMS = frozenset({"chrome.exe", "notepad.exe"})


def cleanup_target_ok(image: str, created: float, run_started: float) -> str:
    """"" when a process may be a cleanup target at all."""
    if ntpath.basename(str(image or "")).lower() not in CLEANUP_PROGRAMS:
        return "not_chrome_or_notepad"
    if not run_started or not created:
        return "start_time_unknown"
    if float(created) < float(run_started):
        return "started_before_this_run"
    return ""


def decide_cleanup(name: str, args: tuple, targets: Optional[dict], *, pid_of_root: Callable[[int], int],
                   process_of: Callable[[int], tuple], run_started: float) -> str:
    """"" when the cleanup process may make this user32 call. `process_of(pid)` -> (image, created)."""
    if targets is None:
        return "no_targets"
    if name not in MESSAGE_FUNCS:
        return "cleanup_only_closes"
    hwnd = _as_int(args[0]) if args else 0
    msg = _as_int(args[1]) if len(args) > 1 else -1
    if msg in READ_MESSAGES:
        return ""
    if msg == WM_CLOSE:
        if str(hwnd) not in targets["close_handles"]:
            return "close_not_listed"
        pid = pid_of_root(hwnd) if hwnd else 0
    elif msg == EM_SETMODIFY:
        pid = pid_of_root(hwnd) if hwnd else 0
        if pid not in targets["input_pids"]:
            return "message_outside_the_targets"
    else:
        return f"message_not_allowed:{msg}"
    if not pid:
        return "window_not_placed"
    image, created = process_of(pid)
    return cleanup_target_ok(image, created, run_started)


# ---- the one DPI call (repair, 2026-12-02 after the 13:08 run) --------------------------------
# app/desktop/input_controller.click_screen makes its process per-monitor DPI aware first
# (app/desktop/dpi_scaling.process_dpi_aware -> shcore.SetProcessDpiAwareness(2)), so the point it
# computes and the point the mouse goes to are in the same pixels. That call changes the process's
# state. The guard therefore sets the mode ITSELF, once, at interpreter start - before any project
# code runs and before any window coordinate is read - and answers the project's call without
# carrying it out, as Windows documents for a process already in that mode (E_ACCESSDENIED).
DPI_FUNCTION = "SetProcessDpiAwareness"
PROCESS_PER_MONITOR_DPI_AWARE = 2
E_ACCESSDENIED = -2147024891          # 0x80070005 as a signed HRESULT


def dpi_answer(args: tuple, *, aware: bool, answered_before: int) -> tuple[str, int]:
    """(why not, answer). Only the value 2, only once, only when the guard has already made this
    process per-monitor aware. Never carried out."""
    if answered_before:
        return "dpi_second_call", 0
    if len(args) != 1 or _as_int(args[0]) != PROCESS_PER_MONITOR_DPI_AWARE:
        return "dpi_value_not_allowed", 0
    if not aware:
        return "dpi_not_set_at_start", 0
    return "", E_ACCESSDENIED


def is_read_message(name: str, args: tuple) -> bool:
    """A message function sending WM_GETTEXT / WM_GETTEXTLENGTH: it reads, it is not an input. Counted
    apart from inputs (2026-12-02): counted as input, the session's own reading of the upload dialog's
    file name made the input count change between `before` and `after` of a refused attempt."""
    return name in MESSAGE_FUNCS and len(args) > 1 and _as_int(args[1]) in READ_MESSAGES
