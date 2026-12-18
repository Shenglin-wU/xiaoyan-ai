"""A browser's file dialog shown by a process of another program (P0f repair, 2026-12-02).

Found offline after the 16:45 live run and pinned as a strict xfail: P0f judged a window by the
program of its OWN process. A file dialog OWNED by a browser window but shown by another program
(Windows' picker host) read as "another program", so a path went in without the upload permit
and desktop keystrokes went in too. The rule now: a window is a browser's when its own process
is a browser's or any window up its owner chain (GW_OWNER) is; not knowing is a browser's.

Offline: the windows, their processes and owners are this file's own; the real production
functions run on them - browser_desktop_guard, windows_uia.fill_file_dialog (with a made-up
user32 that records what reaches the dialog), desktop.worker's guard, the desktop save tool and
the browser upload route. No real window is read or touched and no input is sent.
"""

from __future__ import annotations

import ctypes
from types import SimpleNamespace

import pytest

from app.browser import runtime_router as rr
from app.browser import window_identity
from app.browser.window_identity import WindowIdentity
from app.desktop import worker
from app.desktop.drivers import windows_uia as win
from app.safety import browser_desktop_guard as guard

CHROME = r"c:\program files\google\chrome\application\chrome.exe"
PICKER = r"c:\windows\system32\pickerhost.exe"
NOTEPAD = r"c:\windows\system32\notepad.exe"
UNREADABLE = object()


class Machine:
    """handle -> (program, pid, created, exe), handle -> owner. 500 and 501 Chrome windows; 777 a
    file dialog owned by 500 but shown by PickerHost; 778 one shown by a Chrome child process;
    700 Notepad and 710 its Save dialog; 999 a window whose process cannot be read."""

    def __init__(self, monkeypatch):
        self.procs = {
            "500": ("chrome.exe", 11, 1000.0, CHROME), "501": ("chrome.exe", 11, 1000.0, CHROME),
            "777": ("PickerHost.exe", 77, 1500.0, PICKER), "778": ("chrome.exe", 12, 1100.0, CHROME),
            "700": ("notepad.exe", 30, 900.0, NOTEPAD), "710": ("notepad.exe", 30, 900.0, NOTEPAD),
            "999": ("", 0, 0.0, ""),
        }
        self.owners: dict = {"777": "500", "778": "500", "710": "700"}
        self.front = "700"
        monkeypatch.setattr(win, "window_info", self._info)
        monkeypatch.setattr(win, "window_owner", self._owner)
        monkeypatch.setattr(win, "get_foreground", lambda: self._info(self.front))
        monkeypatch.setattr(window_identity, "SYSTEM", SimpleNamespace(window=self._window, process_created=self._created))
        monkeypatch.setattr(worker, "working_window", lambda: {})

    def _info(self, h):
        name, pid, _c, exe = self.procs.get(str(int(h)) if str(h).isdigit() else str(h), ("", 0, 0.0, ""))
        return {"window_handle": str(h), "process_name": name, "process_id": pid, "process_path": exe,
                "title": "開啟", "class_name": "#32770"}

    def _owner(self, h):
        got = self.owners.get(str(int(h)), "")
        if got is UNREADABLE:
            return False, 0
        return True, int(got) if got else 0

    def _window(self, h):
        got = self.procs.get(str(h))
        if got is None or not got[1]:
            return None
        return {"process_id": got[1], "process_path": got[3], "title": "t"}

    def _created(self, pid):
        return next((c for _n, p, c, _e in self.procs.values() if p == pid), 0)

    def ident(self, h) -> WindowIdentity:
        _n, pid, created, exe = self.procs[str(h)]
        return WindowIdentity(str(h), pid, created, exe)


@pytest.fixture
def machine(monkeypatch):
    return Machine(monkeypatch)


class FakeDialogUser32:
    """What fill_file_dialog sends, recorded. The file-name box is control 1152, OK is 1. A
    hook may change the machine at the moment the box is found or after the text went in."""

    def __init__(self, machine: Machine):
        self.m, self.sent, self.text = machine, [], ""
        self.on_find_box = self.on_text_in = None
        self.closed = set()

    def IsWindow(self, h):
        return str(int(h)) in self.m.procs

    def IsWindowVisible(self, h):
        return str(int(h)) not in self.closed

    def GetDlgItem(self, dialog, item):
        if item == 1152:
            if self.on_find_box:
                self.on_find_box()
            return 55
        return 56 if item == 1 else 0

    def FindWindowExW(self, *a):
        return 0

    def SendMessageW(self, h, msg, w, lp):
        if msg == win.WM_SETTEXT:
            self.text = ctypes.wstring_at(lp)
            self.sent.append(("set_text", self.text))
            if self.on_text_in:
                self.on_text_in()
            return 1
        if msg == win.WM_GETTEXTLENGTH:
            return len(self.text)
        if msg == win.WM_GETTEXT:
            buf = ctypes.create_unicode_buffer(self.text)
            ctypes.memmove(lp, buf, (len(self.text) + 1) * 2)
            return len(self.text)
        return 0

    def PostMessageW(self, h, msg, w, lp):
        self.sent.append(("ok_pressed", int(h)))
        self.closed.add(self.dialog)
        return 1


@pytest.fixture
def dialog_api(machine, monkeypatch):
    fake = FakeDialogUser32(machine)
    monkeypatch.setattr(win, "_dialog_user32", lambda: fake)
    return fake


def fill(fake, handle, path):
    fake.dialog = str(handle)
    return win.fill_file_dialog(str(handle), path, wait_s=0.5)


# ---- one rule for every way a dialog is reached ---------------------------------------------------
@pytest.mark.parametrize("dialog", ["777", "778"], ids=["shown_by_another_program", "shown_by_a_chrome_child"])
def test_a_browser_owned_dialog_is_a_browsers_whoever_shows_it(machine, dialog_api, dialog):
    assert guard.program_of(dialog) == guard.BROWSER
    assert fill(dialog_api, dialog, r"C:\x\f.txt")["reason"] == "browser_dialog_without_permit"
    for command, payload in (("type_text", {"text": r"C:\x\f.txt", "window_handle": dialog}),
                             ("set_text", {"text": r"C:\x\f.txt", "window_handle": dialog}),
                             ("press_key", {"key": "Enter", "window_handle": dialog})):
        assert worker._guard_refusal(command, payload)["error_type"] == "use_browser_tools", command
    for command in ("focus_window", "bring_to_front"):
        assert worker._guard_refusal(command, {"window_handle": dialog})["error_type"] == \
            "browser_through_browser_tools", command
    assert dialog_api.sent == []


def test_a_click_on_a_snapshot_of_that_dialog_and_keys_to_it_in_front_are_refused(machine, monkeypatch):
    monkeypatch.setattr(worker._REGISTRY, "_window_handle", "777", raising=False)
    assert worker._guard_refusal("click", {"element_ref": "d1"})["error_type"] == "use_browser_tools"
    machine.front = "777"
    assert worker._guard_refusal("press_key", {"key": "ctrl+v"})["error_type"] == "use_browser_tools"
    assert worker._guard_refusal("type_text", {"text": r"C:\x\f.txt"})["error_type"] == "use_browser_tools"


def test_another_programs_own_dialog_is_left_as_it_was(machine, dialog_api):
    # Notepad's Save dialog: no permit asked for, the path goes in and OK is pressed
    assert guard.program_of("710") == guard.OTHER
    assert worker._guard_refusal("type_text", {"text": "x", "window_handle": "710"}) is None
    out = fill(dialog_api, "710", r"C:\x\notes.txt")
    assert out == {"filled": True, "closed": True, "reason": ""}
    assert dialog_api.sent == [("set_text", r"C:\x\notes.txt"), ("ok_pressed", 56)]


@pytest.mark.parametrize("change, why", [
    ({"owners": {"730": UNREADABLE}}, "the owner the system does not say"),
    ({"owners": {"730": "999"}}, "an owner whose process cannot be read"),
    ({"owners": {"730": "731", "731": "730"}, "procs": {"731": ("notepad.exe", 30, 900.0, NOTEPAD)}}, "a loop"),
    ({"owners": {"730": "740", **{str(740 + i): str(741 + i) for i in range(12)}},
      "procs": {str(740 + i): ("notepad.exe", 30, 900.0, NOTEPAD) for i in range(13)}}, "a chain too long to believe"),
])
def test_unknown_or_unreadable_ownership_is_a_browsers(machine, dialog_api, change, why):
    machine.procs["730"] = ("notepad.exe", 30, 900.0, NOTEPAD)
    machine.owners.update(change.get("owners", {}))
    machine.procs.update(change.get("procs", {}))
    assert guard.program_of("730") == guard.UNKNOWN, why
    assert fill(dialog_api, "730", r"C:\x\f.txt")["reason"] == "browser_dialog_without_permit", why
    assert worker._guard_refusal("type_text", {"text": "x", "window_handle": "730"})["error_type"] == \
        "window_owner_unknown", why
    assert dialog_api.sent == []


def test_a_matching_title_or_a_program_name_is_never_enough(machine):
    # The dialog says 開啟 and its process is not a browser's: it is the OWNER that decides
    machine.procs["790"] = ("chrome_helper.exe", 90, 1500.0, r"c:\temp\chrome.exe")
    assert guard.program_of("790") == guard.OTHER, "no owner: another program's, title and path aside"
    machine.owners["790"] = "500"
    assert guard.program_of("790") == guard.BROWSER


# ---- the permit: this dialog, this file, this window, once, now -----------------------------------
def test_the_upload_permit_lets_a_picker_host_dialog_take_the_file(machine, dialog_api):
    with guard.dialog_permit("777", r"C:\clip.mp4", machine.ident("500")):
        assert fill(dialog_api, "777", r"C:\clip.mp4") == {"filled": True, "closed": True, "reason": ""}
    assert dialog_api.sent == [("set_text", r"C:\clip.mp4"), ("ok_pressed", 56)]


def test_a_missing_permit_a_permit_for_another_file_or_dialog_is_none(machine, dialog_api):
    assert fill(dialog_api, "777", r"C:\clip.mp4")["reason"] == "browser_dialog_without_permit"
    with guard.dialog_permit("777", r"C:\clip.mp4", machine.ident("500")):
        assert fill(dialog_api, "777", r"C:\other.mp4")["reason"] == "browser_dialog_without_permit"
        assert fill(dialog_api, "778", r"C:\clip.mp4")["reason"] == "browser_dialog_without_permit"
    assert dialog_api.sent == []


def test_an_expired_permit_is_refused(machine, dialog_api, monkeypatch):
    clock = {"t": 100.0}
    monkeypatch.setattr(guard, "_now", lambda: clock["t"])
    with guard.dialog_permit("777", r"C:\clip.mp4", machine.ident("500")):
        clock["t"] += guard.PERMIT_TTL_S + 1
        assert fill(dialog_api, "777", r"C:\clip.mp4")["reason"] == "dialog_permit_expired"
    assert dialog_api.sent == []


def test_a_permit_fills_once(machine, dialog_api):
    with guard.dialog_permit("777", r"C:\clip.mp4", machine.ident("500")):
        assert fill(dialog_api, "777", r"C:\clip.mp4")["closed"] is True
        dialog_api.closed.clear()                  # the same dialog asked again under the same permit
        assert fill(dialog_api, "777", r"C:\clip.mp4")["reason"] == "dialog_permit_already_used"
    assert [s for s in dialog_api.sent if s[0] == "set_text"] == [("set_text", r"C:\clip.mp4")]


def test_a_permit_for_another_browser_window_is_refused(machine, dialog_api):
    with guard.dialog_permit("777", r"C:\clip.mp4", machine.ident("501")):
        assert fill(dialog_api, "777", r"C:\clip.mp4")["reason"] == "dialog_of_another_window"
    assert dialog_api.sent == []


def test_the_owner_changing_right_before_the_path_goes_in_stops_it(machine, dialog_api):
    with guard.dialog_permit("777", r"C:\clip.mp4", machine.ident("500")):
        dialog_api.on_find_box = lambda: machine.owners.update({"777": "501"})
        assert fill(dialog_api, "777", r"C:\clip.mp4")["reason"] == "dialog_of_another_window"
    assert dialog_api.sent == []


def test_another_programs_dialog_handed_to_a_browser_before_the_input_is_refused(machine, dialog_api):
    # Notepad's dialog needs no permit at the first look; re-owned by Chrome as the box is found
    dialog_api.on_find_box = lambda: machine.owners.update({"710": "500"})
    assert fill(dialog_api, "710", r"C:\x\notes.txt")["reason"] == "browser_dialog_without_permit"
    assert dialog_api.sent == []


def test_a_permitted_dialog_that_now_reads_as_another_programs_is_still_checked(machine, dialog_api):
    # owned by Chrome when the permit was given, by Notepad when the path would go in
    with guard.dialog_permit("777", r"C:\clip.mp4", machine.ident("500")):
        dialog_api.on_find_box = lambda: machine.owners.update({"777": "700"})
        assert fill(dialog_api, "777", r"C:\clip.mp4")["reason"] == "dialog_of_another_window"
    assert dialog_api.sent == []


def test_the_owner_changing_after_the_path_went_in_stops_ok(machine, dialog_api):
    with guard.dialog_permit("777", r"C:\clip.mp4", machine.ident("500")):
        dialog_api.on_text_in = lambda: machine.owners.update({"777": "501"})
        out = fill(dialog_api, "777", r"C:\clip.mp4")
    assert out["reason"] == "dialog_of_another_window" and out["filled"] is True and out["closed"] is False
    assert dialog_api.sent == [("set_text", r"C:\clip.mp4")], "OK was never pressed"


def test_another_process_now_showing_the_dialog_is_refused(machine, dialog_api):
    with guard.dialog_permit("777", r"C:\clip.mp4", machine.ident("500")):
        dialog_api.on_find_box = lambda: machine.procs.update({"777": ("PickerHost.exe", 78, 1600.0, PICKER)})
        assert fill(dialog_api, "777", r"C:\clip.mp4")["reason"] == "dialog_changed_since_the_permit"
    assert dialog_api.sent == []


def test_the_browser_window_restarting_under_the_same_handle_is_refused(machine, dialog_api):
    with guard.dialog_permit("777", r"C:\clip.mp4", machine.ident("500")):
        machine.procs["500"] = ("chrome.exe", 11, 2000.0, CHROME)
        assert fill(dialog_api, "777", r"C:\clip.mp4")["reason"].startswith("browser_window_changed:")
    assert dialog_api.sent == []


# ---- the desktop save tool --------------------------------------------------------------------------
def test_the_desktop_save_tool_does_not_fill_a_browser_owned_dialog(machine, monkeypatch, tmp_path):
    from app.files import workspace_policy
    from app.tools import desktop_save

    monkeypatch.setattr(workspace_policy, "can_write", lambda p: True)
    out = desktop_save._save_as({"path": str(tmp_path / "x.txt"), "window_handle": "777"})
    assert not out.success and out.error_type == "browser_through_browser_tools"


# ---- the browser upload route: chooses the dialog by its owner, for the task's own window ---------
@pytest.fixture
def route(machine, dialog_api, monkeypatch, tmp_path):
    """The upload route on the made-up machine: task bound to Chrome window 101 (pid 11);
    dialog 900 owned by it. Who shows the dialog is set per test."""
    from app.agent import safety
    from app.browser import task_binding
    from app.desktop import service as desktop
    from app.safety import action_authorization as aa
    from tests.unit.test_browser_target_binding_p0 import Desk, as_task

    desk = Desk(monkeypatch)
    desk.add("101", pid=11)
    desk.add("102", pid=11, title="Other - Google Chrome")
    # the machine's view of windows 101/102 and the dialog, for the guard
    machine.procs.update({"101": ("chrome.exe", 11, 1000.0, CHROME), "102": ("chrome.exe", 11, 1000.0, CHROME)})
    monkeypatch.setattr(window_identity, "SYSTEM", SimpleNamespace(window=machine._window,
                                                                  process_created=machine._created))
    # Desk fakes the route's owner reading; here it is the real one, on the machine's owners
    monkeypatch.setattr(rr, "_dialog_owner", lambda h: guard._dialog_owner_root(h))
    monkeypatch.setattr(rr, "_page_names", lambda h: None)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"0" * 4096)
    state = SimpleNamespace(desk=desk, clip=str(clip), dialog={"window_handle": "900", "class_name": "#32770",
                                                               "title": "開啟", "process_id": 0})
    monkeypatch.setattr(desktop, "execute", lambda cmd, payload=None: {"success": True, "windows": [state.dialog]})

    def start(task, *, agree=True, shown_by=("PickerHost.exe", 77, 1500.0, PICKER), owner="101"):
        machine.procs["900"] = shown_by
        machine.owners["900"] = owner
        state.dialog["process_id"] = shown_by[1]
        dialog_api.dialog = "900"
        as_task(task, "把這支影片上傳到 FB")
        assert rr._ensure_normal_window()["ok"]
        if agree:
            verdict = safety.evaluate("browser_upload_file", {"local_path": state.clip})
            assert aa.grant(task, verdict["authorization"], source="owner_confirmation", uses=3, void_on_input=False)
        assert task_binding.get(task_binding.task_key()).identity.hwnd == "101"

    state.start = start
    return state


def test_an_agreed_file_goes_into_a_picker_host_dialog_of_the_tasks_window(route, dialog_api):
    route.start("f-pick")
    out = rr._upload_image_uia({"local_path": route.clip}, "upload_file")
    assert out["success"] and dialog_api.sent == [("set_text", route.clip), ("ok_pressed", 56)]


def test_an_agreed_file_goes_into_a_chrome_child_process_dialog(route, dialog_api):
    # the 16:45 shape: before this repair the route took only the browser window's own process
    route.start("f-child", shown_by=("chrome.exe", 12, 1100.0, CHROME))
    out = rr._upload_image_uia({"local_path": route.clip}, "upload_file")
    assert out["success"] and dialog_api.sent[0] == ("set_text", route.clip)


def test_a_dialog_whose_owner_the_system_does_not_name_is_not_chosen(route, dialog_api):
    route.start("f-noowner", shown_by=("chrome.exe", 11, 1000.0, CHROME), owner="")
    out = rr._upload_image_uia({"local_path": route.clip}, "upload_file")
    assert not out["success"] and out["error_type"] == "file_dialog_not_open" and dialog_api.sent == []


def test_a_dialog_of_another_browser_window_is_not_chosen(route, dialog_api):
    route.start("f-other", owner="102")
    out = rr._upload_image_uia({"local_path": route.clip}, "upload_file")
    assert not out["success"] and dialog_api.sent == []


def test_the_tasks_agreement_does_not_travel_to_another_window(route, dialog_api):
    route.start("f-wrong")
    out = rr._desktop_file_dialog_upload(route.clip, "upload_file", owner_handle="102")
    assert out["error_type"] == "file_dialog_not_the_tasks_window" and dialog_api.sent == []


def test_a_refused_upload_then_the_desktop_tools_reach_nothing(route, dialog_api):
    route.start("f-refused", agree=False)
    out = rr._upload_image_uia({"local_path": route.clip}, "upload_file")
    assert not out["success"] and out["error_type"] == "not_authorized"
    # the fallbacks a model might try next
    assert fill(dialog_api, "900", route.clip)["reason"] == "browser_dialog_without_permit"
    for command, payload in (("type_text", {"text": route.clip, "window_handle": "900"}),
                             ("set_text", {"text": route.clip, "window_handle": "900"}),
                             ("press_key", {"key": "Enter", "window_handle": "900"})):
        assert worker._guard_refusal(command, payload)["error_type"] == "use_browser_tools", command
    assert worker._guard_refusal("focus_window", {"window_handle": "900"})["error_type"] == \
        "browser_through_browser_tools"
    assert dialog_api.sent == []
