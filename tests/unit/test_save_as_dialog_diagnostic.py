"""The Save As diagnostic (scripts/save_as_dialog_diagnostic.py) is prepared, not run: offline
checks only - it prepares one read-only synthetic file per method, refuses to run without its own approval,
asks no AI model, and never sends Yes."""

from __future__ import annotations

import importlib.util
import json
import os

import pytest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("save_as_dialog_diagnostic", ROOT / "scripts" / "save_as_dialog_diagnostic.py")
diag = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(diag)
SOURCE = (ROOT / "scripts" / "save_as_dialog_diagnostic.py").read_text(encoding="utf-8")


def _writable(run_dir):
    for name in diag.SOURCES.values():
        p = run_dir / "test_files" / name
        if p.exists():
            os.chmod(p, 0o666)


def test_prepare_makes_one_read_only_synthetic_source_per_method_and_nothing_else(tmp_path):
    run_dir = tmp_path / "diag"
    assert diag.prepare(run_dir) == 0
    names = sorted(p.name for p in (run_dir / "test_files").iterdir())
    assert names == sorted(diag.SOURCES.values()) and len(set(names)) == 2
    for name in names:
        src = run_dir / "test_files" / name
        assert src.read_bytes() == diag.SOURCE_TEXT.encode("utf-8")
        assert not os.access(src, os.W_OK)
    plan = json.loads((run_dir / "plan.json").read_text(encoding="utf-8"))
    assert plan["ai_models_used"] == 0 and plan["scope"] == diag.SCOPE
    assert set(plan["sources"]) == {"A", "B"} and set(plan["outputs"]) == {"A", "B"}
    _writable(run_dir)


def test_run_refuses_without_its_own_unused_approval(tmp_path):
    run_dir = tmp_path / "diag"
    diag.prepare(run_dir)
    assert diag.run(run_dir) == 2
    (run_dir / "approval.json").write_text(json.dumps({"scope": "xiaoyan_autonomous_visual_notepad_live",
                                                       "state": "unused"}), encoding="utf-8")
    assert diag.run(run_dir) == 2                                 # another scope's approval is not this one
    _writable(run_dir)


def test_run_refuses_a_writable_source_before_any_input(tmp_path, monkeypatch):
    run_dir = tmp_path / "diag"
    diag.prepare(run_dir)
    os.chmod(run_dir / "test_files" / diag.SOURCES["B"], 0o666)
    (run_dir / "approval.json").write_text(json.dumps({"scope": diag.SCOPE, "state": "unused", "only": "B"}),
                                           encoding="utf-8")
    monkeypatch.setattr(diag.base, "_use_run_data", lambda _d: None)
    monkeypatch.setattr(diag.base, "_quiet_for", lambda _s: pytest.fail("checked input before the files"))
    assert diag.run(run_dir) == 3
    rec = json.loads((run_dir / "record.json").read_text(encoding="utf-8"))
    assert rec["not_started"] == "source_missing_or_writable_or_outputs_present" and rec["only"] == "B"
    assert json.loads((run_dir / "approval.json").read_text(encoding="utf-8"))["state"] == "used"
    _writable(run_dir)


def test_each_method_gets_its_own_notepad_and_the_question_is_answered_by_its_no():
    assert "for tag in variants:" in SOURCE and "subprocess.Popen([NOTEPAD, str(sources[tag])])" in SOURCE
    assert "close_notepad(proc)" in SOURCE                           # closed before the next method
    assert "desktop_save._press(str(question), desktop_save._IDNO, desktop_save._NO_LABEL)" in SOURCE
    assert "a_dialog_was_already_open" in SOURCE                    # never type behind a leftover question


def test_no_ai_is_asked_and_yes_is_never_sent():
    for word in ("generate_once", "streamGenerateContent", "desktop_look", "router", "handle_chat"):
        assert word not in SOURCE, word
    assert 'press_key("alt+y")' not in SOURCE and 'press_key("y")' not in SOURCE
    assert "GetDlgItem(dialog, 6)" not in SOURCE and "_IDYES" not in SOURCE and "IDYES" not in SOURCE
    assert 'keyboard.press_key("escape")' in SOURCE
