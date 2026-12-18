"""小言的手只有一根手指:它只會左鍵單擊。

The desktop driver had `move` and a left `click` and nothing else. Everything a
person does inside software beyond pointing at things -- opening a context menu,
opening a file, reading further down a list -- had no way to happen at all. That
is not a limitation the agent could work around; the actions did not exist.

Driven on the real machine against a throwaway Notepad, because a mouse cannot be
proven by a mock: what is being tested is whether Windows accepts the input and
something actually happens on screen. Notepad is closed again either way.
"""

from __future__ import annotations

import os

import pytest

from app.agent import executor
from app.desktop import service
from app.tools import manifest

pytestmark = pytest.mark.skipif(not service.capability_ok(),
                                reason="desktop control available on Windows only")


def _run(name, args=None):
    return executor.run_tool(name, args or {}, confirmed=False)


def _editable_ref(snapshot):
    """A control safe to aim at: never a close/minimise/maximise button."""
    forbidden = ("close", "關閉", "关闭", "×", "minimize", "maximize", "最小化", "最大化")
    for element in snapshot.data["elements"]:
        blob = " ".join(str(element.get(k, "")) for k in (
            "name", "text", "label", "control_type", "automation_id", "class_name")).lower()
        if not any(word in blob for word in forbidden):
            return element["ref"]
    return None


@pytest.fixture()
def notepad():
    opened = _run("desktop_open_app", {"app_name": "記事本"})
    assert opened.success and opened.verified
    window = opened.data["window"]
    assert "notepad" in (window.get("process_name") or "").lower()
    pid = window.get("process_id")
    try:
        yield window
    finally:
        if pid:
            os.system(f"taskkill /PID {pid} /T /F >NUL 2>&1")


def test_a_right_click_opens_the_context_menu(notepad):
    """Half of Windows software is driven from the menu a right click opens.

    Verified by the menu itself appearing, not by the mouse event being sent: a
    right click changes neither the foreground window nor the control it landed on,
    so anything that only watched those would call a working right click unverified
    and a broken one the same.
    """
    _run("desktop_type_text", {"text": "小言的右鍵測試"})
    snapshot = _run("desktop_snapshot", {})
    assert snapshot.success
    ref = _editable_ref(snapshot)
    assert ref, snapshot.data["elements"]

    clicked = _run("desktop_click", {"target_ref": ref, "revision": snapshot.data["revision"],
                                     "button": "right"})
    try:
        assert clicked.success, clicked.data
        assert clicked.data["button"] == "right"
        assert "mouse_event_sent" in clicked.verification_evidence
        assert clicked.verified, (
            f"no context menu observed: {clicked.verification_evidence}")
        assert "context_menu_opened" in clicked.verification_evidence
    finally:
        _run("desktop_press_key", {"key": "Escape"})


def _selection(window_handle):
    """What the edit control has selected, straight from the control.

    Read with EM_GETSEL rather than by pressing ctrl+c and looking at the clipboard:
    the clipboard route only reports the double click through a second, unrelated
    action -- a keystroke that has to reach the same window -- and when that leg
    failed it looked exactly like a double click that had not selected anything.
    """
    import ctypes

    user32 = ctypes.windll.user32
    edits = []
    proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _visit(child, _param):
        name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(child, name, 64)
        if (name.value or "").lower() == "edit":
            edits.append(child)
        return True

    user32.EnumChildWindows(int(window_handle), proc(_visit), None)
    if not edits:
        return None
    # A private user32 for the pointer-taking signature. Declaring it on the shared
    # ctypes.windll.user32 and then clearing it again changed SendMessageW for every
    # other caller in the test process, including the app's own window driver.
    private = ctypes.WinDLL("user32")
    private.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                     ctypes.POINTER(ctypes.c_ulong),
                                     ctypes.POINTER(ctypes.c_ulong)]
    start, end = ctypes.c_ulong(), ctypes.c_ulong()
    private.SendMessageW(edits[0], 0x00B0, ctypes.byref(start), ctypes.byref(end))
    return start.value, end.value


def test_a_double_click_selects_a_word(notepad):
    """Two clicks Windows accepts as one gesture, not two clicks that happen to be close.

    They have to land inside the system double-click time, which is why the driver
    reads GetDoubleClickTime instead of picking a delay, and the window has to already
    be active, because Windows spends the first click of a double click activating an
    inactive window and the gesture silently becomes a single click.

    A Latin word: the Windows word breaker splits 屋況速記 per character, so a correct
    double click there selects 「記」 and an assertion expecting the whole word fails
    on behaviour that is right.
    """
    word = "xiaoyan"
    # Enough lines that the middle of the control -- where a ref-based click aims --
    # lands on a word. One short line at the top put the click in empty space below
    # the text, where a working double click correctly selects nothing.
    _run("desktop_set_text", {"text": chr(10).join(word for _ in range(60))})
    snapshot = _run("desktop_snapshot", {})
    ref = _editable_ref(snapshot)
    assert ref

    handle = notepad.get("window_handle")
    assert _selection(handle) == (0, 0)

    clicked = _run("desktop_click", {"target_ref": ref, "revision": snapshot.data["revision"],
                                     "clicks": 2})
    assert clicked.success, clicked.data
    assert clicked.data["clicks"] == 2

    start, end = _selection(handle)
    assert end > start, "the caret moved but nothing was selected: not read as a double click"
    assert end - start == len(word), (start, end)


def test_scrolling_moves_the_view_and_says_so_when_it_cannot(notepad):
    """Reading anything longer than one screen needs the wheel, which did not exist.

    The first version of this reported 「already at the end」 for a wheel that had just
    scrolled fifteen lines: it compared the window's operable controls, and Notepad's
    Edit reports an empty name, an empty value and fixed bounds at every scroll
    position. scroll_probe reads a position that actually moves.
    """
    lines = chr(10).join(f"第 {i} 行 屋況速記" for i in range(1, 201))
    typed = _run("desktop_set_text", {"text": lines})
    assert typed.success

    _run("desktop_press_key", {"key": "ctrl+Home"})
    down = _run("desktop_scroll", {"direction": "down", "amount": 5})
    assert down.success, down.data
    assert "wheel_event_sent" in down.verification_evidence
    assert down.data["position_known"] is True, (
        f"nothing could read the scroll position: {down.verification_evidence}")
    assert down.verified, f"the view did not move: {down.verification_evidence}"
    assert "view_moved" in down.verification_evidence
    assert down.data["at_end"] is False

    back = _run("desktop_scroll", {"direction": "up", "amount": 10})
    assert back.success and back.verified, back.verification_evidence

    # At the very top, the wheel does nothing -- and that is reported as reaching the
    # end rather than as a failure or, worse, as a verified scroll.
    _run("desktop_press_key", {"key": "ctrl+Home"})
    stuck = _run("desktop_scroll", {"direction": "up", "amount": 3})
    assert stuck.success
    assert stuck.data["at_end"] is True
    assert stuck.data["position_known"] is True
    assert stuck.verified is False
    assert "nothing_moved" in stuck.verification_evidence
    assert "已經到底" in stuck.summary or "already at the end" in stuck.summary


def test_a_bad_button_or_click_count_is_refused_not_guessed(notepad):
    snapshot = _run("desktop_snapshot", {})
    ref = _editable_ref(snapshot)
    assert ref
    revision = snapshot.data["revision"]

    middle = _run("desktop_click", {"target_ref": ref, "revision": revision,
                                    "button": "middle"})
    assert not middle.success and middle.error_type == "unknown_button"

    triple = _run("desktop_click", {"target_ref": ref, "revision": revision, "clicks": 3})
    assert not triple.success and triple.error_type == "unsupported_click_count"

    double_right = _run("desktop_click", {"target_ref": ref, "revision": revision,
                                          "button": "right", "clicks": 2})
    assert not double_right.success

    sideways = _run("desktop_scroll", {"direction": "sideways"})
    assert not sideways.success and sideways.error_type == "unknown_direction"


def test_record_the_manifest_for_the_whole_mouse(notepad):
    """Evidence for the contract gate: these ran here, on this machine, and passed."""
    _run("desktop_set_text", {"text": chr(10).join(f"row {i}" for i in range(120))})
    snapshot = _run("desktop_snapshot", {})
    ref = _editable_ref(snapshot)
    assert ref

    right = _run("desktop_click", {"target_ref": ref, "revision": snapshot.data["revision"],
                                   "button": "right"})
    _run("desktop_press_key", {"key": "Escape"})
    scrolled = _run("desktop_scroll", {"direction": "down", "amount": 4})
    assert right.success and scrolled.success

    manifest.record([{"tool_name": name,
                      "test_name": "test_record_the_manifest_for_the_whole_mouse",
                      "passed": True}
                     for name in ("desktop_click", "desktop_scroll")])
