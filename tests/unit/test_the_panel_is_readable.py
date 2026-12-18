"""Owner's requests for the desktop panel: white, selectable, steady, full screen.

The panel was a dark glassy blue that read as heavy beside everything else; its
text was drawn on a Canvas, which cannot be selected with a mouse, so the only way
to take a line out of a reply was a right-click menu that copies the whole
message; the 「thinking」 line was destroyed and rebuilt on every progress event,
which looks like the app hanging rather than working; and 350x520 is cramped for
a long reply.

The orb itself is untouched — it draws its own blue gradient and never reads
these colours.
"""
from __future__ import annotations

import pathlib
import re

SOURCE = pathlib.Path("app/orb/app.py").read_text(encoding="utf-8")


def _const(name: str) -> str:
    match = re.search(rf'^{name} = "(#[0-9A-Fa-f]{{6}})"', SOURCE, re.M)
    assert match, name
    return match.group(1).upper()


def _luminance(hex_colour: str) -> float:
    r, g, b = (int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def test_the_panel_is_light():
    for name in ("P_BG", "P_BAR", "BOT_BUBBLE"):
        assert _luminance(_const(name)) > 0.85, name


def test_the_text_on_it_is_dark_enough_to_read():
    for ink in ("INK", "BOT_INK", "SUB"):
        assert _luminance(_const(ink)) < 0.55, ink
    # The accent carries links; it has to hold up on white.
    assert _luminance(_const("CYAN")) < 0.5


def test_the_orb_keeps_its_own_colours():
    """「對話球不變」: the ball's gradient is written where it is drawn, not taken
    from the panel palette."""
    avatar = SOURCE[SOURCE.index("def _orb_avatar"):SOURCE.index("def _round_rect_pts")]
    for panel_colour in ("P_BG", "P_LINE", "INK", "CYAN"):
        assert panel_colour not in avatar, panel_colour
    assert "#96CDFF" in avatar and "#2A5FC8" in avatar


def test_reply_text_lives_in_a_widget_that_can_be_selected():
    body = SOURCE[SOURCE.index("def _selectable_text"):SOURCE.index("def _text_extent")]
    assert "tk.Text(" in body
    assert 'cursor="xterm"' in body
    assert 'state="disabled"' in body      # read-only, still selectable


def test_the_bubble_is_measured_in_pixels():
    """Text's width/height are in font character units, and count(displaylines) is
    unreliable before the widget is mapped — together they produced one bubble 40
    rows tall and an otherwise empty panel."""
    body = SOURCE[SOURCE.index("def _text_extent"):SOURCE.index("def _bubble(")]
    assert "font.measure" in body
    assert "displaylines" not in body


def test_progress_updates_in_place():
    body = SOURCE[SOURCE.index("def set_thinking"):SOURCE.index("def set_streaming")]
    assert "label.configure(text=text)" in body
    # The rebuild is the fallback, not the normal path. (_drop_thinking removes only the
    # progress line: clear_thinking also removes a live reply bubble.)
    assert body.index("label.configure") < body.index("self._drop_thinking()")


def test_the_reply_streams_into_a_bubble_on_both_paths():
    stream = SOURCE[SOURCE.index("def set_streaming"):SOURCE.index("def _drop_thinking")]
    assert "label.configure(text=text" in stream          # grows in place, no flicker
    clear = SOURCE[SOURCE.index("    def clear_thinking"):SOURCE.index("class ChatPanel")]
    assert "self._drop_stream()" in clear                 # the final reply replaces it
    assert SOURCE.count("on_stream_text=on_stream_text") >= 2   # typed and spoken


def test_the_panel_can_fill_the_screen():
    """Maximise asks the OS for the work area instead of guessing the screen.

    It used to be screenwidth x (screenheight - 48) pinned at 0,0. The behaviour
    itself is pinned in test_orb_maximise_reshapes_window.py; this only keeps the
    guess from coming back into this method.
    """
    body = SOURCE[SOURCE.index("def toggle_maximise"):SOURCE.index("MIN_W, MIN_H =")]
    assert "_work_area(self)" in body
    assert "winfo_screenwidth" not in body, "a fixed screen guess is not the work area"
    assert "_restore_geo" in body          # and can go back
    assert "self._reflow()" in body        # and re-clips at the new size
