"""The chat window: replies and link chips must be readable on the light panel, and
restoring earlier conversations must not scroll once per message.
"""

from __future__ import annotations

import pytest

tk = pytest.importorskip("tkinter")

import app.orb.app as orb  # noqa: E402


def _luminance(hex_color: str) -> float:
    rgb = [int(hex_color.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_link_chips_are_readable_and_replies_stand_out():
    assert _contrast(orb.CYAN, orb.CHIP_BG) >= 4.5, "blue link text on its chip"
    assert _contrast(orb.BOT_INK, orb.BOT_BUBBLE) >= 7, "reply text on its bubble"
    assert _contrast(orb.BOT_BUBBLE, orb.P_BG) > 1.1, "the fill alone separates it"
    # No bubble carries an outline: only the reply had one, so the panel showed
    # lines in some places and not in others.
    assert orb._edge_for(orb.BOT_BUBBLE) == orb.BOT_BUBBLE
    assert orb._edge_for("#1E6FE0") == "#1E6FE0"


@pytest.fixture
def root():
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    r.withdraw()
    yield r
    r.destroy()


def test_restoring_thirty_messages_scrolls_once(root):
    chat = orb.BubbleChat(root, orb.P_BG)
    chat.pack(fill="both", expand=True)
    root.update()
    moves = []
    real = chat.canvas.yview_moveto
    chat.canvas.yview_moveto = lambda f: (moves.append(f), real(f))
    chat.begin_batch()
    chat.add("— 以前的對話 —", "sys")
    for i in range(15):
        chat.add(f"問題 {i}", "you")
        chat.add(f"回答 {i}", "bot", chips=[("🔗 來源", "https://example.com")])
    assert moves == [], "nothing scrolls while the history is built"
    chat.end_batch()
    assert moves == [1.0], "shown once, at the bottom"
    assert len(chat.inner.winfo_children()) == 31
