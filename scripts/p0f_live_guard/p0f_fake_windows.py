"""A made-up Windows for REHEARSING the P0f live session offline (2026-12-02).

The outer guard (sitecustomize.py) uses this when XIAOYAN_P0F_FAKE_STATE names a state file.
Then every function a ctypes library would give the session - user32, kernel32, ntdll, dwmapi,
shcore - is answered HERE instead of by Windows, after the guard has decided about it exactly as
it does in a live run (the same verdicts, the same input rules, the same refusals that end the
process). Program starts make a made-up process; nothing real is started, focused, clicked,
typed or closed. The project's own code - the session, the World, the desktop worker, P0f's
checks, the input gate - runs unchanged against it.

Why: the first two live runs stopped on calls nobody had tried offline (the comtypes import, then
shcore.SetProcessDpiAwareness), because the dry self-check refuses EVERY call and so never gets
past the first one. A rehearsal walks the whole path: every call the path makes must be either
answered by this model or refused by the guard, so a gap shows up here, offline.

What is modelled is listed in `HANDLERS`. A function the path calls that is NOT listed ends the
rehearsal (`unmodelled:<library>.<name>`): the inventory cannot pass a call it has not looked at.

The world is kept in a JSON file so the separate cleanup supervisor (another process) sees the
windows the session left. Every call is written to `calls` (library, name, a short argument
summary) - that list is the rehearsal's call inventory.

Faithfulness, kept on purpose:
  * a click opens the upload dialog only where Windows would deliver it: the left button goes up
    with the pointer over the test page and that page's window in front;
  * the dialog is a real-shaped common file dialog: #32770 of the browser's process, owned by
    the browser's window, the file name in ComboBoxEx32 (1148) > ComboBox > Edit;
  * shcore.SetProcessDpiAwareness answers E_ACCESSDENIED once the process is already aware, as
    Windows documents;
  * WM_SETTEXT changes the text, so a path that reached the dialog would be seen there;
  * (after the 15:41 run) the made-up Chrome draws the test page in a render window inside its
    window, and the page talks to the session's real 127.0.0.1 server over real HTTP with the same
    secret and Origin a live page has: it says it is ready only after its load time, reports the
    pointer when the mouse driver's move event reaches it, and a press and release on its button
    activate the file input. Scenarios: slow_page, never_ready, foreign_signal (another page claims
    to be ready), pointer_unseen, window_moved (after the pointer was seen), button_moved (between
    the pointer check and the press), click_lost, dialog_not_shown, dialog_elsewhere (a #32770
    owned by the browser window in a process the browser started);
  * Windows destroys the windows a window owns with it, and a browser's helper processes end with
    the browser.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import time
from ctypes import wintypes
from typing import Any, Callable

E_ACCESSDENIED = -2147024891          # 0x80070005 as a signed HRESULT
ERROR_ACCESS_DENIED = 5
GA_PARENT, GA_ROOT, GA_ROOTOWNER = 1, 2, 3
GW_HWNDNEXT, GW_OWNER, GW_CHILD = 2, 4, 5
WM_SETTEXT, WM_GETTEXT, WM_GETTEXTLENGTH, WM_CLOSE = 0x000C, 0x000D, 0x000E, 0x0010
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
PROCESS_QUERY_LIMITED = 0x1000
DPI_PER_MONITOR_V2, DPI_PER_MONITOR = -4, -3
FILE_NAME_COMBO, FILE_NAME_EDIT = 1148, 1152
NOW_FILETIME_OFFSET = 11644473600.0
CHROME_PAGE_TITLE = "p0f-local-test - Google Chrome"
MOUSEEVENTF_MOVE = 0x0001
# The made-up browser window (200, 150, 1400, 950) draws its page in a render window of the page's
# viewport size (1184 x 705 at a pixel ratio of 1), under a tab strip and a toolbar.
PAGE_AREA = (208, 237, 1392, 942)
PAGE_INNER = [1184, 705]
# How long after the start each scenario's page takes to report it is ready (None: never).
PAGE_LOAD_S = {"slow_page": 3.0, "never_ready": None, "foreign_signal": None}


def new_page(url: str, now: float, scenario: str) -> dict:
    """The test page the made-up Chrome shows: its button where tests/integration/p0f_test_page's
    CSS puts it (20vw..80vw, 25vh..75vh)."""
    from urllib.parse import parse_qs, urlsplit

    parts = urlsplit(url)
    iw, ih = PAGE_INNER
    load = PAGE_LOAD_S.get(scenario, 0.8)
    return {"origin": f"{parts.scheme}://{parts.netloc}", "secret": (parse_qs(parts.query).get("s") or [""])[0],
            "load_at": None if load is None else now + load, "loaded": False, "foreign_sent": False,
            "button": [iw * 0.2, ih * 0.25, iw * 0.8, ih * 0.75], "dpr": 1.0, "pressed_on_pick": False}


# Names a library does NOT export, so a lookup fails as it does on Windows (ctypes raises
# AttributeError at the lookup). Checked on this computer: user32 has no GetCurrentThreadId
# (kernel32 has) - app/desktop/drivers/windows_uia.focus's fallback asks user32 for it.
NOT_EXPORTED = frozenset({("user32", "GetCurrentThreadId")})


def exported(library: str, name: str) -> bool:
    return (library, name) not in NOT_EXPORTED


class Unmodelled(Exception):
    """A function the model has not looked at: the rehearsal ends there."""


def _value(x: Any) -> Any:
    """What a ctypes argument holds: byref(...) -> its object's value, c_* -> .value."""
    obj = getattr(x, "_obj", x)
    v = getattr(obj, "value", obj)
    return v


def _int(x: Any) -> int:
    v = _value(x)
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _target(x: Any) -> Any:
    """The object an out-parameter writes into (byref(...), pointer(...) or the object)."""
    if hasattr(x, "_obj"):
        return x._obj
    if hasattr(x, "contents"):
        return x.contents
    return x


def _write_text(buf: Any, text: str, n: int) -> int:
    text = str(text or "")[: max(0, int(n) - 1)]
    target = _target(buf)
    try:
        target.value = text
    except (AttributeError, TypeError):
        ctypes.memmove(ctypes.addressof(target), ctypes.create_unicode_buffer(text), (len(text) + 1) * 2)
    return len(text)


def _filetime(seconds: float, ft: Any) -> None:
    ticks = int((float(seconds) + NOW_FILETIME_OFFSET) * 1e7)
    t = _target(ft)
    t.dwLowDateTime, t.dwHighDateTime = ticks & 0xFFFFFFFF, ticks >> 32


def initial_state(*, now: float | None = None, scenario: str = "normal") -> dict:
    """The owner's desktop before the session: a Claude window in front, two Chrome windows of the
    owner (one minimised), an Edge window, a Notepad of the owner's, the taskbar."""
    now = time.time() if now is None else float(now)
    earlier = now - 86400.0
    procs = {
        "1000": {"image": r"C:\Windows\explorer.exe", "started": earlier, "cmdline": r"C:\Windows\Explorer.EXE",
                 "parent": 900, "alive": True},
        "2000": {"image": r"C:\Program Files\Google\Chrome\Application\chrome.exe", "started": earlier,
                 "cmdline": '"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"', "parent": 1000,
                 "alive": True},
        "2100": {"image": r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "started": earlier,
                 "cmdline": '"C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"', "parent": 1000,
                 "alive": True},
        "3000": {"image": r"C:\Users\owner\AppData\Local\AnthropicClaude\claude.exe", "started": earlier,
                 "cmdline": "claude.exe", "parent": 1000, "alive": True},
        "3100": {"image": r"C:\Windows\System32\notepad.exe", "started": earlier,
                 "cmdline": r"C:\Windows\System32\notepad.exe C:\Users\owner\Documents\owner_notes.txt",
                 "parent": 1000, "alive": True},
    }

    def win(pid, cls, title, rect, *, visible=True, iconic=False, owner=0, parent=0, ctrl=0, text=None):
        return {"pid": pid, "class": cls, "title": title, "rect": list(rect), "visible": visible, "iconic": iconic,
                "owner": owner, "parent": parent, "ctrl": ctrl, "text": title if text is None else text,
                "enabled": True}

    wins = {
        "65800": win(1000, "Shell_TrayWnd", "", (0, 1040, 1920, 1080)),
        "131300": win(3000, "Chrome_WidgetWin_1", "Claude", (0, 0, 900, 1000)),
        "131400": win(2000, "Chrome_WidgetWin_1", "Gmail - Google Chrome", (-1688, 0, -100, 1000)),
        "131500": win(2000, "Chrome_WidgetWin_1", "YouTube - Google Chrome", (100, 100, 1200, 900), iconic=True),
        "131600": win(2100, "Chrome_WidgetWin_1", "新分頁 - 個人 - Microsoft Edge", (300, 50, 1500, 950)),
        "131700": win(3100, "Notepad", "owner_notes.txt - 記事本", (950, 100, 1700, 700)),
    }
    z = ["131300", "131700", "131600", "131400", "131500", "65800"]
    return {"version": 1, "scenario": scenario, "procs": procs, "wins": wins, "z": z, "fg": "131300",
            "cursor": [450, 500], "tick": 1_000_000, "next_pid": 8000, "next_hwnd": 400000, "handles": {},
            "dpi_aware": {}, "calls": [], "events": [], "fault": ""}


class FakeWindows:
    """The model. `stop(what)` ends the process the way the guard does (os._exit(97))."""

    def __init__(self, path: str, *, stop: Callable[[str], None], role: str):
        self.path, self.stop, self.role = path, stop, role
        with open(path, encoding="utf-8") as f:
            self.s = json.load(f)
        self.me = f"{role}:{os.getpid()}"
        self._cb_depth = 0

    # ---- the file ----------------------------------------------------------------------------
    def save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.s, f, ensure_ascii=False, indent=0)
        os.replace(tmp, self.path)

    def event(self, what: str, **facts) -> None:
        self.s["events"].append({"at": round(time.time(), 3), "who": self.me, "what": what, **facts})
        self.save()

    # ---- what the guard's own readers ask ------------------------------------------------------
    def pid_of_root(self, hwnd) -> int:
        h = self._root(str(_int(hwnd)))
        w = self.s["wins"].get(h)
        return int(w["pid"]) if w else 0

    def foreground_pid(self) -> int:
        fg = self.s.get("fg") or ""
        return self.pid_of_root(fg) if fg in self.s["wins"] else 0

    def pid_at(self, x: int, y: int) -> int:
        h = self._window_at(int(x), int(y))
        return self.pid_of_root(h) if h else 0

    def cursor_pid(self) -> int:
        x, y = self.s["cursor"]
        return self.pid_at(x, y)

    def process_of(self, pid: int) -> tuple:
        p = self.s["procs"].get(str(int(pid)))
        if not p or not p.get("alive"):
            return "", 0.0
        return p["image"], float(p["started"])

    # ---- process starts ----------------------------------------------------------------------
    def start_process(self, args: list) -> "FakeProcess":
        args = [str(a) for a in args]
        pid = int(self.s["next_pid"])
        self.s["next_pid"] = pid + 4
        now = time.time()
        self.s["procs"][str(pid)] = {"image": args[0], "started": now, "cmdline": subprocess.list2cmdline(args),
                                     "parent": os.getpid(), "alive": True}
        name = os.path.basename(args[0]).lower()
        if name == "chrome.exe":
            h = self._new_window(pid, "Chrome_WidgetWin_1", CHROME_PAGE_TITLE, (200, 150, 1400, 950), top=True)
            self.s["fg"] = h
            url = next((a for a in args if a.startswith("http://127.0.0.1:")), "")
            if url:
                # The page is drawn in a render window inside the browser window, like Chrome's.
                self._new_window(pid, "Chrome_RenderWidgetHostHWND", "Chrome Legacy Window", PAGE_AREA, parent=h, top=False)
                self.s["wins"][h]["page"] = new_page(url, now, self.s.get("scenario") or "normal")
        elif name == "notepad.exe":
            h = self._new_window(pid, "Notepad", os.path.basename(args[-1]) + " - 記事本", (500, 200, 1200, 800),
                                 top=True)
            self._new_window(pid, "Edit", "", (510, 260, 1190, 790), parent=h, top=False)
            self.s["fg"] = h
        self.event("process_started", pid=pid, program=name)
        return FakeProcess(self, pid, args)

    # ---- windows -----------------------------------------------------------------------------
    def _new_window(self, pid, cls, title, rect, *, owner="", parent="", ctrl=0, top=True, text=None) -> str:
        h = str(int(self.s["next_hwnd"]))
        self.s["next_hwnd"] = int(h) + 0x10
        self.s["wins"][h] = {"pid": int(pid), "class": cls, "title": title, "rect": list(rect), "visible": True,
                             "iconic": False, "owner": int(owner or 0), "parent": int(parent or 0), "ctrl": int(ctrl),
                             "text": title if text is None else text, "enabled": True}
        if not parent:
            if top:
                self.s["z"].insert(0, h)
            else:
                self.s["z"].append(h)
        return h

    def _root(self, h: str) -> str:
        seen = 0
        while h in self.s["wins"] and self.s["wins"][h]["parent"] and seen < 20:
            h, seen = str(self.s["wins"][h]["parent"]), seen + 1
        return h if h in self.s["wins"] else ""

    def _children(self, h: str) -> list[str]:
        return [c for c, w in self.s["wins"].items() if str(w["parent"]) == str(h)]

    def _window_at(self, x: int, y: int) -> str:
        for h in self.s["z"]:
            w = self.s["wins"].get(h)
            if not w or not w["visible"] or w["iconic"]:
                continue
            l, t, r, b = w["rect"]
            if l <= x < r and t <= y < b:
                return h
        return ""

    def _remove(self, h: str) -> None:
        for c in self._children(h):
            self._remove(c)
        # Windows destroys the windows a window owns along with it.
        for c in [k for k, w in self.s["wins"].items() if str(w.get("owner") or "") == h]:
            self._remove(c)
        self.s["wins"].pop(h, None)
        if h in self.s["z"]:
            self.s["z"].remove(h)
        if self.s.get("fg") == h:
            self.s["fg"] = next((x for x in self.s["z"] if self.s["wins"][x]["visible"]
                                 and not self.s["wins"][x]["iconic"]), "")

    def _open_file_dialog(self, browser: str) -> None:
        pid = self.s["wins"][browser]["pid"]
        d = self._new_window(pid, "#32770", "開啟", (400, 250, 1200, 800), owner=browser, top=True)
        combo_ex = self._new_window(pid, "ComboBoxEx32", "", (480, 700, 1000, 724), parent=d, ctrl=FILE_NAME_COMBO)
        combo = self._new_window(pid, "ComboBox", "", (480, 700, 1000, 724), parent=combo_ex)
        self._new_window(pid, "Edit", "", (482, 702, 980, 722), parent=combo)
        self._new_window(pid, "Button", "開啟(&O)", (1010, 760, 1090, 784), parent=d, ctrl=1)
        self._new_window(pid, "Button", "取消", (1100, 760, 1180, 784), parent=d, ctrl=2)
        self.s["fg"] = d
        self.event("file_dialog_opened", dialog=d, browser=browser)

    # ---- the test page in the made-up Chrome ----------------------------------------------------
    def _page_window(self) -> str:
        return next((h for h, w in self.s["wins"].items() if isinstance(w.get("page"), dict)), "")

    def page_post(self, page: dict, kind: str, *, secret: str = "", origin: str = "", **fields) -> None:
        """What the page's script sends to its own server - over real HTTP to 127.0.0.1, so the
        server's own checks (secret, origin, shape) are the ones a live page meets."""
        if self.role != "live":
            return
        import urllib.request

        secret = secret or page["secret"]
        body = json.dumps({"s": secret, "kind": kind, **fields}).encode("utf-8")
        req = urllib.request.Request(f"{page['origin']}/evt?s={secret}", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "Origin": origin or page["origin"]})
        try:
            urllib.request.urlopen(req, timeout=2).close()
        except OSError:
            pass
        self.event("page_reported", kind=kind)

    def _geometry(self, page: dict) -> dict:
        return {"rect": list(page["button"]), "inner": list(PAGE_INNER), "dpr": page["dpr"], "visible": True,
                "complete": True, "shown": True, "focus": True}

    def _page_tick(self) -> None:
        h = self._page_window()
        if not h:
            return
        page = self.s["wins"][h]["page"]
        if self.s.get("scenario") == "foreign_signal" and not page["foreign_sent"]:
            # Another page (not this session's) claims to be ready: wrong secret, then wrong origin.
            page["foreign_sent"] = True
            self.page_post(page, "ready", secret="0" * 32, **self._geometry(page))
            self.page_post(page, "ready", origin="http://127.0.0.1:1", **self._geometry(page))
        if not page["loaded"] and page["load_at"] is not None and time.time() >= page["load_at"]:
            page["loaded"] = True
            self.page_post(page, "ready", **self._geometry(page))

    def _page_point(self, x: int, y: int):
        """(page, css x, css y, inside the viewport, on the button) for a screen point over the page."""
        h = self._page_window()
        if not h or self._root(self._window_at(x, y) or "") != h:
            return None
        page = self.s["wins"][h]["page"]
        if not page["loaded"]:
            return None
        area = next((self.s["wins"][c]["rect"] for c in self._children(h)
                     if self.s["wins"][c]["class"] == "Chrome_RenderWidgetHostHWND"), None)
        if not area:
            return None
        cx, cy = (x - area[0]) / page["dpr"], (y - area[1]) / page["dpr"]
        inside = 0 <= cx < PAGE_INNER[0] and 0 <= cy < PAGE_INNER[1]
        l, t, r, b = page["button"]
        return page, cx, cy, inside, inside and l <= cx < r and t <= cy < b

    def _move_page_window(self, dx: int) -> None:
        h = self._page_window()
        for k in [h] + self._children(h):
            r = self.s["wins"][k]["rect"]
            self.s["wins"][k]["rect"] = [r[0] + dx, r[1], r[2] + dx, r[3]]
        self.event("page_window_moved", window=h, dx=dx)

    def _new_proc(self, image: str, cmdline: str, parent: int, started: float) -> int:
        pid = int(self.s["next_pid"])
        self.s["next_pid"] = pid + 4
        self.s["procs"][str(pid)] = {"image": image, "started": started, "cmdline": cmdline, "parent": parent,
                                     "alive": True}
        return pid

    def _open_dialog_elsewhere(self, browser: str) -> None:
        """A file dialog owned by the browser's window in ANOTHER process, as Chrome showed at 16:45
        (a process the browser started). The scenario says how that process looks:
          dialog_elsewhere      a proper child: the same chrome.exe, --type=utility, its parent the
                                test Chrome - the corrected detector takes it (case B);
          dialog_other_profile  the same, but its command line names another profile;
          dialog_other_exe      a child of the test Chrome running another program;
          dialog_owner_chrome   a process of the OWNER's Chrome (pid 2000), not of the test's;
          dialog_broken_line    its parent is a process that is not there;
          dialog_reused_parent  its parent was created after it (a reused parent id);
          dialog_owner_changes  a proper child whose dialog is given another owner after it was taken."""
        sc = self.s.get("scenario") or "dialog_elsewhere"
        browser_pid = int(self.s["wins"][browser]["pid"])
        image = self.s["procs"][str(browser_pid)]["image"]
        now = time.time()
        if sc == "dialog_owner_chrome":
            pid = 2000
        elif sc == "dialog_other_exe":
            pid = self._new_proc(r"C:\Windows\System32\PickerHost.exe", "PickerHost.exe", browser_pid, now)
        elif sc == "dialog_other_profile":
            pid = self._new_proc(image, '"chrome.exe" --type=utility --user-data-dir=C:\\Users\\owner\\Chrome\\Default',
                                 browser_pid, now)
        elif sc == "dialog_broken_line":
            pid = self._new_proc(image, "chrome.exe --type=utility", 7777, now)
        elif sc == "dialog_reused_parent":
            middle = self._new_proc(image, "chrome.exe --type=gpu-process", browser_pid, now + 30.0)
            pid = self._new_proc(image, "chrome.exe --type=utility", middle, now)
        else:
            pid = self._new_proc(image, "chrome.exe --type=utility", browser_pid, now)
        d = self._new_window(pid, "#32770", "開啟", (400, 250, 1200, 800), owner=browser, top=True)
        combo_ex = self._new_window(pid, "ComboBoxEx32", "", (480, 700, 1000, 724), parent=d, ctrl=FILE_NAME_COMBO)
        combo = self._new_window(pid, "ComboBox", "", (480, 700, 1000, 724), parent=combo_ex)
        self._new_window(pid, "Edit", "", (482, 702, 980, 722), parent=combo)
        self._new_window(pid, "Button", "開啟(&O)", (1010, 760, 1090, 784), parent=d, ctrl=1)
        self._new_window(pid, "Button", "取消", (1100, 760, 1180, 784), parent=d, ctrl=2)
        self.s["fg"] = d
        self.s["owner_reads"] = 0
        self.event("file_dialog_opened_elsewhere", dialog=d, pid=pid, browser=browser)

    # ---- the one entry ------------------------------------------------------------------------
    def call(self, library: str, name: str, args: tuple, func: Any) -> Any:
        if self.role == "live":
            self._page_tick()
        handler = HANDLERS.get((library, name))
        self.s["calls"].append({"who": self.me, "fn": f"{library}.{name}", "args": _summary(args)})
        if handler is None:
            self.save()
            raise Unmodelled(f"{library}.{name}")
        result = handler(self, *args)
        fault = str(self.s.get("fault") or "")
        if fault and fault == f"{library}.{name}#{sum(1 for c in self.s['calls'] if c['fn'] == f'{library}.{name}')}":
            self.event("fault_injected", at=fault)
            self.stop("injected:" + fault)
        self.save()
        return _as_restype(result, func)


def _summary(args: tuple) -> list:
    out = []
    for a in args[:6]:
        v = _value(a)
        if isinstance(v, (int, float, str)) or v is None:
            out.append(v if not isinstance(v, str) else v[:60])
        else:
            out.append(type(v).__name__)
    return out


def _as_restype(result: Any, func: Any) -> Any:
    """What ctypes would hand back for this result with the function's restype."""
    restype = getattr(func, "restype", None) if func is not None else None
    if restype is None and func is not None and getattr(func, "_restype_set", False):
        return None
    try:
        pointerish = isinstance(restype, type) and issubclass(restype, (ctypes.c_void_p, ctypes._Pointer))
    except TypeError:
        pointerish = False
    if pointerish:
        return int(result) if result else None
    if isinstance(result, bool):
        return int(result)
    return result


class FakeProcess:
    """What subprocess.Popen hands back for a made-up process. It cannot be ended from here."""

    def __init__(self, model: FakeWindows, pid: int, args: list):
        self._model, self.pid, self.args, self.returncode = model, pid, args, None
        self.stdin = self.stdout = self.stderr = None

    def poll(self):
        p = self._model.s["procs"].get(str(self.pid)) or {}
        return None if p.get("alive") else 0

    def wait(self, timeout=None):
        if self.poll() is None:
            raise subprocess.TimeoutExpired(self.args, timeout)
        return 0

    def kill(self):
        self._model.stop("process:end_requested")

    terminate = kill

    def send_signal(self, _sig):
        self._model.stop("process:signal_requested")


# ---------------------------------------------------------------------------------------------
# The functions. Each takes the model and the call's arguments as ctypes handed them over.
# ---------------------------------------------------------------------------------------------

def _w(m: FakeWindows, h) -> dict:
    return m.s["wins"].get(str(_int(h))) or {}


def u_GetForegroundWindow(m):
    return int(m.s.get("fg") or 0)


def u_SetForegroundWindow(m, h):
    h = str(_int(h))
    w = m.s["wins"].get(h)
    if not w or not w["visible"]:
        return 0
    if m.s.get("scenario") == "foreground_refused":
        m.event("foreground_refused", window=h)      # Windows' foreground lock said no
        return 0
    m.s["fg"] = h
    if h in m.s["z"]:
        m.s["z"].remove(h)
        m.s["z"].insert(0, h)
    m.event("foreground", window=h, pid=w["pid"])
    if m.s.get("scenario") == "foreground_taken_back" and isinstance(w.get("page"), dict):
        m.s["fg"] = "131300"                     # the owner's window comes back in front at once
        m.event("foreground_taken_back", window="131300")
    if m.s.get("scenario") == "covered" and isinstance(w.get("page"), dict):
        m.s["wins"]["131700"]["rect"] = [600, 400, 1100, 800]   # the owner's Notepad over the page
        m.s["z"].remove("131700")
        m.s["z"].insert(0, "131700")
        m.event("owner_window_moved_over_the_page", window="131700")
    return 1


def u_BringWindowToTop(m, h):
    h = str(_int(h))
    if h in m.s["z"]:
        m.s["z"].remove(h)
        m.s["z"].insert(0, h)
    return 1


def u_ShowWindow(m, h, cmd):
    w = _w(m, h)
    if not w:
        return 0
    was = int(w["visible"])
    if _int(cmd) in (9, 1):              # SW_RESTORE / SW_SHOWNORMAL
        w["iconic"], w["visible"] = False, True
    m.event("show_window", window=str(_int(h)), cmd=_int(cmd))
    return was


def u_AttachThreadInput(m, a, b, attach):
    return 1


def u_GetWindowThreadProcessId(m, h, out=None):
    w = _w(m, h)
    if not w:
        return 0
    if out is not None:
        _target(out).value = int(w["pid"])
    return int(w["pid"]) + 1


def u_EnumWindows(m, cb, lparam):
    for h in list(m.s["z"]):
        if h in m.s["wins"] and not cb(int(h), _int(lparam)):
            break
    return 1


def u_EnumChildWindows(m, parent, cb, lparam):
    def walk(p):
        for c in m._children(str(_int(p))):
            if not cb(int(c), _int(lparam)):
                return False
            if not walk(c):
                return False
        return True

    walk(parent)
    return 1


def u_GetClassNameW(m, h, buf, n):
    return _write_text(buf, _w(m, h).get("class", ""), _int(n))


def u_GetWindowTextW(m, h, buf, n):
    return _write_text(buf, _w(m, h).get("title", ""), _int(n))


def u_GetWindowTextLengthW(m, h):
    return len(_w(m, h).get("title", ""))


def u_IsWindow(m, h):
    return 1 if _w(m, h) else 0


def u_IsWindowVisible(m, h):
    return 1 if _w(m, h).get("visible") else 0


def u_IsIconic(m, h):
    return 1 if _w(m, h).get("iconic") else 0


def u_IsZoomed(m, h):
    return 0


def u_IsWindowEnabled(m, h):
    return 1 if _w(m, h).get("enabled") else 0


def u_GetWindowRect(m, h, rect):
    w = _w(m, h)
    if not w:
        return 0
    r = _target(rect)
    r.left, r.top, r.right, r.bottom = w["rect"]
    return 1


def u_GetClientRect(m, h, rect):
    w = _w(m, h)
    if not w:
        return 0
    l, t, rr, b = w["rect"]
    r = _target(rect)
    r.left, r.top, r.right, r.bottom = 0, 0, rr - l, b - t
    return 1


def u_ClientToScreen(m, h, pt):
    """The made-up windows have no frame: the client area starts at the window's corner."""
    w = _w(m, h)
    if not w:
        return 0
    p = _target(pt)
    p.x, p.y = p.x + w["rect"][0], p.y + w["rect"][1]
    return 1


def u_GetAncestor(m, h, flag):
    h = str(_int(h))
    if h not in m.s["wins"]:
        return 0
    flag = _int(flag)
    if flag == GA_PARENT:
        return int(m.s["wins"][h]["parent"] or 0)
    root = m._root(h)
    if flag == GA_ROOTOWNER:
        while root and m.s["wins"][root]["owner"]:
            root = m._root(str(m.s["wins"][root]["owner"]))
    return int(root or 0)


def u_GetParent(m, h):
    w = _w(m, h)
    return int(w.get("parent") or w.get("owner") or 0)


def u_GetWindow(m, h, cmd):
    h = str(_int(h))
    w = m.s["wins"].get(h)
    if not w:
        return 0
    cmd = _int(cmd)
    if cmd == GW_OWNER:
        if m.s.get("scenario") == "dialog_owner_changes" and w["class"] == "#32770" and w["owner"]:
            m.s["owner_reads"] = int(m.s.get("owner_reads") or 0) + 1
            if m.s["owner_reads"] > 2 and str(w["owner"]) != "131400":
                w["owner"] = 131400                   # now the owner's own Chrome window owns it
                m.event("dialog_owner_changed", dialog=h, owner="131400")
        return int(w["owner"] or 0)
    if cmd == GW_CHILD:
        kids = m._children(h)
        return int(kids[0]) if kids else 0
    if cmd == GW_HWNDNEXT and h in m.s["z"]:
        i = m.s["z"].index(h)
        return int(m.s["z"][i + 1]) if i + 1 < len(m.s["z"]) else 0
    raise Unmodelled(f"user32.GetWindow(cmd={cmd})")


def u_GetDlgItem(m, h, ctrl):
    for c in m._children(str(_int(h))):
        if int(m.s["wins"][c]["ctrl"]) == _int(ctrl):
            return int(c)
    return 0


def u_GetDlgCtrlID(m, h):
    return int(_w(m, h).get("ctrl") or 0)


def u_FindWindowExW(m, parent, after, cls, title):
    kids = m._children(str(_int(parent))) if _int(parent) else list(m.s["z"])
    after = str(_int(after)) if _int(after) else ""
    if after and after in kids:
        kids = kids[kids.index(after) + 1:]
    cls, title = _value(cls), _value(title)
    for c in kids:
        w = m.s["wins"][c]
        if (cls is None or w["class"] == cls) and (title is None or w["title"] == title):
            return int(c)
    return 0


def _message(m, h, msg, wparam, lparam, *, posted: bool):
    key = str(_int(h))
    w = m.s["wins"].get(key)
    msg = _int(msg)
    if not w:
        return 0
    if msg == WM_GETTEXTLENGTH:
        return len(w["text"])
    if msg == WM_GETTEXT:
        if _is_address(lparam):
            return _write_at(_int(lparam), w["text"], _int(wparam))
        return _write_text(lparam, w["text"], _int(wparam))
    if msg == WM_SETTEXT:
        text = ctypes.wstring_at(_int(lparam)) if _is_address(lparam) else str(_value(lparam) or "")
        w["text"] = text
        m.event("text_set", window=key, pid=w["pid"], chars=len(text))
        return 1
    if msg == WM_CLOSE:
        m.event("closed", window=key, pid=w["pid"], cls=w["class"])
        if w["class"] == "#32770" and isinstance((m.s["wins"].get(str(w["owner"])) or {}).get("page"), dict):
            m.page_post(m.s["wins"][str(w["owner"])]["page"], "picker_cancelled")
        root_main = w["class"] == "Chrome_WidgetWin_1" and not w["owner"]
        m._remove(key)
        if root_main and not any(x["pid"] == w["pid"] for x in m.s["wins"].values()):
            m.s["procs"][str(w["pid"])]["alive"] = False
            # The browser's helper processes end with it.
            for p in m.s["procs"].values():
                if int(p.get("parent") or 0) == int(w["pid"]):
                    p["alive"] = False
        return 0
    if msg == 0x00B9:            # EM_SETMODIFY
        return 0
    m.event("message", window=key, msg=msg, posted=posted)
    return 0


def _is_address(x: Any) -> bool:
    return isinstance(x, (int, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ssize_t))


def _write_at(address: int, text: str, n: int) -> int:
    text = str(text or "")[: max(0, n - 1)]
    data = ctypes.create_unicode_buffer(text)
    ctypes.memmove(address, data, (len(text) + 1) * 2)
    return len(text)


def u_SendMessageW(m, h, msg, wparam, lparam):
    return _message(m, h, msg, wparam, lparam, posted=False)


def u_PostMessageW(m, h, msg, wparam, lparam):
    _message(m, h, msg, wparam, lparam, posted=True)
    return 1


def u_WindowFromPoint(m, pt):
    p = _value(pt)
    x, y = (p.x, p.y) if hasattr(p, "x") else (pt.x, pt.y)
    return int(m._window_at(int(x), int(y)) or 0)


def u_GetCursorPos(m, out):
    p = _target(out)
    p.x, p.y = m.s["cursor"]
    return 1


def u_SetCursorPos(m, x, y):
    m.s["cursor"] = [_int(x), _int(y)]
    m.s["tick"] += 1
    m.event("pointer_moved", x=_int(x), y=_int(y))
    return 1


def u_mouse_event(m, flags, dx, dy, data, extra):
    flags = _int(flags)
    m.s["tick"] += 1
    x, y = m.s["cursor"]
    under = m._window_at(x, y)
    m.event("mouse_event", flags=flags, under=under, foreground=m.s.get("fg"))
    scenario = m.s.get("scenario") or "normal"
    if flags & MOUSEEVENTF_LEFTDOWN and scenario == "button_moved":
        # The page's layout shifts between the pointer check and the press.
        h = m._page_window()
        if h:
            m.s["wins"][h]["page"]["button"] = [v + (400 if i % 2 == 0 else 0)
                                                for i, v in enumerate(m.s["wins"][h]["page"]["button"])]
    at = m._page_point(x, y)
    if at is None:
        return None
    if scenario == "pointer_unseen" or (scenario == "click_lost" and not flags & MOUSEEVENTF_MOVE):
        return None                          # the page hears nothing of it
    page, cx, cy, inside, on_pick = at
    if flags & MOUSEEVENTF_MOVE and inside:
        m.page_post(page, "hover", x=cx, y=cy, on_pick=on_pick)
        if scenario == "window_moved":
            m._move_page_window(40)          # the window moves after the pointer was seen there
    if flags & MOUSEEVENTF_LEFTDOWN and inside:
        page["pressed_on_pick"] = on_pick
        m.page_post(page, "pointerdown", x=cx, y=cy, on_pick=on_pick, trusted=True)
    if flags & MOUSEEVENTF_LEFTUP and inside and under == m.s.get("fg") and page.get("pressed_on_pick") and on_pick:
        m.page_post(page, "pick_click", trusted=True)
        m.page_post(page, "picker_requested", trusted=True)
        if any(v["class"] == "#32770" and str(v["owner"]) == under for v in m.s["wins"].values()):
            return None
        if scenario == "dialog_not_shown":
            return None
        if scenario.startswith("dialog_") and scenario != "dialog_not_shown":
            m._open_dialog_elsewhere(under)
        else:
            m._open_file_dialog(under)
        m.page_post(page, "blur")
    return None


def u_keybd_event(m, vk, scan, flags, extra):
    m.s["tick"] += 1
    m.event("key", vk=_int(vk), flags=_int(flags), foreground=m.s.get("fg"))
    return None


def u_SendInput(m, n, inputs, size):
    m.s["tick"] += 1
    m.event("send_input", count=_int(n), foreground=m.s.get("fg"))
    return _int(n)


def u_GetLastInputInfo(m, out):
    _target(out).dwTime = int(m.s["tick"]) & 0xFFFFFFFF
    return 1


def u_GetSystemMetrics(m, index):
    return {0: 1920, 1: 1080, 76: -1688, 77: 0, 78: 3608, 79: 1080, 80: 2}.get(_int(index), 0)


def u_GetDoubleClickTime(m):
    return 500


def u_SetProcessDpiAwarenessContext(m, ctx):
    me = str(os.getpid())
    if m.s["dpi_aware"].get(me):
        return 0
    m.s["dpi_aware"][me] = "per_monitor_v2" if _int(ctx) == DPI_PER_MONITOR_V2 else "per_monitor"
    m.event("dpi_awareness_set", by="SetProcessDpiAwarenessContext", value=_int(ctx))
    return 1


def u_GetThreadDpiAwarenessContext(m):
    return DPI_PER_MONITOR_V2 if m.s["dpi_aware"].get(str(os.getpid())) else -1


def u_GetAwarenessFromDpiAwarenessContext(m, ctx):
    return 2 if _int(ctx) in (DPI_PER_MONITOR_V2, DPI_PER_MONITOR) else 0


def u_GetDpiForWindow(m, h):
    return 96


def u_GetDpiForSystem(m):
    return 96


def sh_SetProcessDpiAwareness(m, value):
    me = str(os.getpid())
    if m.s["dpi_aware"].get(me):
        m.event("dpi_awareness_already_set", by="SetProcessDpiAwareness", value=_int(value))
        return E_ACCESSDENIED
    m.s["dpi_aware"][me] = "per_monitor"
    m.event("dpi_awareness_set", by="SetProcessDpiAwareness", value=_int(value))
    return 0


def d_DwmGetWindowAttribute(m, h, attr, out, size):
    attr = _int(attr)
    if attr == 14:                       # DWMWA_CLOAKED
        target = _target(out)
        if hasattr(target, "value"):
            target.value = 0
        else:
            ctypes.memset(ctypes.addressof(target) if not isinstance(out, int) else out, 0, _int(size))
        return 0
    if attr == 9:                        # DWMWA_EXTENDED_FRAME_BOUNDS
        w = _w(m, h)
        r = _target(out)
        r.left, r.top, r.right, r.bottom = w.get("rect") or (0, 0, 0, 0)
        return 0
    raise Unmodelled(f"dwmapi.DwmGetWindowAttribute(attr={attr})")


def k_OpenProcess(m, access, inherit, pid):
    p = m.s["procs"].get(str(_int(pid)))
    if not p or not p.get("alive"):
        return 0
    h = str(0x7000 + len(m.s["handles"]) * 4)
    m.s["handles"][h] = _int(pid)
    return int(h)


def k_CloseHandle(m, h):
    m.s["handles"].pop(str(_int(h)), None)
    return 1


def _proc(m, h) -> dict:
    pid = m.s["handles"].get(str(_int(h)))
    return m.s["procs"].get(str(pid)) or {} if pid else {}


def k_QueryFullProcessImageNameW(m, h, flags, buf, size):
    p = _proc(m, h)
    if not p:
        return 0
    n = _write_text(buf, p["image"], 1024)
    try:
        _target(size).value = n
    except AttributeError:
        pass
    return 1


def k_GetProcessTimes(m, h, created, exited, kernel, user):
    p = _proc(m, h)
    if not p:
        return 0
    _filetime(p["started"], created)
    for ft in (exited, kernel, user):
        t = _target(ft)
        t.dwLowDateTime = t.dwHighDateTime = 0
    return 1


def k_GetExitCodeProcess(m, h, out):
    p = _proc(m, h)
    _target(out).value = 259 if p.get("alive") else 0
    return 1 if p else 0


def k_WaitForSingleObject(m, h, ms):
    p = _proc(m, h)
    return 258 if p.get("alive") else 0


def k_CreateToolhelp32Snapshot(m, flags, pid):
    h = str(0x9000 + len(m.s["handles"]) * 4)
    m.s["handles"][h] = 0
    m.s.setdefault("snapshots", {})[h] = sorted((int(p) for p, v in m.s["procs"].items() if v.get("alive")))
    return int(h)


def _entry(m, snap, out) -> int:
    pids = m.s.get("snapshots", {}).get(str(_int(snap))) or []
    if not pids:
        return 0
    pid = pids.pop(0)
    p = m.s["procs"][str(pid)]
    e = _target(out)
    e.th32ProcessID, e.th32ParentProcessID = pid, int(p.get("parent") or 0)
    e.szExeFile = os.path.basename(p["image"])
    return 1


def k_Process32FirstW(m, snap, out):
    return _entry(m, snap, out)


def k_Process32NextW(m, snap, out):
    return _entry(m, snap, out)


def k_GetCurrentThreadId(m):
    return 4242


def k_GetLastError(m):
    return 0


def k_SetLastError(m, value):
    return None


def k_GetTickCount(m):
    return int(m.s["tick"]) & 0xFFFFFFFF


def k_GetTickCount64(m):
    return int(m.s["tick"])


def n_NtQueryInformationProcess(m, h, klass, buf, size, retlen):
    p = _proc(m, h)
    if not p:
        return -1073741790                # STATUS_ACCESS_DENIED
    if _int(klass) != 60:
        raise Unmodelled(f"ntdll.NtQueryInformationProcess(class={_int(klass)})")
    text = p["cmdline"]
    need = 16 + (len(text) + 1) * 2
    if retlen is not None:
        _target(retlen).value = need
    if buf is None or _int(size) < need:
        return -1073741820                # STATUS_INFO_LENGTH_MISMATCH
    address = ctypes.addressof(buf) if not isinstance(buf, int) else buf

    class US(ctypes.Structure):
        _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT), ("Buffer", ctypes.c_void_p)]

    us = US.from_address(address)
    us.Length, us.MaximumLength, us.Buffer = len(text) * 2, (len(text) + 1) * 2, address + 16
    _write_at(address + 16, text, len(text) + 1)
    return 0


HANDLERS: dict = {}
for _name, _fn in list(globals().items()):
    for _prefix, _lib in (("u_", "user32"), ("k_", "kernel32"), ("n_", "ntdll"), ("d_", "dwmapi"),
                          ("sh_", "shcore")):
        if _name.startswith(_prefix) and callable(_fn):
            HANDLERS[(_lib, _name[len(_prefix):])] = _fn
