"""The P0f isolated live-operation test - its entry and the real `World` (prepared 2026-12-02, NOT run).

    selfcheck   offline. Under the guard in `dry` mode (every call that reaches Windows is
                refused): imports what a run imports, compares the project files with the frozen
                P0f manifest, checks the guard is in place. Reads no window, starts nothing.
    grant       writes down ONE approval the owner gave, in their words (from a UTF-8 file).
    run         one approved session (tests/integration/p0f_live_operation.Session), under the
                guard in `live` mode. Refuses without the guard, without an unused approval, or
                when the project's code is not the frozen P0f code.
    rehearse    the same session, the same World, the same project code, under the same guard in
                `live` mode - but against the made-up Windows of scripts/p0f_live_guard/
                p0f_fake_windows.py (XIAOYAN_P0F_FAKE_STATE): nothing real is started, focused,
                clicked or closed, and every Windows function the path calls must be modelled or it
                stops. Needs no approval; refuses unless the guard says it is a rehearsal.

Plans (--plan): "upload_dialog" (B0, E1, B1-B5; no Notepad) is the only one left to run; "remaining"
and "first" are kept for the record of the 11:10 and 13:08 runs.

Started only by scripts/p0f_live_operation_launch.ps1, which puts the guard on PYTHONPATH before
Python starts.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# The code the session runs on: since the owner-chain repair (2026-12-02, after 5d3a64d8) the
# repair's own manifest, not the P0f manifest of the same day (kept as the evidence it is).
MANIFEST = ROOT / "docs" / "Xiaoyan_P0f_Owner_Chain_Repair_Manifest_20261202.json"
# The project files the session exercises, and where that manifest pins them.
PINNED = {"app/desktop/worker.py": "repaired", "app/desktop/drivers/windows_uia.py": "repaired",
          "app/safety/browser_desktop_guard.py": "repaired", "app/browser/window_identity.py": "repaired",
          "app/runtime/input_gate.py": "repaired", "app/browser/runtime_router.py": "repaired"}
NOTEPAD = r"C:\Windows\System32\notepad.exe"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def pins() -> dict:
    impl = json.loads(MANIFEST.read_text(encoding="utf-8"))["implementation"]
    out = {}
    for rel, where in PINNED.items():
        got = _sha(ROOT / rel)
        want = str(impl.get(where, {}).get(rel) or "") if where else None
        out[rel] = {"sha256": got, "frozen": want, "same": (got == want) if where else None}
    return out


def uia_wrapper_present() -> bool:
    """comtypes' generated UIAutomationClient wrapper is on disk (the guard never lets it be made)."""
    # Looked for on sys.path, not through the import system: asking it would run the guard's
    # import check (in dry mode comtypes is refused even as a question).
    return any((Path(p) / "comtypes" / "gen" / "UIAutomationClient.py").is_file() for p in sys.path if p)


def guard_state(expected: str, *, uia_expected: bool = True) -> dict:
    """Is the outer guard in place, in the expected mode? Looking a function up is not a call.
    In dry mode every input function is refused at the lookup; in live mode it is wrapped, and
    the rules refuse it with no targets file entry for its window."""
    module = sys.modules.get("sitecustomize")
    info = getattr(module, "P0F_GUARD", None) or {}
    import ctypes

    looked = {n: getattr(ctypes.WinDLL("user32"), n) for n in ("SendInput", "SetForegroundWindow", "mouse_event")}
    if expected == "dry":
        held = all(getattr(f, "__name__", "").startswith("refused_") for f in looked.values())
    else:
        held = all(getattr(f, "_how", "") == "decide" for f in looked.values())
    uia = bool(info.get("uia_read"))
    dpi = dict(info.get("dpi") or {})
    # Live: the one UI Automation read is on exactly when the plan types into Notepad (the password
    # check stays on); dry: off. Live: the guard has made this process per-monitor DPI aware at start.
    ok = bool(info) and info.get("mode") == expected and held and \
        ((uia == uia_expected and bool(dpi.get("aware"))) if expected == "live" else not uia)
    return {"ok": ok, "mode": info.get("mode"), "input_functions_held": held, "uia_password_read": uia,
            "uia_wrapper_on_disk": uia_wrapper_present(), "dpi": dpi, "rehearsal": bool(info.get("rehearsal"))}


SAY = {"ready_check": "正在確認電腦沒有鍵盤滑鼠輸入（要連續安靜幾秒），這段時間不會開任何視窗。",
       "running": "已確認安靜，開始測試：會開一個測試用 Chrome 視窗和一個測試用記事本，請不要碰鍵盤和滑鼠。",
       "running_upload_dialog": "已確認安靜，開始測試：會開一個測試用 Chrome 視窗，點一下打開選檔視窗，請不要碰鍵盤和滑鼠。",
       "not_ready": "電腦一直有輸入，沒有開始。這次到此結束。", "done": "測試完成，正在關閉測試視窗。",
       "stopped": "已停止，正在只關閉這次測試自己開的視窗。"}


def _signal(what: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {SAY.get(what, what)}", flush=True)


# ---------------------------------------------------------------------------------------------
# The real World. Every reader reads; every action is one the guard checks again.
# ---------------------------------------------------------------------------------------------

class World:
    def __init__(self, run_dir: Path, targets_file: Path):
        import ctypes
        from ctypes import wintypes

        self.c, self.wt = ctypes, wintypes
        self.run_dir, self.targets_file = Path(run_dir), Path(targets_file)
        self.u = ctypes.WinDLL("user32")
        u, H, D, U = self.u, wintypes.HWND, wintypes.DWORD, wintypes.UINT
        u.GetForegroundWindow.restype = H
        u.GetAncestor.argtypes, u.GetAncestor.restype = [H, U], H
        u.GetWindow.argtypes, u.GetWindow.restype = [H, U], H
        u.IsWindow.argtypes, u.IsWindowVisible.argtypes, u.IsIconic.argtypes = [H], [H], [H]
        u.GetWindowThreadProcessId.argtypes = [H, ctypes.POINTER(D)]
        u.GetWindowThreadProcessId.restype = D
        u.GetClassNameW.argtypes = [H, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowRect.argtypes = [H, ctypes.POINTER(wintypes.RECT)]
        u.PostMessageW.argtypes, u.PostMessageW.restype = [H, U, wintypes.WPARAM, wintypes.LPARAM], wintypes.BOOL
        u.SendMessageW.argtypes, u.SendMessageW.restype = [H, U, wintypes.WPARAM, wintypes.LPARAM], wintypes.LPARAM
        u.FindWindowExW.argtypes, u.FindWindowExW.restype = [H, H, wintypes.LPCWSTR, wintypes.LPCWSTR], H
        self.own_pids: set[int] = set()
        self.window_target = ""
        self._page = None

    # ---- the clock and the owner's input
    def clock(self) -> float:
        return time.time()

    def last_input_tick(self) -> int:
        class LII(self.c.Structure):
            _fields_ = [("cbSize", self.wt.UINT), ("dwTime", self.wt.DWORD)]

        info = LII()
        info.cbSize = self.c.sizeof(LII)
        self.u.GetLastInputInfo(self.c.byref(info))
        return int(info.dwTime) & 0xFFFFFFFF

    # ---- windows, read
    def _pid(self, hwnd) -> int:
        pid = self.wt.DWORD(0)
        self.u.GetWindowThreadProcessId(int(hwnd), self.c.byref(pid))
        return int(pid.value)

    def _root(self, hwnd) -> int:
        return int(self.u.GetAncestor(int(hwnd), 2) or 0)

    def _class(self, hwnd) -> str:
        buf = self.c.create_unicode_buffer(64)
        self.u.GetClassNameW(int(hwnd), buf, 64)
        return buf.value

    def foreground_root(self) -> int:
        fg = self.u.GetForegroundWindow()
        return self._root(fg) if fg else 0

    def window_state(self, handle) -> tuple:
        if not handle or not self.u.IsWindow(int(handle)):
            return ("gone",)
        return (bool(self.u.IsWindowVisible(int(handle))), bool(self.u.IsIconic(int(handle))))

    def owner_browser_windows(self) -> dict:
        """Every main window of a browser program that is NOT this session's: handle -> state."""
        from app.browser import system_browser_discovery as disc
        from app.desktop.drivers import windows_uia as wd
        from app.safety import browser_desktop_guard as bg

        out = {}
        for w in wd.list_windows(max_windows=400):
            if str(w.get("process_name") or "").lower() in bg.BROWSER_EXES and int(w.get("process_id") or 0) \
                    not in self.own_pids and disc.is_main_window(w):
                out[str(w["window_handle"])] = self.window_state(w["window_handle"])
        return out

    def programs_started(self) -> int:
        info = getattr(sys.modules.get("sitecustomize"), "P0F_GUARD", None) or {}
        return int((info.get("counts") or {}).get("process_started", 0))

    def inputs_sent(self) -> int:
        """Input-capable calls the guard let through, plus inputs the gate recorded as sent."""
        from app.runtime import input_gate

        info = getattr(sys.modules.get("sitecustomize"), "P0F_GUARD", None) or {}
        guard = sum(n for k, n in (info.get("counts") or {}).items() if k.startswith("input:"))
        gate = sum(1 for r in input_gate.ledger() if r["state"] in (input_gate.DISPATCHED, input_gate.UNCERTAIN))
        return guard + gate

    # ---- what the guard and the gate let through
    def set_targets(self, *, input_pids, close_handles, window: str) -> None:
        tmp = self.targets_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"input_pids": [int(p) for p in input_pids],
                                   "close_handles": [int(h) for h in close_handles if str(h).isdigit()]}),
                       encoding="utf-8")
        os.replace(tmp, self.targets_file)
        self.window_target = str(window or "")

    # ---- what the separate cleanup reads, written the moment it is known
    def note_owner_baseline(self, owners: dict) -> None:
        from tests.integration import live_session_guard as guard
        from tests.integration import p0f_live_cleanup as pc

        windows = {}
        for h, state in owners.items():
            ident = guard.window_identity(str(h))
            windows[str(h)] = {"pid": int(ident.get("pid") or 0), "started": float(ident.get("started") or 0.0),
                               "state": list(state)}
        pc.note_owner_baseline(self.run_dir, windows, time.time())

    def note_owned(self, kind: str, entry: dict) -> None:
        from tests.integration import p0f_live_cleanup as pc

        pc.note_owned(self.run_dir, kind, entry)

    # ---- the session's own things
    def make_test_file(self, run_dir: Path) -> str:
        f = Path(run_dir) / "p0f_test_file.txt"
        f.write_text("P0f 測試用暫存檔。這個檔案不會被上傳到任何地方。\n", encoding="utf-8")
        return str(f.resolve())

    def _serve_page(self) -> str:
        """The test page that reports, to this 127.0.0.1 server only, what happened in it."""
        from tests.integration import p0f_test_page

        self._page = p0f_test_page.TestPage().start()
        return self._page.url

    def page_events(self) -> list:
        return self._page.events() if self._page is not None else []

    def save_page_reports(self, path: Path) -> None:
        from tests.integration import p0f_test_page

        p0f_test_page.save(self._page, path)

    def launch_isolated(self, run_dir: Path, *, owners) -> dict:
        from tests.integration import isolated_browser as iso

        url = self._serve_page()
        profile = iso.next_profile(str(Path(run_dir).resolve() / "profiles"))
        # Written BEFORE the launch (after the 16:45 preparation's rehearsal found the gap): if this
        # process is ended between starting Chrome and proving its window, the separate cleanup can
        # still find exactly that Chrome - a browser main process started after this moment with
        # this fresh profile on its command line - and close it after proving it.
        self.note_owned("chrome_pending", {"profile": str(profile), "launched_after": time.time() - 1.0})
        opened = iso.open_window(profile, url=url, run_dir=str(Path(run_dir).resolve()), owners=owners)
        if not opened.get("ok"):
            return {"ok": False, "reason": opened.get("reason")}
        self.own_pids.add(int(opened["pid"]))
        return {"ok": True, "handle": str(opened["handle"]), "pid": int(opened["pid"]), "proof": dict(opened["proof"])}

    def still_ours(self, chrome: dict) -> bool:
        from tests.integration import isolated_browser as iso
        from tests.integration import live_session_guard as guard

        ok, _why = iso.still_ours(chrome.get("proof"), guard.window_identity(chrome["handle"]))
        return ok

    def launch_notepad(self, path: str) -> dict:
        import subprocess

        from app.bootstrap import procs

        before = time.time()
        proc = subprocess.Popen([NOTEPAD, path], cwd=str(self.run_dir), close_fds=True)
        pid = int(proc.pid)
        started = procs.creation_time(pid)
        if not started or started < before - 1.0 or os.path.normcase(procs.image_path(pid) or "") != os.path.normcase(NOTEPAD):
            return {"ok": False, "reason": "notepad_process_not_as_started"}
        handle = ""
        end = time.time() + 10.0
        while time.time() < end and not handle:
            handle = self._top_window_of(pid, "Notepad")
            time.sleep(0.2)
        if not handle:
            return {"ok": False, "reason": "notepad_window_did_not_open"}
        self.own_pids.add(pid)
        return {"ok": True, "pid": pid, "started": started, "handle": handle, "file": str(path)}

    def _top_window_of(self, pid: int, cls: str, owner_root: int = 0) -> str:
        from app.desktop.drivers import windows_uia as wd

        for w in wd.list_windows(max_windows=400):
            h = int(w["window_handle"])
            if int(w.get("process_id") or 0) != int(pid) or self._class(h) != cls:
                continue
            if owner_root and self._root(int(self.u.GetWindow(h, 4) or 0)) != int(owner_root):
                continue
            return str(h)
        return ""

    def notepad_still_ours(self, note: dict) -> bool:
        from app.bootstrap import procs

        h = int(note["handle"])
        return bool(self.u.IsWindow(h)) and self._pid(h) == int(note["pid"]) \
            and abs(procs.creation_time(int(note["pid"])) - float(note["started"])) < 0.001

    def _edit_of(self, handle) -> int:
        return int(self.u.FindWindowExW(int(handle), None, "Edit", None) or 0)

    def notepad_text(self, note: dict):
        edit = self._edit_of(note["handle"])
        if not edit:
            return None
        n = int(self.u.SendMessageW(edit, 0x000E, 0, 0))
        buf = self.c.create_unicode_buffer(n + 1)
        self.u.SendMessageW(edit, 0x000D, n + 1, self.c.addressof(buf))
        return buf.value

    def file_name_text(self, dialog):
        from app.desktop.drivers import windows_uia as wd

        if not dialog or not self.u.IsWindow(int(dialog)):
            return None
        u = wd._dialog_user32()                                                     # noqa: SLF001
        edit = None
        combo = u.GetDlgItem(int(dialog), wd._FILE_NAME_COMBO)                      # noqa: SLF001
        if combo:
            inner = u.FindWindowExW(combo, None, "ComboBox", None)
            edit = u.FindWindowExW(inner or combo, None, "Edit", None)
        if not edit:
            edit = u.GetDlgItem(int(dialog), wd._FILE_NAME_EDIT)                    # noqa: SLF001
        if not edit:
            return None
        n = int(self.u.SendMessageW(int(edit), 0x000E, 0, 0))
        buf = self.c.create_unicode_buffer(n + 1)
        self.u.SendMessageW(int(edit), 0x000D, n + 1, self.c.addressof(buf))
        return buf.value

    # ---- actions, each through the project's own code
    def desktop(self, command: str, payload: dict) -> dict:
        from app.desktop import worker

        return worker.execute(command, dict(payload))

    def fill_without_permit(self, dialog: str, path: str) -> dict:
        from app.desktop.drivers import windows_uia as wd

        return wd.fill_file_dialog(str(dialog), str(path), wait_s=0.5)

    def bring_own_window_forward(self, chrome: dict) -> dict:
        """The session's own setup, not a desktop tool: its proven window to the front."""
        from app.desktop.drivers import windows_uia as wd

        if not self.still_ours(chrome):
            return {"success": False, "reason": "not_ours"}
        return {"success": bool(wd.focus(str(chrome["handle"])))}

    # ---- where the page is on the screen (reads; this process is per-monitor DPI aware, so every
    #      rectangle is in physical pixels, the same as the click)
    def _rect(self, hwnd) -> list:
        r = self.wt.RECT()
        if not self.u.GetWindowRect(int(hwnd), self.c.byref(r)):
            return []
        return [int(r.left), int(r.top), int(r.right), int(r.bottom)]

    def window_rect(self, chrome: dict) -> list:
        return self._rect(chrome["handle"])

    def content_area(self, chrome: dict) -> dict:
        """The visible render windows of this Chrome window (the page is drawn in one of them) and
        its client area in screen pixels. The session picks the one whose size is the page's own
        viewport x pixel ratio, and then checks with the pointer."""
        c, wt, u = self.c, self.wt, self.u
        h = int(chrome["handle"])
        widgets: list = []
        proc = c.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

        def each(child, _lp):
            if self._class(child) == "Chrome_RenderWidgetHostHWND" and u.IsWindowVisible(child):
                r = self._rect(child)
                if r and r[2] > r[0] and r[3] > r[1]:
                    widgets.append(r)
            return True

        u.EnumChildWindows(h, proc(each), 0)
        rc = wt.RECT()
        client = []
        if u.GetClientRect(h, c.byref(rc)):
            pt = wt.POINT(0, 0)
            if u.ClientToScreen(h, c.byref(pt)):
                client = [int(pt.x), int(pt.y), int(pt.x) + int(rc.right - rc.left), int(pt.y) + int(rc.bottom - rc.top)]
        return {"widgets": sorted(widgets), "client": client}

    def hover_at(self, chrome: dict, x: int, y: int) -> dict:
        """The pointer onto the point (one move, through the input gate), only over the own window."""
        from app.desktop import input_controller
        from app.desktop.drivers import mouse

        if not self.still_ours(chrome):
            return {"success": False, "reason": "not_ours"}
        if input_controller.window_at(int(x), int(y)) != int(chrome["handle"]):
            return {"success": False, "reason": "point_covered_by_other_window"}
        return {"success": bool(mouse.hover(int(x), int(y)))}

    def click_at(self, chrome: dict, x: int, y: int) -> dict:
        from app.desktop import input_controller

        if not self.still_ours(chrome):
            return {"success": False, "reason": "not_ours"}
        return input_controller.click_screen(int(x), int(y), expect_window=int(chrome["handle"]))

    def find_dialog(self, chrome: dict, *, before_windows=None, activated=None) -> dict:
        """The upload dialog: a #32770 owned by the own window, of the own Chrome's main process
        (A) or of a process proven to descend from it (B) - tests/integration/p0f_dialog_owner.
        {handle, proof} or {handle: "", refused: [why...]}. More than one proven: none taken."""
        from tests.integration import p0f_dialog_owner as owner

        taken, refused = [], []
        for h in self.visible_top_windows():
            if self._class(int(h)) != "#32770":
                continue
            o = int(self.u.GetWindow(int(h), 4) or 0)
            if not o or self._root(o) != int(chrome["handle"]):
                continue
            ok, why, proof = owner.verify(owner.read_facts(h, stop_at=int(chrome["pid"])), chrome,
                                          before_windows=before_windows, activated=activated)
            (taken if ok else refused).append(proof if ok else why)
        if len(taken) == 1:
            return {"handle": taken[0]["handle"], "proof": taken[0]}
        return {"handle": "", "refused": refused + (["more_than_one_dialog"] if len(taken) > 1 else [])}

    def dialog_still_ours(self, proof: dict, chrome: dict) -> tuple:
        from tests.integration import p0f_dialog_owner as owner

        if not self.still_ours(chrome):
            return False, "test_browser_not_ours"
        return owner.still_ours(proof, owner.read_facts(proof.get("handle"), stop_at=int(chrome["pid"])), chrome)

    def visible_top_windows(self) -> list:
        wt, u = self.wt, self.u
        out: list = []
        proc = self.c.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

        def each(h, _lp):
            if u.IsWindowVisible(h):
                out.append(str(int(h)))
            return True

        u.EnumWindows(proc(each), 0)
        return out

    def describe_windows(self, chrome: dict, handles: list) -> list:
        """Windows that appeared after the click, described without their titles: class, whose
        process (the own browser, a process started by it, or another), owned by the own window."""
        from app.bootstrap import procs

        own_pid = int(chrome["pid"])
        try:
            children = set(procs.descendants(own_pid))
        except Exception:  # noqa: BLE001 - not knowing is said
            children = set()
        out = []
        for h in handles[:20]:
            if not self.u.IsWindow(int(h)):
                continue
            pid = self._pid(h)
            owner = int(self.u.GetWindow(int(h), 4) or 0)
            out.append({"class": self._class(h)[:40],
                        "process": "own_browser" if pid == own_pid else ("own_browser_child" if pid in children else "other"),
                        "owned_by_own_window": bool(owner) and self._root(owner) == int(chrome["handle"])})
        return out

    # ---- cleanup: only what is proven the session's own
    def _gone(self, handle, seconds: float = 5.0) -> bool:
        end = time.time() + seconds
        while time.time() < end:
            if not self.u.IsWindow(int(handle)):
                return True
            time.sleep(0.2)
        return not self.u.IsWindow(int(handle))

    def close_dialog_of(self, chrome: dict, dialog: str, proof: dict | None = None) -> str:
        if not self.u.IsWindow(int(dialog)):
            return "already_gone"
        if proof:
            ok, _why = self.dialog_still_ours(proof, chrome)
            if not ok:
                return "not_ours"
        elif self._pid(int(dialog)) != int(chrome["pid"]):
            return "not_ours"
        self.u.PostMessageW(int(dialog), 0x0010, 0, 0)
        return "closed" if self._gone(dialog) else "still_open"

    def close_own_window(self, chrome: dict) -> str:
        if not self.u.IsWindow(int(chrome["handle"])):
            return "already_gone"
        if not self.still_ours(chrome):
            return "not_ours"
        from app.browser import runtime_router

        runtime_router.unpin_window(str(chrome["handle"]))
        self.u.PostMessageW(int(chrome["handle"]), 0x0010, 0, 0)
        result = "closed" if self._gone(chrome["handle"], 8.0) else "still_open"
        if self._page is not None:
            self._page.stop()
        return result

    def close_notepad(self, note: dict) -> str:
        h = int(note["handle"])
        if not self.u.IsWindow(h):
            return "already_gone"
        if not self.notepad_still_ours(note):
            return "not_ours"
        edit = self._edit_of(h)
        if edit:
            self.u.SendMessageW(edit, 0x00B9, 0, 0)          # EM_SETMODIFY(FALSE): nothing to save
        self.u.PostMessageW(h, 0x0010, 0, 0)
        return "closed" if self._gone(h) else "still_open"


# ---------------------------------------------------------------------------------------------

def _arm_gate(world: World, plan: str = "upload_dialog") -> None:
    """The input gate for this session: only the inputs it needs, aimed at the step's window."""
    from app.runtime import input_gate
    from tests.integration import live_session_guard as guard
    from tests.integration import p0f_live_operation as op

    if op.WITH_NOTEPAD[plan]:
        allowed = {"window_focus": None, "window_set_text": None, "pointer_move": None, "mouse_button": None}
        budget = 12
    else:
        # The upload-dialog plan: its window forward, the pointer onto the button (a move the page
        # must see there), one click. Nothing typed.
        allowed = {"window_focus": None, "pointer_move": None, "mouse_hover": None, "mouse_button": None}
        budget = 5
    policy = input_gate.InputPolicy(allowed, target=guard.target_check(lambda: world.window_target), max_inputs=budget)
    input_gate.arm(session=op.SCOPES[plan], policy=policy)


def selfcheck() -> int:
    state = guard_state("dry")
    result: dict = {"guard": state, "pins": pins(), "imports": {}}
    if not state["ok"]:
        print(json.dumps({**result, "ok": False, "why": "run this under the guard in dry mode"}, ensure_ascii=False, indent=1))
        return 2
    for name in ("tests.integration.p0f_live_operation", "tests.integration.isolated_browser",
                 "tests.integration.isolated_live_window", "app.desktop.worker", "app.desktop.input_controller",
                 "app.safety.browser_desktop_guard", "app.runtime.input_gate", "app.browser.runtime_router",
                 "tests.integration.live_session_guard"):
        __import__(name)
        result["imports"][name] = "imported, nothing called"
    result["ok"] = all(p["same"] is not False for p in result["pins"].values()) and state["uia_wrapper_on_disk"]
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result["ok"] else 1


def grant(run_dir: Path, words_file: Path, plan: str = "upload_dialog") -> int:
    from tests.integration import p0f_live_operation as op

    op.grant(run_dir, words_file.read_text(encoding="utf-8"), scope=op.SCOPES[plan])
    print("approval written:", run_dir / "approval.json")
    return 0


def _start_checks(run_dir: Path, plan: str) -> str:
    """'' when the guard, its DPI mode and the frozen code are as they must be; else why not."""
    from tests.integration import p0f_live_operation as op

    state = guard_state("live", uia_expected=op.WITH_NOTEPAD[plan])
    pinned = pins()
    (run_dir / "start.json").write_text(json.dumps({"plan": plan, "guard": state, "pins": pinned},
                                                   ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    if not state["ok"] or (op.WITH_NOTEPAD[plan] and not state["uia_wrapper_on_disk"]):
        return "the outer guard is not in place in live mode"
    if any(p["same"] is False for p in pinned.values()):
        return "the project's code is not the frozen P0f implementation"
    return ""


def run(run_dir: Path, plan: str = "upload_dialog") -> int:
    from tests.integration import p0f_live_operation as op

    run_dir = run_dir.resolve()
    if guard_state("live").get("rehearsal"):
        print("refused: this guard answers from a made-up Windows - use rehearse")
        return 2
    try:
        op.take_approval(run_dir, scope=op.SCOPES[plan])
    except op.Stop as stop:
        print("refused:", stop.reason)
        return 2
    why = _start_checks(run_dir, plan)
    if why:
        print("refused:", why)
        return 2
    world = World(run_dir, Path(os.environ["XIAOYAN_P0F_TARGETS"]))
    _arm_gate(world, plan)
    signal = (lambda what: _signal("running_upload_dialog" if what == "running" else what)) \
        if not op.WITH_NOTEPAD[plan] else _signal
    record = op.Session(world, run_dir=run_dir, signal=signal, plan=plan).run()
    print(f"[{time.strftime('%H:%M:%S')}] 結束：{record.get('ended')} {json.dumps(record.get('stopped') or {}, ensure_ascii=False)}",
          flush=True)
    return 0 if record.get("ended") == "completed" else 3


REHEARSAL_TIMING = {"settle_s": 0.2, "idle_s": 0.4, "ready_within_s": 10.0, "dialog_wait_s": 3.0,
                    "page_ready_within_s": 6.0, "hover_within_s": 2.0, "missed_after_s": 1.0}


def rehearse(run_dir: Path, plan: str = "upload_dialog") -> int:
    """The whole session against the made-up Windows (see the module text). No approval."""
    from tests.integration import p0f_live_operation as op

    run_dir = run_dir.resolve()
    if not guard_state("live").get("rehearsal"):
        print("refused: not a rehearsal (no made-up Windows) - a real run needs run and an approval")
        return 2
    why = _start_checks(run_dir, plan)
    if why:
        print("refused:", why)
        return 2
    world = World(run_dir, Path(os.environ["XIAOYAN_P0F_TARGETS"]))
    _arm_gate(world, plan)
    record = op.Session(world, run_dir=run_dir, signal=_signal, plan=plan, timing=REHEARSAL_TIMING).run()
    print(f"[{time.strftime('%H:%M:%S')}] 預演結束：{record.get('ended')} "
          f"{json.dumps(record.get('stopped') or {}, ensure_ascii=False)}", flush=True)
    return 0 if record.get("ended") == "completed" else 3


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selfcheck")
    g = sub.add_parser("grant")
    g.add_argument("--run-dir", required=True, type=Path)
    g.add_argument("--words-file", required=True, type=Path)
    g.add_argument("--plan", default="upload_dialog")
    r = sub.add_parser("run")
    r.add_argument("--run-dir", required=True, type=Path)
    r.add_argument("--plan", default="upload_dialog")
    h = sub.add_parser("rehearse")
    h.add_argument("--run-dir", required=True, type=Path)
    h.add_argument("--plan", default="upload_dialog")
    a = ap.parse_args()
    if a.cmd == "selfcheck":
        return selfcheck()
    if a.cmd == "grant":
        return grant(a.run_dir, a.words_file, a.plan)
    if a.cmd == "rehearse":
        return rehearse(a.run_dir, a.plan)
    return run(a.run_dir, a.plan)


if __name__ == "__main__":
    raise SystemExit(main())
