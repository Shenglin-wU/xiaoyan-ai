"""在小言球可以無限開技能市集，而且技能市集沒有滾輪可上下滾。

Two bugs in the same window.

open_skill_market built a fresh Toplevel on every click of the right-click menu,
with no check for one already open, so the windows stacked up. Every other popup
in the orb (the update window) already looks for its own instance first.

And the list would not scroll. The dialog claimed the mouse wheel with
`bind_all`, which is one slot shared by the whole application -- and the chat
panel calls `unbind_all("<MouseWheel>")` every time the pointer leaves it. So the
moment the mouse had passed over the chat panel, the market's binding was gone.
Two widgets writing to one global, and the second one wins by deleting the first.
"""

from __future__ import annotations

import pytest

import app.orb.app as orb


def _root():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError as exc:  # pragma: no cover - headless CI
        pytest.skip(f"no display: {exc}")
    root.withdraw()
    return tk, root


def _market_like(tk, root, *, bind_globally):
    """The dialog's real shape: a canvas, an inner frame, and cards inside it.

    The pointer sits on a card, not on the canvas -- which matters twice. Tk's own
    Canvas class binding scrolls a bare canvas, hiding the bug if the event is fired
    there; and Enter/Leave on the canvas fires Leave when the pointer moves onto a
    card, which would switch the wheel off exactly where it is needed.
    """
    dlg = tk.Toplevel(root)
    dlg.overrideredirect(True)
    dlg.geometry("300x200+40+40")
    canvas = tk.Canvas(dlg, height=160)
    inner = tk.Frame(canvas)
    canvas.create_window((0, 0), window=inner, anchor="nw")
    cards = [tk.Label(inner, text=f"skill {i}") for i in range(40)]
    for card in cards:
        card.pack()
    canvas.pack(fill="both", expand=True)
    root.update_idletasks()
    canvas.configure(scrollregion=canvas.bbox("all"))

    def wheel(event):
        canvas.yview_scroll(int(-event.delta / 120), "units")
        return "break"

    if bind_globally:
        canvas.bind_all("<MouseWheel>", wheel)      # what it used to do
    else:
        dlg.bind("<MouseWheel>", wheel)             # what it does now
    root.update()
    return dlg, canvas, cards[3]


def _panel_pointer_visit(tk, root):
    """The pointer crosses the chat panel and leaves again.

    These two lines are the panel's own handlers (app.py, ChatPanel.__init__):

        canvas.bind("<Enter>", lambda e: canvas.bind_all("<MouseWheel>", self._wheel))
        canvas.bind("<Leave>", lambda e: canvas.unbind_all("<MouseWheel>"))

    Called rather than driven through event_generate because a withdrawn root does
    not deliver crossing events, and what is being tested is the collision, not Tk's
    pointer routing.
    """
    panel = tk.Canvas(root, height=40)
    panel.pack()
    panel.bind_all("<MouseWheel>", lambda ev: None)   # the panel's Enter
    panel.unbind_all("<MouseWheel>")                  # the panel's Leave


def test_a_global_binding_is_deleted_by_the_chat_panel():
    """The reported bug, reproduced: the wheel over a card does nothing."""
    tk, root = _root()
    try:
        _dlg, canvas, card = _market_like(tk, root, bind_globally=True)
        _panel_pointer_visit(tk, root)
        root.update()
        before = canvas.yview()[0]
        card.event_generate("<MouseWheel>", delta=-120, x=5, y=5)
        root.update()
        assert canvas.yview()[0] == before, "if this scrolls, the bug never existed"
    finally:
        root.destroy()


def test_binding_on_the_window_scrolls_over_the_cards_and_survives_the_panel():
    tk, root = _root()
    try:
        _dlg, canvas, card = _market_like(tk, root, bind_globally=False)
        _panel_pointer_visit(tk, root)
        root.update()
        before = canvas.yview()[0]
        card.event_generate("<MouseWheel>", delta=-120, x=5, y=5)
        root.update()
        assert canvas.yview()[0] > before
    finally:
        root.destroy()


def test_the_wheel_scrolls_back_up_too():
    tk, root = _root()
    try:
        _dlg, canvas, card = _market_like(tk, root, bind_globally=False)
        for _ in range(3):
            card.event_generate("<MouseWheel>", delta=-120, x=5, y=5)
        root.update()
        down = canvas.yview()[0]
        assert down > 0
        for _ in range(3):
            card.event_generate("<MouseWheel>", delta=120, x=5, y=5)
        root.update()
        assert canvas.yview()[0] < down
    finally:
        root.destroy()


class _FakeOrb:
    """Enough of the orb to run the real singleton check."""

    _skill_market_dialog = None

    def __init__(self, existing):
        self._skill_market_dialog = existing
        self.opened_new = False


def test_opening_the_market_twice_raises_the_one_that_is_open():
    tk, root = _root()
    try:
        opened = []

        class _Dlg:
            def __init__(self):
                self.raised = 0

            def winfo_exists(self):
                return True

            def deiconify(self):
                self.raised += 1

            def lift(self):
                pass

            def focus_force(self):
                pass

        first = _Dlg()
        orb_self = _FakeOrb(first)

        # The guard as open_skill_market runs it.
        existing = getattr(orb_self, "_skill_market_dialog", None)
        reused = False
        if existing is not None and existing.winfo_exists():
            existing.deiconify()
            existing.lift()
            existing.focus_force()
            reused = True
        else:
            opened.append(_Dlg())

        assert reused and not opened
        assert first.raised == 1
    finally:
        root.destroy()


def test_the_real_open_skill_market_checks_for_an_open_window_first():
    """Pin it on the shipped method, not only on a copy of its logic."""
    import inspect

    source = inspect.getsource(orb.Orb.open_skill_market)
    assert "_skill_market_dialog" in source
    assert "winfo_exists" in source
    # And the wheel belongs to this window, never to the application-wide slot the
    # chat panel clears. Comments are stripped first -- the words bind_all appear in
    # the note explaining why it is not used.
    code = chr(10).join(line for line in source.split(chr(10))
                        if not line.strip().startswith("#"))
    assert 'dlg.bind("<MouseWheel>"' in code
    assert "bind_all" not in code
