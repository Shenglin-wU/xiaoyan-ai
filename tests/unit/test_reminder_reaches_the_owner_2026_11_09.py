"""A reminder fired on time but only went into the closed panel, with voice replies off:
it reached nobody (live test on the installed 0.1.88, 2026-11-09)."""

from __future__ import annotations

import types

from app.orb import app as orb_app


def _orb(panel_state):
    opened = []
    fake = types.SimpleNamespace(
        panel=types.SimpleNamespace(state=lambda: panel_state,
                                    show_without_focus=lambda: opened.append(True)))
    return fake, opened


def test_a_reminder_with_the_panel_closed_opens_xiaoyan_s_own_panel():
    fake, opened = _orb("withdrawn")
    orb_app.Orb._call_the_owner(fake)
    assert opened == [True]


def test_with_the_panel_open_it_is_in_the_conversation_already():
    fake, opened = _orb("normal")
    orb_app.Orb._call_the_owner(fake)
    assert opened == []


def test_which_notices_call_the_owner():
    assert "reminder" in orb_app._CALLS_THE_OWNER and "routine_done" not in orb_app._CALLS_THE_OWNER
