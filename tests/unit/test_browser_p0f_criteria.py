"""P0f: the desktop tools may not get around the browser's checks (criteria
docs/Xiaoyan_Browser_P0f_Criteria_20261202.md, cases D1-D23).

Offline: the windows, their programs, what is in front and every acting command are this
file's own. No real window is read or touched and no input is sent.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agent import loop, safety
from app.browser import runtime_router as rr
from app.browser import task_binding, window_choice, window_identity
from app.browser.window_identity import WindowIdentity
from app.safety import action_authorization as aa
from app.safety import browser_desktop_guard as guard
from tests.unit.test_browser_p0c_criteria import launches  # noqa: F401 - a fixture
from tests.unit.test_browser_p0d_criteria import NOTEPAD, OWN, screen  # noqa: F401 - `screen` is a fixture
from tests.unit.test_browser_p0e_criteria import MIN, Where
from tests.unit.test_browser_target_binding_p0 import (  # noqa: F401 - `desk` is a fixture
    CHROME, as_task, ask_and_say_yes, desk, find_button, in_another_task, press)

ROOT = Path(__file__).resolve().parents[2]
_ACTING = ("focus_window", "bring_to_front", "restore_foreground", "open_app", "open_path", "close_window",
           "type_text", "set_text", "press_key", "click", "drag", "scroll")


class Desktop:
    """The desktop worker with made-up windows. 500 and 501 are two Chrome windows with
    the same title, 600 Chrome's file dialog, 700 Notepad, 710 Notepad's Save dialog, 999 a
    window whose program cannot be read. Every acting command is replaced by a recorder;
    `then_in_front` lets a command bring a window forward, as a taskbar click would."""

    def __init__(self, monkeypatch):
        from app.desktop import worker

        self.worker = worker
        self.windows = {
            "500": {"process_name": "chrome.exe", "class_name": "Chrome_WidgetWin_1", "title": "Facebook - Google Chrome"},
            "501": {"process_name": "chrome.exe", "class_name": "Chrome_WidgetWin_1", "title": "Facebook - Google Chrome"},
            "600": {"process_name": "chrome.exe", "class_name": "#32770", "title": "開啟"},
            "700": {"process_name": "notepad.exe", "class_name": "Notepad", "title": "筆記 - 記事本"},
            "710": {"process_name": "notepad.exe", "class_name": "#32770", "title": "另存新檔"},
            "999": {"process_name": "", "class_name": "", "title": "？"},
        }
        self.front, self.working, self.sent, self.then_in_front = "700", "", [], {}
        monkeypatch.setattr(worker.win, "window_info", lambda h: {"window_handle": str(h), **self.windows.get(str(h), {})})
        monkeypatch.setattr(worker.win, "get_foreground",
                            lambda: {"window_handle": self.front, **self.windows.get(self.front, {})})
        monkeypatch.setattr(worker.win, "exists", lambda h: str(h) in self.windows)
        monkeypatch.setattr(worker.win, "find_window", self._find)
        monkeypatch.setattr(worker, "working_window", lambda: {"handle": self.working} if self.working else {})
        monkeypatch.setattr(worker, "_working_window_in_front", lambda: None)
        monkeypatch.setattr(worker, "_resolve_app", lambda name: {
            "chrome": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            "google chrome": r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs\Google Chrome.lnk",
            "microsoft edge": "msedge.exe", "記事本": "notepad.exe", "line": r"C:\Users\x\LINE.lnk",
        }.get(str(name).strip().lower()))
        monkeypatch.setitem(worker._ORIGIN, "window_handle", None)
        for name in _ACTING:
            monkeypatch.setitem(worker._COMMANDS, name, self._recorder(name))

    def _find(self, title=None, process_name=None, handle=None):
        for h, w in self.windows.items():
            if title and str(title).lower() in w["title"].lower():
                return {"window_handle": h, **w}
        for h, w in self.windows.items():
            if process_name and w["process_name"] and str(process_name).lower() in w["process_name"]:
                return {"window_handle": h, **w}
        return None

    def _recorder(self, name):
        def run(payload):
            self.sent.append((name, dict(payload)))
            if name in self.then_in_front:
                self.front = self.then_in_front[name]
            return {"success": True, "verified": True, "window": {"window_handle": self.front}}
        return run

    def run(self, command: str, **payload) -> dict:
        return self.worker.execute(command, payload)

    def names(self) -> list[str]:
        return [n for n, _p in self.sent]


@pytest.fixture
def desktop(monkeypatch):
    return Desktop(monkeypatch)


def refused(out: dict, reason: str) -> bool:
    return (not out["success"] and out["error_type"] == reason and out.get("executed") is False
            and out.get("do_not_switch_tools") is True)


# ---- D1-D3: no desktop command brings a browser forward ----------------------------------------
@pytest.mark.parametrize("command,payload", [
    ("focus_window", {"window_handle": "500"}), ("bring_to_front", {"window_handle": "500"}),
    ("focus_window", {"title": "Facebook"}), ("bring_to_front", {"process_name": "chrome.exe"}),
    ("bring_to_front", {"process_name": "chrome"}), ("focus_window", {"window_handle": "600"}),
    ("bring_to_front", {"title": "Google Chrome"}),
])
def test_D1_a_desktop_tool_does_not_bring_a_browser_window_forward(desktop, command, payload):
    out = desktop.run(command, **payload)
    assert refused(out, "browser_through_browser_tools") and desktop.sent == []


@pytest.mark.parametrize("name", ["Chrome", "chrome", "chrome.exe", "Google Chrome", "瀏覽器", "Microsoft Edge",
                                  "msedge.exe", "Firefox", "谷歌瀏覽器", "Edge"])
def test_D2_a_browser_is_not_opened_or_started_by_desktop_open_app(desktop, name):
    out = desktop.run("open_app", app_name=name)
    assert refused(out, "browser_through_browser_tools") and desktop.sent == []


def test_D2_another_programs_name_never_brings_a_browser_window_forward(desktop, monkeypatch):
    """「LINE」 matched a Chrome window titled 「LINE - Google Chrome」 and focused it."""
    w = desktop.worker
    desktop.windows["502"] = {"process_name": "chrome.exe", "class_name": "Chrome_WidgetWin_1",
                              "title": "LINE - Google Chrome"}
    monkeypatch.setattr(w.win, "find_window", lambda **kw: (
        {"window_handle": "502", **desktop.windows["502"]} if kw.get("title") == "LINE" else None))
    assert w._find_existing_app_window("LINE", r"C:\Users\x\LINE.lnk", "line.lnk") is None
    monkeypatch.setattr(w.win, "find_window", lambda **kw: (
        {"window_handle": "700", **desktop.windows["700"]} if kw.get("title") == "記事本" else None))
    assert w._find_existing_app_window("記事本", "notepad.exe", "")["window_handle"] == "700"


def test_D3_restoring_the_window_before_never_brings_a_browser_back(desktop):
    desktop.worker._ORIGIN["window_handle"] = "500"
    assert refused(desktop.run("restore_foreground"), "browser_through_browser_tools")
    assert refused(desktop.run("restore_foreground", window_handle="501"), "browser_through_browser_tools")
    desktop.worker._ORIGIN["window_handle"] = "700"
    assert desktop.run("restore_foreground")["success"] and desktop.names() == ["restore_foreground"]


# ---- D4, D5: judged on the window as it is when the command runs; unreadable is refused --------
def test_D4_a_handle_that_now_belongs_to_a_browser_is_refused(desktop):
    assert desktop.run("focus_window", window_handle="700")["success"]
    desktop.windows["700"] = dict(desktop.windows["500"])       # the number is now a Chrome window's
    assert refused(desktop.run("focus_window", window_handle="700"), "browser_through_browser_tools")
    assert refused(desktop.run("bring_to_front", window_handle="700"), "browser_through_browser_tools")
    desktop.front = "700"
    assert desktop.run("press_key", key="Enter")["error_type"] == "use_browser_tools"
    assert desktop.names() == ["focus_window"]


def test_D5_a_window_whose_program_cannot_be_read_gets_nothing(desktop):
    assert refused(desktop.run("focus_window", window_handle="999"), "window_owner_unknown")
    assert refused(desktop.run("bring_to_front", window_handle="12345"), "window_owner_unknown")
    desktop.front = "999"
    for command, payload in (("press_key", {"key": "Enter"}), ("type_text", {"text": "x"}),
                             ("set_text", {"text": "x"})):
        assert refused(desktop.run(command, **payload), "window_owner_unknown"), command
    desktop.front = "700"
    desktop.worker._REGISTRY._window_handle = "999"
    assert refused(desktop.run("click", target_ref="d1", revision=1), "window_owner_unknown")
    assert desktop.sent == []


# ---- D6: no input into any window of a browser, its file dialog included ----------------------
@pytest.mark.parametrize("command,payload", [
    ("type_text", {"text": r"C:\Users\x\Desktop\護照.jpg"}), ("set_text", {"text": r"C:\clip.mp4"}),
    ("press_key", {"key": "Enter"}), ("press_key", {"key": "Alt+O"}), ("click", {"target_ref": "d1", "revision": 1}),
])
def test_D6_the_browsers_file_dialog_is_not_typed_into_or_pressed(desktop, command, payload):
    desktop.front = desktop.working = "600"
    desktop.worker._REGISTRY._window_handle = "600"
    out = desktop.run(command, **payload)
    assert not out["success"] and out["error_type"] == "use_browser_tools" and desktop.sent == []


def test_D6_typing_aimed_at_the_dialog_by_handle_with_notepad_in_front_is_refused(desktop):
    desktop.front = desktop.working = "700"
    assert desktop.run("type_text", text=r"C:\clip.mp4", window_handle="600")["error_type"] == "use_browser_tools"
    assert desktop.sent == []


# ---- D7: keys that switch windows or open a launcher -------------------------------------------
@pytest.mark.parametrize("key", ["Win+R", "win", "Win", "Win+1", "Win+Shift+3", "Win+S", "Win+Tab", "Win+X",
                                 "Win+T", "Alt+Tab", "Alt+Shift+Tab", "Alt+Esc", "Ctrl+Esc"])
def test_D7_a_key_that_switches_windows_or_opens_a_launcher_is_not_pressed(desktop, key):
    for front in ("700", "500"):
        desktop.front = front
        assert refused(desktop.run("press_key", key=key), "switch_or_launch_key"), (key, front)
    assert desktop.sent == []


@pytest.mark.parametrize("key", ["volume_up", "media_play_pause", "Win+D", "Win+E", "Win+Shift+S"])
def test_D7_volume_media_and_other_win_keys_still_go(desktop, key):
    desktop.front = "500"
    assert desktop.run("press_key", key=key)["success"] and desktop.names() == ["press_key"]


# ---- D8: a drag is not dropped onto another program ----------------------------------------------
def _drag_on(monkeypatch, worker, under: str):
    rec = {"bounds": {"left": 0, "top": 0, "right": 10, "bottom": 10}}
    monkeypatch.setattr(worker._REGISTRY, "resolve", lambda ref, rev: (dict(rec), "ok"))
    monkeypatch.setattr(worker, "_control_now", lambda r: (r, None))
    monkeypatch.setattr(worker, "_looks_like_close_control", lambda r: False)
    monkeypatch.setattr(worker, "_window_under", lambda x, y: int(under) if under else 0)
    dragged = []
    monkeypatch.setattr(worker.input_controller, "drag_screen", lambda *a: dragged.append(a) or {"success": True})
    monkeypatch.setattr(worker.snap, "read_operable_controls", lambda h, max_controls=120: ([], None))
    monkeypatch.setattr(worker.time, "sleep", lambda s: None)
    return dragged


@pytest.mark.parametrize("under", ["500", "999", ""])
def test_D8_a_drop_onto_a_browser_or_an_unreadable_window_is_refused(desktop, monkeypatch, under):
    w = desktop.worker
    w._REGISTRY._window_handle = "700"
    dragged = _drag_on(monkeypatch, w, under)
    out = w._drag({"from_ref": "d1", "to_ref": "d2", "revision": 1})
    assert refused(out, "drop_on_another_window") and dragged == []


def test_D8_a_drop_within_the_program_goes(desktop, monkeypatch):
    w = desktop.worker
    w._REGISTRY._window_handle = "700"
    dragged = _drag_on(monkeypatch, w, "700")
    assert w._drag({"from_ref": "d1", "to_ref": "d2", "revision": 1})["success"] and len(dragged) == 1


# ---- D9-D11: a browser window a desktop command brought forward ---------------------------------
def _two_on_screen(desk, screen):
    desk.add("500", pid=11, title="Facebook - Google Chrome")
    desk.add("501", pid=22, created=2000, title="Facebook - Google Chrome")


def test_D9_a_browser_window_a_desktop_command_brought_forward_is_not_chosen(desk, screen, desktop, launches):
    _two_on_screen(desk, screen)
    task = as_task("f-d9", "打開 YouTube")
    desktop.front = "700"
    desktop.worker._REGISTRY._window_handle = "700"
    desktop.then_in_front["click"] = "500"          # a taskbar button, as far as anyone can tell
    assert desktop.run("click", target_ref="d1", revision=1)["success"]
    screen.show("500", "501", front="500")
    out = rr.execute("snapshot", {})
    assert not out["success"] and out["error_type"] == rr.FRONTED_BY_DESKTOP and "自己用桌面工具" in out["error_message"]
    assert task_binding.get(task) is None and desk.current == "" and launches == []
    # D11: a new request starts clean - the owner has had the screen in front of them since
    task_binding.new_request(task)
    assert rr.execute("snapshot", {})["success"] and task_binding.get(task).identity.hwnd == "500"


def test_D9_whatever_command_did_it_and_in_another_request_or_task_it_is_not_held(desk, screen, desktop):
    _two_on_screen(desk, screen)
    as_task("f-d9b")
    desktop.then_in_front["open_path"] = "501"      # a page opened in the default browser
    desktop.run("open_path", path=r"C:\Users\x\Desktop\報告.html")
    assert guard.brought_forward_by_desktop("501", "f-d9b") and not guard.brought_forward_by_desktop("500", "f-d9b")
    assert not guard.brought_forward_by_desktop("501", "someone-else")
    # a window that only LOOKS the same - the number reused by a restarted browser - is not it
    desk.windows["501"]["created"] = 9999
    assert not guard.brought_forward_by_desktop("501", "f-d9b")


def test_D9_reads_and_ordinary_programs_mark_nothing(desk, screen, desktop):
    _two_on_screen(desk, screen)
    as_task("f-d9c")
    desktop.front = "500"                            # the owner's browser in front all along
    desktop.run("scroll", direction="down")
    desktop.then_in_front["open_app"] = "700"
    desktop.run("open_app", app_name="記事本")
    assert not guard.brought_forward_by_desktop("500", "f-d9c")


def test_D10_a_task_already_working_in_that_window_keeps_it(desk, screen, desktop):
    _two_on_screen(desk, screen)
    screen.show("500", "501", front="500")
    task = as_task("f-d10")
    assert rr.execute("snapshot", {})["success"] and task_binding.get(task).identity.hwnd == "500"
    desktop.front = "700"
    desktop.worker._REGISTRY._window_handle = "700"
    desktop.then_in_front["click"] = "500"
    desktop.run("click", target_ref="d1", revision=1)
    assert rr.execute("snapshot", {})["success"] and desk.current == "500"


# ---- D1 with P0e: a refusal for a minimised window is not undone by switching tools ------------
def test_D1_after_the_minimised_window_is_refused_the_desktop_tools_cannot_bring_it_out(desk, screen, desktop,
                                                                                       monkeypatch, launches):
    _two_on_screen(desk, screen)
    where = Where(monkeypatch)
    where.of["500"] = MIN
    screen.show("500", "501", front=NOTEPAD)
    task = as_task("f-d1-p0e")
    first = rr.execute("snapshot", {})
    assert not first["success"] and first["error_type"] == window_choice.AMBIGUOUS
    for command, payload in (("bring_to_front", {"process_name": "chrome.exe"}), ("focus_window", {"window_handle": "500"}),
                             ("open_app", {"app_name": "Chrome"}), ("press_key", {"key": "Win+1"}),
                             ("press_key", {"key": "Alt+Tab"})):
        out = desktop.run(command, **payload)
        assert not out["success"] and out["do_not_switch_tools"], command
    assert desktop.sent == [] and task_binding.get(task) is None and launches == []
    assert loop._refused_for_the_window([{"tool": "browser_snapshot", "error_type": first["error_type"]}])


# ---- D12: two windows with the same title ---------------------------------------------------------
def test_D12_focusing_by_a_title_two_chrome_windows_share_touches_neither(desktop):
    for payload in ({"title": "Facebook - Google Chrome"}, {"title": "Facebook"}):
        assert refused(desktop.run("focus_window", **payload), "browser_through_browser_tools")
        assert refused(desktop.run("bring_to_front", **payload), "browser_through_browser_tools")
    assert desktop.sent == []


# ---- D13-D15: a path into a browser's file dialog ----------------------------------------------
@pytest.fixture
def dialogs(monkeypatch):
    """600 is a browser's dialog owned by window 500, shown by the browser's own process; 710
    another program's. The identity of 500, and of the process showing 600, are read from
    `ident` (a permit keeps which process showed the dialog, 2026-12-02)."""
    state = SimpleNamespace(ident={"500": (11, 1000, CHROME), "600": (11, 1000, CHROME)})
    monkeypatch.setattr(guard, "program_of", lambda h: {"600": guard.BROWSER, "710": guard.OTHER}.get(str(h), guard.UNKNOWN))
    monkeypatch.setattr(guard, "_dialog_owner_root", lambda h: {"600": "500"}.get(str(h), ""))

    def window(h):
        got = state.ident.get(str(h))
        return None if got is None else {"process_id": got[0], "process_path": got[2], "title": "t"}

    monkeypatch.setattr(window_identity, "SYSTEM", SimpleNamespace(
        window=window, process_created=lambda pid: next((c for p, c, _e in state.ident.values() if p == pid), 0)))
    return state


def test_D13_no_permit_no_fill(dialogs):
    assert guard.dialog_fill_refusal("600", r"C:\clip.mp4")["reason"] == "browser_dialog_without_permit"
    assert guard.dialog_fill_refusal("12345", r"C:\clip.mp4")["reason"] == "browser_dialog_without_permit"
    assert guard.dialog_fill_refusal("710", r"C:\notes.txt") is None, "another program's dialog is not this rule's"


def test_D14_a_permit_for_something_else_is_no_permit(dialogs):
    mine = WindowIdentity("500", 11, 1000, CHROME)
    with guard.dialog_permit("600", r"C:\clip.mp4", mine):
        assert guard.dialog_fill_refusal("600", r"C:\other.mp4")["reason"] == "browser_dialog_without_permit"
        assert guard.dialog_fill_refusal("601", r"C:\clip.mp4")["reason"] == "browser_dialog_without_permit"
        dialogs.ident["500"] = (11, 2000, CHROME)                  # the browser restarted under the same number
        assert guard.dialog_fill_refusal("600", r"C:\clip.mp4")["reason"] == "browser_window_changed:process_restarted"
    dialogs.ident["500"] = (11, 1000, CHROME)
    with guard.dialog_permit("600", r"C:\clip.mp4", WindowIdentity("501", 11, 1000, CHROME)):
        dialogs.ident["501"] = (11, 1000, CHROME)
        assert guard.dialog_fill_refusal("600", r"C:\clip.mp4")["reason"] == "dialog_of_another_window"
    assert guard.dialog_fill_refusal("600", r"C:\clip.mp4")["reason"] == "browser_dialog_without_permit", \
        "the permit ends with its block"


def test_D15_the_permit_for_this_dialog_this_file_this_window_lets_it_through(dialogs, monkeypatch):
    with guard.dialog_permit("600", r"C:\clip.mp4", WindowIdentity("500", 11, 1000, CHROME)):
        assert guard.dialog_fill_refusal("600", r"C:\clip.mp4") is None


def test_D13_fill_file_dialog_stops_before_it_touches_the_dialog(dialogs, monkeypatch):
    from app.desktop.drivers import windows_uia

    touched = []
    fake = SimpleNamespace(IsWindow=lambda h: True,
                           GetDlgItem=lambda *a: touched.append("GetDlgItem") or 0,
                           FindWindowExW=lambda *a: touched.append("FindWindowExW") or 0,
                           SendMessageW=lambda *a: touched.append("SendMessageW") or 0,
                           PostMessageW=lambda *a: touched.append("PostMessageW") or 0)
    monkeypatch.setattr(windows_uia, "_dialog_user32", lambda: fake)
    out = windows_uia.fill_file_dialog("600", r"C:\clip.mp4")
    assert out == {"filled": False, "closed": False, "reason": "browser_dialog_without_permit"} and touched == []
    monkeypatch.setattr(windows_uia, "_save_dialog_name_box", lambda d: None)
    with guard.dialog_permit("600", r"C:\clip.mp4", WindowIdentity("500", 11, 1000, CHROME)):
        assert windows_uia.fill_file_dialog("600", r"C:\clip.mp4")["reason"] == "file_name_box_not_found"
    assert "GetDlgItem" in touched, "with the permit it went on to look for the file-name box"


# ---- D16: the upload route holds the permit, and only for what was agreed ---------------------
def _upload(desk, tmp_path, monkeypatch, task, *, owner="101", agree=True):
    from app.desktop import service as desktop
    from app.desktop.drivers import windows_uia as driver

    desk.add("101", pid=11)
    as_task(task, "把這支影片上傳到 FB")
    assert rr._ensure_normal_window()["ok"]
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"0" * 4096)
    if agree:
        verdict = safety.evaluate("browser_upload_file", {"local_path": str(clip)})
        assert aa.grant(task, verdict["authorization"], source="owner_confirmation", uses=3, void_on_input=False)
    dialog = {"window_handle": "900", "class_name": "#32770", "title": "開啟", "process_id": 11}
    desk.dialog_owners["900"] = owner
    monkeypatch.setattr(desktop, "execute", lambda cmd, payload=None: {"success": True, "windows": [dialog]})
    monkeypatch.setattr(guard, "program_of", lambda h: guard.BROWSER)
    monkeypatch.setattr(guard, "_dialog_owner_root", lambda h: owner)
    # the process showing dialog 900 (the browser's own here), as a permit keeps it
    monkeypatch.setattr(guard, "_dialog_process", lambda h: (11, 1000) if str(h) == "900" else None)
    filled = []

    def fill(handle, path, **_k):
        why = guard.dialog_fill_refusal(str(handle), str(path))
        filled.append((str(handle), path, why))
        return why or {"filled": True, "closed": True}

    monkeypatch.setattr(driver, "fill_file_dialog", fill)
    monkeypatch.setattr(rr, "_page_names", lambda h: None)
    return str(clip), filled


def test_D16_an_agreed_file_goes_into_the_dialog_of_the_tasks_own_window(desk, tmp_path, monkeypatch):
    path, filled = _upload(desk, tmp_path, monkeypatch, "f-d16")
    out = rr._upload_image_uia({"local_path": path}, "upload_file")
    assert out["success"] and filled == [("900", path, None)]


def test_D16_a_file_nobody_agreed_to_reaches_no_dialog(desk, tmp_path, monkeypatch):
    path, filled = _upload(desk, tmp_path, monkeypatch, "f-d16b", agree=False)
    out = rr._upload_image_uia({"local_path": path}, "upload_file")
    assert not out["success"] and out["error_type"] == "not_authorized" and filled == []


def test_D16_without_the_route_the_same_dialog_is_not_filled(desk, tmp_path, monkeypatch):
    from app.desktop.drivers import windows_uia as driver

    path, filled = _upload(desk, tmp_path, monkeypatch, "f-d16c")
    assert driver.fill_file_dialog("900", path)["reason"] == "browser_dialog_without_permit"


def test_D17_save_as_is_not_for_a_browser(desktop, tmp_path, monkeypatch):
    from app.files import workspace_policy
    from app.tools import desktop_save

    monkeypatch.setattr(workspace_policy, "can_write", lambda p: True)
    asked = []
    monkeypatch.setattr(desktop_save.service, "execute", lambda cmd, payload=None: asked.append(cmd) or {})
    for handle in ("500", "600", "999"):
        out = desktop_save._save_as({"path": str(tmp_path / "page.html"), "window_handle": handle})
        assert not out.success and out.error_type == "browser_through_browser_tools", handle
    assert asked == []
    monkeypatch.setattr(desktop_save, "_window", lambda h: None)
    out = desktop_save._save_as({"path": str(tmp_path / "notes.txt"), "window_handle": "700"})
    assert out.error_type == "window_not_found" and asked == ["focus_window"], "Notepad is still saved as before"


# ---- D18: browser_bring_to_front touches only the task's own window -----------------------------
def test_D18_bring_to_front_checks_the_tasks_window_by_reading_and_never_by_title(monkeypatch):
    from app.agent import operation_visibility_controller as ovc
    from app.desktop import service as desktop
    from app.desktop.drivers import windows_uia
    from app.tools import browser

    monkeypatch.setattr(ovc, "should_bring", lambda *a, **k: {"bring": True, "reason": ""})
    routed = []
    monkeypatch.setattr(browser.runtime_router, "execute",
                        lambda action, payload, timeout=15: routed.append(action) or
                        {"success": True, "handle": "501", "window_title": "Facebook - Google Chrome"})
    monkeypatch.setattr(desktop, "execute", lambda *a, **k: pytest.fail("the desktop tools were asked to front a window"))
    front = {"window_handle": "501", "title": "Facebook - Google Chrome", "process_name": "chrome.exe"}
    monkeypatch.setattr(windows_uia, "get_foreground", lambda: dict(front))
    out = browser._bring_to_front({})
    assert out.success and out.verified and out.data["foreground"] and routed == ["bring_to_front"]
    front["window_handle"] = "500"                    # another Chrome window, same title, is in front
    out = browser._bring_to_front({})
    assert out.success and not out.verified and not out.data["foreground"]
    assert routed == ["bring_to_front"] * 3, "one more try, through the same route, for the same window"


def test_D18_the_router_says_which_window_it_brought_forward(desk, screen):
    desk.add("101", pid=11)
    as_task("f-d18")
    out = rr.execute("bring_to_front", {})
    assert out["handle"] == "101"


# ---- D19: an agreement is for one task and one browser press, never a desktop tool -------------
def test_D19_an_agreement_does_not_carry_to_another_task_or_to_the_desktop_tools(desk, desktop):
    desk.add("500", pid=11)
    aa.confirm("facebook", "王經理")
    task = as_task("f-d19")
    ref = find_button()
    ask_and_say_yes(task, ref)
    desktop.front = desktop.working = "500"
    assert desktop.run("press_key", key="Enter")["error_type"] == "use_browser_tools"
    desktop.worker._REGISTRY._window_handle = "500"
    assert desktop.run("click", target_ref="d1", revision=1)["error_type"] == "use_browser_tools"
    other = in_another_task("f-d19-other", lambda: press(ref))
    assert not other["success"] and desk.clicks == []
    assert desktop.sent == []
    assert press(ref)["success"] and len(desk.clicks) == 1, "the task's own press, once"


# ---- D20: ordinary desktop work goes on ----------------------------------------------------------
def test_D20_notepad_is_opened_focused_typed_into_and_saved_as_before(desktop):
    desktop.front = desktop.working = "700"
    desktop.worker._REGISTRY._window_handle = "700"
    steps = [("open_app", {"app_name": "記事本"}), ("open_app", {"app_name": "LINE"}),
             ("focus_window", {"window_handle": "700"}), ("bring_to_front", {"title": "記事本"}),
             ("type_text", {"text": "你好"}), ("set_text", {"text": "你好"}), ("press_key", {"key": "Ctrl+S"}),
             ("press_key", {"key": "Enter"}), ("click", {"target_ref": "d1", "revision": 1}),
             ("scroll", {"direction": "down"})]
    for command, payload in steps:
        assert desktop.run(command, **payload)["success"], command
    desktop.front = desktop.working = "710"                   # Notepad's own Save dialog
    desktop.worker._REGISTRY._window_handle = "710"
    assert desktop.run("type_text", text=r"C:\Users\x\notes.txt")["success"]
    assert desktop.run("press_key", key="Enter")["success"]
    assert len(desktop.sent) == len(steps) + 2


# ---- D21: navigation through the browser route, not around it -----------------------------------
def test_D21_opening_a_page_goes_through_the_tasks_window_and_not_through_the_run_box(desk, screen, desktop,
                                                                                    monkeypatch):
    desk.add("500", pid=11)
    screen.show("500", front="500")
    task = as_task("f-d21", "打開 YouTube")
    opened, own = [], []
    monkeypatch.setattr(rr.uia, "open_url", lambda h, url, **k: opened.append((str(h), url)) or
                        {"success": True, "navigated_to": url})
    monkeypatch.setattr(rr, "_reuse_our_front_tab", lambda h, url: None)
    monkeypatch.setattr(rr, "_note_opened_tab", lambda *a, **k: None)
    # Owner's choice A (2026-12-04): asked to open a site, the task opens a window of its own
    # (520, through the browser's own command line - stood in here) instead of using the one
    # in front (500), and that window becomes the task's bound window. Pages then open in the
    # bound window as before; the run box and the desktop launch stay refused below.
    from app.browser import job_window, work_window
    from app.browser import windows_uia_bridge as bridge

    monkeypatch.setattr(job_window, "open_window", lambda **kw: own.append(kw["url"]) or {
        "ok": True, "handle": "520", "new_count": 1, "exe": CHROME})
    monkeypatch.setattr(window_identity, "read", lambda h: WindowIdentity(str(h), 11, 1000, CHROME.lower()))
    monkeypatch.setattr(bridge, "tab_items_for_window", lambda h: {"elements": [{"selected": True, "tab_id": "t520"}]})
    monkeypatch.setattr(bridge, "address_bar_url", lambda h: {"url": "https://www.youtube.com/"})
    monkeypatch.setattr(work_window, "_LOAD_WAIT_S", 0.3)
    monkeypatch.setattr(rr, "_bound_window_lost", lambda me, bound: (None, {"browser": "chrome"}))
    monkeypatch.setattr(rr, "_maximize_normal_window", lambda h: {})
    try:
        out = rr.execute("open_url", {"url": "https://www.youtube.com/"})
        assert out["success"] and out["opened_in"] == "work_window"
        assert own == ["https://www.youtube.com/"] and opened == []          # 500 untouched
        assert task_binding.get(task).identity.hwnd == "520"
        assert rr.execute("open_url", {"url": "https://www.youtube.com/feed"})["success"]
        assert opened == [("520", "https://www.youtube.com/feed")] and own == ["https://www.youtube.com/"]
    finally:
        work_window.reset_for_tests()
    desktop.front = "700"
    assert refused(desktop.run("press_key", key="Win+R"), "switch_or_launch_key")
    assert refused(desktop.run("open_app", app_name="chrome.exe"), "browser_through_browser_tools")
    assert desktop.sent == []


# ---- D22: the fixed 「open Chrome」 route ------------------------------------------------------
@pytest.mark.parametrize("said", ["打開 Chrome", "幫我打開瀏覽器", "開啟 Microsoft Edge", "打開谷歌瀏覽器", "open chrome"])
def test_D22_opening_a_browser_is_not_a_fixed_desktop_route(monkeypatch, said):
    from app.agent import direct_local_tasks as dlt

    monkeypatch.setattr(dlt.registry, "dispatch", lambda *a, **k: pytest.fail("desktop_open_app was called"))
    assert dlt._open_app(said) is None


def test_D22_other_programs_still_open_through_the_fixed_route(monkeypatch):
    from app.agent import direct_local_tasks as dlt

    called = []
    monkeypatch.setattr(dlt.registry, "dispatch", lambda name, args: called.append((name, args)) or
                        SimpleNamespace(success=True, verified=True, summary="", error_message="", error_type=""))
    assert dlt._open_app("打開記事本")["meta"]["reason"] == "direct_open_app"
    assert called == [("desktop_open_app", {"app_name": "記事本"})]


# ---- D23: a refusal about the window is not something to work around ---------------------------
def test_D23_the_model_is_told_and_the_retry_nudges_stand_down():
    for reason in ("browser_window_ambiguous", "browser_window_not_on_desktop", "browser_window_unverifiable",
                   rr.FRONTED_BY_DESKTOP, "browser_through_browser_tools", "use_browser_tools",
                   "switch_or_launch_key", "window_owner_unknown", "browser_dialog_without_permit"):
        assert loop._refused_for_the_window([{"tool": "x", "error_type": reason}]), reason
    assert not loop._refused_for_the_window([{"tool": "browser_click", "error_type": "element_not_found"}])
    assert "瀏覽器只用瀏覽器工具" in loop.SYSTEM_PROMPT and "不要換工具" in loop.SYSTEM_PROMPT
    assert "Chrome、Word" not in loop.SYSTEM_PROMPT, "the line that sent the model to desktop_open_app for Chrome"
    for reason in ("browser_through_browser_tools", "switch_or_launch_key", "window_owner_unknown"):
        assert guard.refusal(reason)["do_not_switch_tools"] is True


def test_D23_every_new_reason_stops_a_browser_action_before_it_reaches_a_window():
    assert set(window_choice.NO_CHOICE) | {rr.FRONTED_BY_DESKTOP} <= set(rr._NO_WINDOW_FOR_THIS_TASK)  # noqa: SLF001


# ---- the guard's own words ------------------------------------------------------------------
@pytest.mark.parametrize("text,is_browser", [
    ("Chrome", True), ("chrome.exe", True), (r"C:\Program Files\Google\Chrome\Application\chrome.exe", True),
    ("Google Chrome.lnk", True), ("msedge", True), ("Microsoft Edge", True), ("Firefox", True),
    ("瀏覽器", True), ("Opera", True), ("記事本", False), ("LINE", False), ("Knowledge Base", False),
    ("Operations Manager", False), ("Bravery.exe", False), ("notepad.exe", False), ("", False)])
def test_what_names_a_browser(text, is_browser):
    assert guard.names_a_browser(text) is is_browser
