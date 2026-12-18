"""desktop_save_as answers Windows' 「確認另存新檔」 question with its own 「否」.

The diagnostic bdc3ee12 measured that question as a task dialog (DirectUIHWND > CtrlNotifySink >
Button) whose 「是(&Y)」 and 「否(&N)」 buttons BOTH have the control id 0, so looking the No up by
its id 7 never found it - the reason the second live run left the question unanswered. The button
is now found by its own label among the dialog's descendants; Yes is never pressed, and two or no
matching buttons press nothing. Offline: user32 is a stand-in, nothing reaches Windows."""

from __future__ import annotations

import ctypes

import pytest

from app.runtime import input_gate
from app.tools import desktop_save

QUESTION = 500
BUTTONS = {  # hwnd -> (class, label, visible)  - every one with id 0, as measured
    501: ("DirectUIHWND", "", True),
    502: ("CtrlNotifySink", "", True),
    503: ("Button", "是(&Y)", True),
    504: ("Button", "否(&N)", True),
}


class FakeUser32:
    def __init__(self, children):
        self.children = children
        self.posted: list = []

    def GetDlgItem(self, _handle, _id):
        return 0                                    # a task dialog's buttons have no id to find

    def IsWindowVisible(self, hwnd):
        return self.children.get(int(hwnd), ("", "", False))[2]

    def IsWindow(self, hwnd):
        return int(hwnd) in self.children

    def GetWindowTextW(self, hwnd, buf, _n):
        buf.value = self.children.get(int(hwnd), ("", "", False))[1]
        return len(buf.value)

    def GetClassNameW(self, hwnd, buf, _n):
        buf.value = self.children.get(int(hwnd), ("", "", False))[0]
        return len(buf.value)

    def EnumChildWindows(self, _handle, proc, _lparam):
        for hwnd in self.children:
            if not proc(hwnd, 0):
                break
        return True

    def PostMessageW(self, hwnd, msg, _w, _l):
        self.posted.append((int(hwnd), msg))
        return True


@pytest.fixture()
def fake(monkeypatch):
    def install(children):
        u = FakeUser32(children)
        monkeypatch.setattr(desktop_save, "_user32", lambda: u)
        return u
    monkeypatch.setattr(input_gate, "dispatch", lambda _k, _d, fn, **_: fn())
    return install


def test_the_no_of_a_task_dialog_is_found_by_its_label(fake):
    u = fake(dict(BUTTONS))
    assert desktop_save._press(str(QUESTION), desktop_save._IDNO, desktop_save._NO_LABEL) is True
    assert u.posted == [(504, desktop_save._BM_CLICK)]


def test_yes_is_never_pressed_for_a_no(fake):
    u = fake({503: ("Button", "是(&Y)", True)})
    assert desktop_save._press(str(QUESTION), desktop_save._IDNO, desktop_save._NO_LABEL) is False
    assert u.posted == []


def test_two_matching_buttons_press_nothing(fake):
    u = fake({504: ("Button", "否(&N)", True), 505: ("Button", "否", True)})
    assert desktop_save._press(str(QUESTION), desktop_save._IDNO, desktop_save._NO_LABEL) is False
    assert u.posted == []


def test_a_hidden_or_non_button_no_is_not_pressed(fake):
    u = fake({504: ("Button", "否(&N)", False), 506: ("Static", "否", True)})
    assert desktop_save._press(str(QUESTION), desktop_save._IDNO, desktop_save._NO_LABEL) is False
    assert u.posted == []


def test_the_id_is_still_used_when_the_dialog_has_one(fake, monkeypatch):
    u = fake({7: ("Button", "否(&N)", True)})
    monkeypatch.setattr(u, "GetDlgItem", lambda _h, i: 7 if i == desktop_save._IDNO else 0)
    assert desktop_save._press(str(QUESTION), desktop_save._IDNO, desktop_save._NO_LABEL) is True
    assert u.posted == [(7, desktop_save._BM_CLICK)]


def test_the_no_label_never_matches_yes():
    for yes in ("是(&Y)", "&Yes", "Yes", "取代", "確定"):
        assert not desktop_save._NO_LABEL.search(yes), yes
    for no in ("否(&N)", "&No", "No", "否"):
        assert desktop_save._NO_LABEL.search(no), no


def test_the_real_enumeration_callback_signature_is_accepted():
    """The callback is a real ctypes function: calling it the way Windows does must work."""
    proc = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
    assert proc(lambda _h, _l: 1)(None, None) == 1
