"""The sign-in / API-key window could not be moved and stayed on top of the page the
user had opened to get a key. Borderless dialogs now move by their title bar, and
opening a link from the sign-in window steps it aside.
"""

from __future__ import annotations

import pytest

tk = pytest.importorskip("tkinter")

import app.orb.app as orb  # noqa: E402


@pytest.fixture
def root():
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    r.withdraw()
    yield r
    r.destroy()


def _dialog(root):
    dlg = tk.Toplevel(root)
    dlg.overrideredirect(True)
    dlg.geometry("300x200+400+300")
    bar = tk.Frame(dlg, bg="#000", height=40)
    bar.pack(fill="x")
    title = tk.Label(bar, text="登入")
    title.pack(side="left")
    close = tk.Button(bar, text="✕")
    close.pack(side="right")
    dlg.update()
    return dlg, bar, title, close


def _drag(widget, dx, dy):
    x0, y0 = widget.winfo_rootx() + 5, widget.winfo_rooty() + 5
    widget.event_generate("<ButtonPress-1>", rootx=x0, rooty=y0, x=5, y=5)
    widget.event_generate("<B1-Motion>", rootx=x0 + dx, rooty=y0 + dy, x=5 + dx, y=5 + dy)
    widget.event_generate("<ButtonRelease-1>", rootx=x0 + dx, rooty=y0 + dy, x=5 + dx, y=5 + dy)
    widget.update()


def test_holding_the_title_bar_moves_the_window(root):
    dlg, bar, title, close = _dialog(root)
    orb._make_draggable(dlg, bar)
    dlg.after(60, lambda: None)
    for _ in range(10):
        dlg.update()
        dlg.after(10)
    start = (dlg.winfo_x(), dlg.winfo_y())
    _drag(title, -150, 120)
    assert (dlg.winfo_x(), dlg.winfo_y()) == (start[0] - 150, start[1] + 120)
    assert str(close.cget("cursor")) != "fleur", "the close button still closes"
    dlg.destroy()


def test_opening_a_link_from_the_sign_in_window_steps_it_aside(root, monkeypatch):
    opened = []
    monkeypatch.setattr(orb.webbrowser, "open", opened.append)
    dlg = tk.Toplevel(root)
    dlg.overrideredirect(True)
    dlg.attributes("-topmost", True)
    dlg.geometry("360x420+500+300")
    dlg.update()
    onboarding = orb.Onboarding.__new__(orb.Onboarding)
    onboarding.__dict__.update(dlg.__dict__)   # act on this real window
    orb.Onboarding._open(onboarding, "https://aistudio.google.com/apikey")
    dlg.update()
    assert opened == ["https://aistudio.google.com/apikey"]
    assert not dlg.attributes("-topmost")
    assert dlg.winfo_x() > dlg.winfo_screenwidth() - 360 - 40, "moved to the right edge"
    dlg.destroy()
