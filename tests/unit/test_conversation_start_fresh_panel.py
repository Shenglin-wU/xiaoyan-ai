"""「把我們的對話清空 但保留log」 reaches the screen.

The tool clears the conversation on the computer; the orb's panel and the web page must
empty too, or the owner sees the old conversation and is told it is gone.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.agent import tool_selection
from app.orb.app import ChatPanel
from app.tools import conversation_fresh


def _panel():
    cleared = []
    panel = SimpleNamespace(_has_convo=True, conv_id="orb")
    panel.msgs = SimpleNamespace(clear=lambda: cleared.append(1))
    return panel, cleared


def test_the_panel_empties_before_the_reply_is_shown():
    panel, cleared = _panel()
    ChatPanel.apply_fresh_start(panel, {"meta": {"start_fresh": "clear"}})
    assert cleared == [1] and panel._has_convo is False


def test_an_ordinary_reply_leaves_the_panel_alone():
    panel, cleared = _panel()
    for reply in ({"meta": {}}, {}, None, {"meta": {"start_fresh": "later"}}):
        ChatPanel.apply_fresh_start(panel, reply)
    assert cleared == [] and panel._has_convo is True


def test_the_reply_meta_carries_the_clearing_and_a_failed_one_does_not():
    ok = {"tool": "conversation_start_fresh", "success": True,
          "verification_evidence": ["start_fresh:clear", "history_after_clear:0"]}
    failed = dict(ok, success=False)
    assert conversation_fresh.meta_from_steps([ok]) == {"start_fresh": "clear"}
    assert conversation_fresh.meta_from_steps([failed]) == {}
    assert conversation_fresh.meta_from_steps([{"tool": "voice_switch", "success": True,
                                                "verification_evidence": ["start_fresh:clear"]}]) == {}


def test_the_model_always_has_it():
    assert "conversation_start_fresh" in tool_selection.CORE


def test_the_web_page_empties_too():
    from pathlib import Path

    js = (Path(__file__).resolve().parents[2] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "res.meta.start_fresh" in js and "applyFreshStart(res);" in js
