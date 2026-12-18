"""Turns taken through the real UI have to reach the release gate.

Field evidence is only counted for a real client mode, and the web UI sent none —
so every turn taken there was invisible to the gate while the desktop orb's were
counted. Someone could have used that window all week and produced nothing.

The streaming path is the one the UI actually takes; the plain POST is its
fallback, so tagging one without the other would have fixed nothing for anyone
whose stream worked.
"""

from __future__ import annotations

from pathlib import Path

from app.runtime import quality_metrics

APP_JS = Path("app/static/app.js")


def test_both_web_chat_paths_declare_a_field_mode():
    source = APP_JS.read_text(encoding="utf-8")
    assert source.count('client_mode: "web"') == 2, "stream and fallback both need it"


def test_web_is_a_mode_the_gate_counts():
    assert "web" in quality_metrics._FIELD_EVIDENCE_MODES


def test_the_orb_still_declares_its_own_mode():
    orb = Path("app/orb/app.py").read_text(encoding="utf-8")
    assert 'client_mode: str = "fast"' in orb
    assert "voice_direct" in orb


def test_an_untagged_turn_is_not_counted_as_field_evidence():
    """The rule this depends on: a turn with no client mode must NOT count, or the
    benchmark script's own rows would contaminate the release evidence."""
    assert "" not in quality_metrics._FIELD_EVIDENCE_MODES
    assert "benchmark" not in quality_metrics._FIELD_EVIDENCE_MODES
