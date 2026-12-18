"""「他有對話文字會被切掉」: a reply drawn while the panel was wider kept that width
when the panel went back, and its right side and time were cut off. relayout()
only re-wrapped the grey status lines; it now draws the bubbles again."""
from __future__ import annotations

import pytest

tk = pytest.importorskip("tkinter")

import app.orb.app as orb  # noqa: E402

TEXT = "BOSS，我一直都在線上喔！隨時聽候您的差遣，今天還有什麼想了解或需要我幫忙操作的嗎？"


@pytest.fixture
def panel(monkeypatch):
    monkeypatch.setattr(orb, "_AVATAR_CACHE", {})
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    top = tk.Toplevel(root)
    top.overrideredirect(True)
    top.W = 1200
    top.geometry("1200x400-4000-4000")
    chat = orb.BubbleChat(top, orb.P_BG)
    chat.pack(fill="both", expand=True)
    top.update()
    yield top, chat
    root.destroy()


def _width(row):
    return row.winfo_children()[0].winfo_reqwidth()


def test_a_wide_bubble_is_redrawn_when_the_panel_narrows(panel):
    top, chat = panel
    row = chat.add(TEXT, "bot")
    top.update()
    wide = _width(row)
    top.W = 350
    top.geometry("350x400")
    top.update()
    chat.relayout()
    top.update()
    assert _width(row) < wide and _width(row) <= 350


def test_a_bubble_already_the_right_width_is_left_alone(panel):
    top, chat = panel
    row = chat.add(TEXT, "you")
    top.update()
    first = row.winfo_children()[0]
    chat.relayout()
    assert row.winfo_children()[0] is first


def test_rich_replies_are_redrawn_too(panel):
    top, chat = panel
    row = chat.add("", "bot", rich=[("title", "今天台股"), ("text", TEXT)])
    top.update()
    wide = _width(row)
    top.W = 350
    top.geometry("350x400")
    top.update()
    chat.relayout()
    top.update()
    assert _width(row) < wide


def _texts_in(row):
    found = []

    def walk(w):
        if w.winfo_class() == "Text":
            found.append(w.get("1.0", "end").strip())
        for child in w.winfo_children():
            walk(child)
    walk(row)
    return found


def test_a_structured_reply_can_be_selected(panel):
    """「現在怎麼沒有辦法圈選我們對話內的文字?」: replies with structure were drawn as
    canvas text, which cannot be selected with the mouse."""
    top, chat = panel
    top.W = 350
    top.geometry("350x500")
    top.update()
    row = chat.add("", "bot", rich=[("title", "今天台股"), ("text", TEXT), ("check", "台積電 +35 元")])
    top.update()
    # One widget for the whole card (2026-11-09): a drag crosses every line of it.
    texts = _texts_in(row)
    assert len(texts) == 1 and all(part in texts[0] for part in ("今天台股", TEXT, "台積電 +35 元"))
    assert row.winfo_children()[0].winfo_reqwidth() <= 350
