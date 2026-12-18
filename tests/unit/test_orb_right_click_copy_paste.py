"""Right-click copy / paste in the orb (owner, 2026-10-15).

The reply's words fill almost the whole bubble and only the bubble's canvas had a menu,
so a right-click on the text did nothing; the input box had no menu at all.
"""

from __future__ import annotations

import app.orb.app as orb


class _Menu:
    last = None

    def __init__(self, *a, **k):
        self.items = []
        _Menu.last = self

    def add_command(self, label, command=None, state="normal"):
        self.items.append((label, state, command))

    def add_separator(self):
        pass

    def tk_popup(self, x, y):
        self.popped = (x, y)


class _Entry:
    def __init__(self, selected=False, clip="貼上的字"):
        self.handlers, self.generated = {}, []
        self.selected, self.clip = selected, clip

    def bind(self, seq, fn):
        self.handlers[seq] = fn

    def selection_present(self):
        return self.selected

    def clipboard_get(self):
        if not self.clip:
            raise RuntimeError("empty")
        return self.clip

    def event_generate(self, name):
        self.generated.append(name)

    def focus_set(self):
        pass

    def select_range(self, a, b):
        self.generated.append("select_all")

    def icursor(self, i):
        pass


class _Ev:
    x_root = y_root = 10

    def __init__(self, widget=None):
        self.widget = widget


def _labels(menu):
    return {label: state for label, state, _ in menu.items}


def test_the_input_box_has_cut_copy_paste_select_all(monkeypatch):
    monkeypatch.setattr(orb.tk, "Menu", _Menu)
    e = _Entry(selected=True)
    orb._edit_menu(e)
    assert e.handlers["<Button-3>"](_Ev()) == "break"
    assert _labels(_Menu.last) == {"剪下": "normal", "複製": "normal", "貼上": "normal", "全選": "normal"}
    dict((l, c) for l, _s, c in _Menu.last.items)["貼上"]()
    assert e.generated == ["<<Paste>>"]


def test_nothing_selected_and_nothing_copied_greys_out_what_cannot_work(monkeypatch):
    monkeypatch.setattr(orb.tk, "Menu", _Menu)
    e = _Entry(selected=False, clip="")
    orb._edit_menu(e)
    e.handlers["<Button-3>"](_Ev())
    labels = _labels(_Menu.last)
    assert labels["剪下"] == labels["複製"] == labels["貼上"] == "disabled"
    assert labels["全選"] == "normal"


class _Text:
    def __init__(self, picked):
        self.picked = picked

    def get(self, a, b):
        if not self.picked:
            raise RuntimeError("no selection")
        return self.picked


class _Chat:
    _copy_menu = orb.BubbleChat._copy_menu
    _to_clipboard = orb.BubbleChat._to_clipboard

    def __init__(self):
        self.clip = ""

    def clipboard_clear(self):
        self.clip = ""

    def clipboard_append(self, t):
        self.clip += t


def test_a_right_click_on_the_words_offers_the_selection_and_the_whole_message(monkeypatch):
    monkeypatch.setattr(orb.tk, "Menu", _Menu)
    chat = _Chat()
    chat._copy_menu(_Ev(_Text("其中一句")), "整則訊息的內容")
    items = {label: cmd for label, _s, cmd in _Menu.last.items}
    assert set(items) == {"複製選取的文字", "複製整則訊息"}
    items["複製選取的文字"]()
    assert chat.clip == "其中一句"
    items["複製整則訊息"]()
    assert chat.clip == "整則訊息的內容"


def test_without_a_selection_only_the_whole_message_is_offered(monkeypatch):
    monkeypatch.setattr(orb.tk, "Menu", _Menu)
    _Chat()._copy_menu(_Ev(_Text("")), "整則訊息")
    assert [label for label, _s, _c in _Menu.last.items] == ["複製整則訊息"]
