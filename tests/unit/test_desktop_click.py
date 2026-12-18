import pytest

from app.desktop import worker
from app.safety import browser_desktop_guard
from app.tools import desktop as desktop_tools


@pytest.fixture(autouse=True)
def _these_windows_are_ordinary_programs(monkeypatch):
    """The made-up windows here (handles like 「hwnd-1」) have no program a test could read;
    since P0f an unreadable window gets no input at all. These tests are about clicking a
    program's controls, so their windows are an ordinary program's. Whose window it is - a
    browser's, or one that cannot be read - is tested in test_browser_p0f_criteria.py."""
    monkeypatch.setattr(browser_desktop_guard, "program_of", lambda handle: browser_desktop_guard.OTHER)


def test_desktop_click_uses_ref_and_rejects_stale(monkeypatch):
    worker._REGISTRY.store("hwnd-1", [{
        "class_name": "Button",
        "text": "OK",
        "enabled": True,
        "visible": True,
        "bounds": {"left": 10, "top": 20, "right": 30, "bottom": 40},
    }])
    rev = worker._REGISTRY.revision
    clicks = []

    monkeypatch.setattr(worker.win, "get_foreground",
                        lambda: {"window_handle": "hwnd-1", "title": "Test"})
    monkeypatch.setattr(worker.input_controller, "click_screen",
                        lambda x, y: clicks.append((x, y)) or {"success": True})
    still_there = [{"class_name": "Button", "text": "OK", "enabled": True, "visible": True,
                    "bounds": {"left": 10, "top": 20, "right": 30, "bottom": 40}}]
    monkeypatch.setattr(worker.snap, "read_operable_controls", lambda *a, **k: (still_there, "test"))

    stale = worker.execute("click", {"target_ref": "d1", "revision": rev - 1})
    assert stale["success"] is False
    assert stale["error_type"] == "stale_element_ref"

    ok = worker.execute("click", {"target_ref": "d1", "revision": rev})
    assert ok["success"] is True and ok["verified"] is False
    assert ok["needs_new_snapshot"] is True
    assert clicks == [(20, 30)]
    assert "mouse_event_sent" in ok["verification_evidence"]


def test_desktop_click_verifies_real_window_change(monkeypatch):
    worker._REGISTRY.store("hwnd-1", [{
        "class_name": "Button", "text": "開啟", "enabled": True, "visible": True,
        "bounds": {"left": 10, "top": 20, "right": 30, "bottom": 40},
    }])
    rev = worker._REGISTRY.revision
    # The window in front is 「Before」 until the click lands, 「After」 from then on - read as
    # often as anyone asks (the worker also looks before and after every command, P0f F5).
    clicked = []
    monkeypatch.setattr(worker.win, "get_foreground", lambda: (
        {"window_handle": "hwnd-2", "title": "After"} if clicked else {"window_handle": "hwnd-1", "title": "Before"}))
    reads = iter([[{"class_name": "Button", "text": "開啟", "enabled": True, "visible": True,
                    "bounds": {"left": 10, "top": 20, "right": 30, "bottom": 40}}]])
    monkeypatch.setattr(worker.snap, "read_operable_controls",
                        lambda *a, **k: (next(reads, []), "test"))
    monkeypatch.setattr(worker.input_controller, "click_screen", lambda x, y: clicked.append(1) or {"success": True})

    result = worker.execute("click", {"target_ref": "d1", "revision": rev})

    assert result["verified"] is True
    assert "foreground_changed" in result["verification_evidence"]


def test_desktop_click_verifies_target_received_focus(monkeypatch):
    worker._REGISTRY.store("hwnd-focus", [{
        "class_name": "Edit", "text": "Message", "enabled": True, "visible": True,
        "bounds": {"left": 10, "top": 20, "right": 110, "bottom": 50},
    }])
    rev = worker._REGISTRY.revision
    states = iter([
        [{"class_name": "Edit", "text": "Message", "enabled": True,
          "visible": True, "focused": False,
          "bounds": [10, 20, 110, 50]}],
        [{"class_name": "Edit", "text": "Message", "enabled": True,
          "visible": True, "focused": False,
          "bounds": [10, 20, 110, 50]}],
        [{"class_name": "Edit", "text": "Message", "enabled": True,
          "visible": True, "focused": True,
          "bounds": [10, 20, 110, 50]}],
    ])
    monkeypatch.setattr(worker.win, "get_foreground",
                        lambda: {"window_handle": "hwnd-focus", "title": "Chat"})
    monkeypatch.setattr(worker.snap, "read_operable_controls",
                        lambda *a, **k: (next(states), "uia_tree"))
    monkeypatch.setattr(worker.input_controller, "click_screen",
                        lambda x, y: {"success": True})

    result = worker.execute("click", {"target_ref": "d1", "revision": rev})

    assert result["verified"] is True
    assert "target_received_focus" in result["verification_evidence"]


def test_desktop_click_does_not_accept_raw_coordinates():
    r = worker.execute("click", {"x": 1, "y": 2})
    assert r["success"] is False
    assert r["error_type"] == "missing_target_ref"


def test_desktop_click_refuses_close_control(monkeypatch):
    worker._REGISTRY.store("hwnd-close", [{
        "class_name": "Button",
        "text": "關閉",
        "enabled": True,
        "visible": True,
        "bounds": {"left": 10, "top": 20, "right": 30, "bottom": 40},
    }])
    rev = worker._REGISTRY.revision
    clicks = []
    monkeypatch.setattr(worker.input_controller, "click_screen",
                        lambda x, y: clicks.append((x, y)) or {"success": True})

    r = worker.execute("click", {"target_ref": "d1", "revision": rev})
    assert r["success"] is False
    assert r["error_type"] == "close_control_forbidden"
    assert clicks == []


def test_desktop_click_does_not_treat_textbox_x_substring_as_close(monkeypatch):
    worker._REGISTRY.store("hwnd-text", [{
        "class_name": "TextBox",
        "control_type": "Edit",
        "text": "",
        "enabled": True,
        "visible": True,
        "bounds": {"left": 10, "top": 20, "right": 30, "bottom": 40},
    }])
    rev = worker._REGISTRY.revision
    clicks = []
    monkeypatch.setattr(worker.win, "get_foreground",
                        lambda: {"window_handle": "hwnd-text", "title": "Test"})
    monkeypatch.setattr(worker.input_controller, "click_screen",
                        lambda x, y: clicks.append((x, y)) or {"success": True})
    monkeypatch.setattr(worker.snap, "read_operable_controls", lambda *a, **k: ([{
        "class_name": "TextBox", "control_type": "Edit", "text": "", "enabled": True, "visible": True,
        "bounds": {"left": 10, "top": 20, "right": 30, "bottom": 40}}], "test"))

    r = worker.execute("click", {"target_ref": "d1", "revision": rev})
    assert r["success"] is True
    assert clicks == [(20, 30)]


def test_desktop_click_refuses_bare_x_close_control(monkeypatch):
    worker._REGISTRY.store("hwnd-x", [{
        "class_name": "Button",
        "name": "X",
        "enabled": True,
        "visible": True,
        "bounds": {"left": 10, "top": 20, "right": 30, "bottom": 40},
    }])
    rev = worker._REGISTRY.revision
    clicks = []
    monkeypatch.setattr(worker.input_controller, "click_screen",
                        lambda x, y: clicks.append((x, y)) or {"success": True})

    r = worker.execute("click", {"target_ref": "d1", "revision": rev})
    assert r["success"] is False
    assert r["error_type"] == "close_control_forbidden"
    assert clicks == []


def test_desktop_launch_supports_windows_protocols(monkeypatch):
    launched = []
    monkeypatch.setattr(worker.sys, "platform", "win32")
    monkeypatch.setattr("os.startfile", lambda spec: launched.append(spec), raising=False)

    worker._launch("ms-settings:sound")
    worker._launch("shell:Downloads")

    assert launched == ["ms-settings:sound", "shell:Downloads"]


def test_desktop_resolves_common_settings_and_folders():
    assert worker._resolve_app("麥克風設定") == "ms-settings:privacy-microphone"
    assert worker._resolve_app("下載資料夾") == "shell:Downloads"
    assert worker._resolve_app("本機") == "explorer.exe"
    assert worker._resolve_app("檔案管理") == "explorer.exe"
    assert worker._resolve_app("終端機") == "wt.exe"


def test_desktop_open_path_blocks_executable_files(tmp_path):
    script = tmp_path / "run.bat"
    script.write_text("echo no", encoding="utf-8")

    result = desktop_tools._open_path({"path": str(script)})

    assert result.success is False
    assert result.error_type == "executable_open_blocked"


def test_desktop_open_path_dispatches_safe_document(monkeypatch, tmp_path):
    doc = tmp_path / "report.txt"
    doc.write_text("hello", encoding="utf-8")
    calls = []

    def fake_execute(command, payload=None):
        calls.append((command, payload))
        return {"success": True, "verified": True, "verification_evidence": ["matching_window_observed"],
                "window": {"title": "report.txt"}}

    monkeypatch.setattr(desktop_tools.service, "execute", fake_execute)

    result = desktop_tools._open_path({"path": str(doc)})

    assert result.success is True
    assert result.verified is True
    assert calls == [("open_path", {"path": str(doc.resolve())})]


def test_desktop_open_app_focuses_existing_window_without_relaunch(monkeypatch):
    launched = []
    existing = {
        "window_handle": "hwnd-line",
        "title": "LINE",
        "process_name": "LINE.exe",
        "class_name": "Chrome_WidgetWin_1",
    }

    monkeypatch.setattr(worker, "_resolve_app", lambda app_name: r"C:\Users\U\AppData\LINE.lnk")
    monkeypatch.setattr(worker, "_launch", lambda spec: launched.append(spec))
    monkeypatch.setattr(worker.win, "find_window", lambda **kwargs: existing)
    monkeypatch.setattr(worker.win, "get_foreground", lambda: existing)
    monkeypatch.setattr(worker, "_focus_until_foreground",
                        lambda handle: {"ok": True, "foreground": existing})

    result = worker._open_app({"app_name": "LINE"})

    assert result["success"] is True
    assert result["verified"] is True
    assert result["already_running"] is True
    assert result["window"]["window_handle"] == "hwnd-line"
    assert result["verification_evidence"] == ["existing_window_focused"]
    assert launched == []


# ---- the control is found again just before the click (UIA identity fix, 2026-11-28) ----

def _one_button(monkeypatch, text="儲存", aid=""):
    worker._REGISTRY.store("hwnd-r", [{"class_name": "Button", "text": text, "automation_id": aid,
                                       "enabled": True, "visible": True,
                                       "bounds": {"left": 10, "top": 20, "right": 30, "bottom": 40}}])
    clicks = []
    monkeypatch.setattr(worker.win, "get_foreground", lambda: {"window_handle": "hwnd-r", "title": "T"})
    monkeypatch.setattr(worker.input_controller, "click_screen",
                        lambda x, y: clicks.append((x, y)) or {"success": True})
    return worker._REGISTRY.revision, clicks


def _reads(monkeypatch, *controls):
    monkeypatch.setattr(worker.snap, "read_operable_controls", lambda *a, **k: (list(controls), "test"))


def _btn(text, box=(10, 20, 30, 40), aid=""):
    return {"class_name": "Button", "text": text, "automation_id": aid, "enabled": True, "visible": True,
            "bounds": {"left": box[0], "top": box[1], "right": box[2], "bottom": box[3]}}


def test_a_save_replaced_by_delete_in_the_same_place_is_not_clicked(monkeypatch):
    rev, clicks = _one_button(monkeypatch, "儲存")
    _reads(monkeypatch, _btn("刪除"))
    r = worker.execute("click", {"target_ref": "d1", "revision": rev})
    assert r["success"] is False and r["error_type"] == "stale_element_ref"
    assert clicks == []


def test_a_control_gone_since_the_snapshot_is_not_clicked(monkeypatch):
    rev, clicks = _one_button(monkeypatch, "儲存")
    _reads(monkeypatch)
    r = worker.execute("click", {"target_ref": "d1", "revision": rev})
    assert r["success"] is False and r["needs_new_snapshot"] is True
    assert clicks == []


def test_a_control_that_moved_is_clicked_where_it_is_now(monkeypatch):
    rev, clicks = _one_button(monkeypatch, "儲存")
    _reads(monkeypatch, _btn("儲存", (110, 120, 130, 140)))
    r = worker.execute("click", {"target_ref": "d1", "revision": rev})
    assert clicks == [(120, 130)]


def test_two_of_the_same_name_neither_in_its_place_is_refused(monkeypatch):
    rev, clicks = _one_button(monkeypatch, "刪除")
    _reads(monkeypatch, _btn("刪除", (110, 120, 130, 140)), _btn("刪除", (210, 220, 230, 240)))
    r = worker.execute("click", {"target_ref": "d1", "revision": rev})
    assert r["success"] is False and r["error_type"] == "ambiguous_element"
    assert clicks == []


def test_two_of_the_same_name_the_one_in_its_place_is_clicked(monkeypatch):
    rev, clicks = _one_button(monkeypatch, "刪除")
    _reads(monkeypatch, _btn("刪除"), _btn("刪除", (210, 220, 230, 240)))
    worker.execute("click", {"target_ref": "d1", "revision": rev})
    assert clicks == [(20, 30)]


def test_an_unnamed_control_is_only_itself_at_its_own_place(monkeypatch):
    rev, clicks = _one_button(monkeypatch, "")
    _reads(monkeypatch, _btn("", (110, 120, 130, 140)))
    r = worker.execute("click", {"target_ref": "d1", "revision": rev})
    assert r["success"] is False and clicks == []


def test_an_automation_id_must_still_match(monkeypatch):
    rev, clicks = _one_button(monkeypatch, "儲存", aid="save")
    _reads(monkeypatch, _btn("儲存", aid="delete"))
    r = worker.execute("click", {"target_ref": "d1", "revision": rev})
    assert r["success"] is False and clicks == []
