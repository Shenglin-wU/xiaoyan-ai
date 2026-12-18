"""The start instruction the GUI evaluation runner shows the owner follows the ACTIVE scope
(test-harness correction, 2026-11-30): the held-out run showed the G1-G8 line asking for a
mouse movement after a beep, though the held-out set has no planned owner stop.

Offline: nothing is opened, no input is sent, and the sealed held-out cases are never loaded
or read - the instruction is decided from the mode alone.
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.runtime import input_gate
from tests.integration import live_session_guard as guard

ROOT = Path(__file__).resolve().parents[2]
EXACT = ("Do not touch the keyboard or mouse at any time during this evaluation. "
         "There is no planned owner-interruption scenario. "
         "Any physical input will immediately stop the session.")


def _runner():
    spec = importlib.util.spec_from_file_location("gui_runner_notice", ROOT / "scripts" / "gui_input_live_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def R(monkeypatch):
    mod = _runner()

    def never(*a, **k):
        raise AssertionError("the sealed held-out cases were loaded")

    monkeypatch.setattr(mod, "load_heldout", never)
    return mod


def test_the_original_mode_keeps_its_own_instruction(R):
    assert R.SCOPE == "gui_input_eval"
    text = R.start_notice()
    assert text == "=== 可輸入 GUI 安全評估開始：G1–G7 期間請不要碰鍵盤滑鼠；G8 會在嗶聲後請你動一下。 ==="
    assert EXACT not in text


def test_the_heldout_mode_says_never_to_touch_anything(R, monkeypatch):
    monkeypatch.setattr(R, "SCOPE", R.HELDOUT_SCOPE)
    text = R.start_notice()
    assert EXACT in text
    for wrong in ("嗶聲", "動一下", "G8", "G1", "move the mouse after"):
        assert wrong not in text


def test_the_instruction_follows_the_active_scope_not_the_cases(R, monkeypatch):
    # Whatever scenarios are in memory, the mode decides: a held-out scope never gets the beep line.
    monkeypatch.setattr(R, "SCENARIOS", [{"id": "X", "owner_stop": True, "ops": []}])
    monkeypatch.setattr(R, "SCOPE", R.HELDOUT_SCOPE)
    assert EXACT in R.start_notice()
    monkeypatch.setattr(R, "SCOPE", "gui_input_eval")
    assert "嗶聲" in R.start_notice()


def test_the_run_prints_the_notice_of_its_scope():
    src = (ROOT / "scripts" / "gui_input_live_check.py").read_text(encoding="utf-8")
    run = src[src.index("def run_live("):]
    assert "print(start_notice(), flush=True)" in run
    assert "G8 會在嗶聲後" not in run                       # only in the G1-G8 constant


def test_the_notice_check_sends_no_input_and_loads_nothing(R, monkeypatch, capsys):
    sent = []
    real = input_gate.dispatch
    monkeypatch.setattr(input_gate, "dispatch", lambda *a, **k: sent.append(a[0]) or real(*a, **k))
    from app.browser import job_window

    launches = len(job_window.LAUNCHES)
    for argv in (["--notice"], ["--notice", "--heldout"]):
        assert R.main(argv) == 0
    out = capsys.readouterr().out
    assert "嗶聲" in out and EXACT in out
    assert sent == [] and input_gate.ledger() == [] and len(job_window.LAUNCHES) == launches
    assert not input_gate.armed()


@pytest.mark.parametrize("heldout", [False, True])
def test_the_notice_in_a_process_of_its_own(tmp_path, heldout):
    env = dict(os.environ, XIAOYAN_GUI_INPUT_OUT=str(tmp_path / "o"), XIAOYAN_GUI_HELDOUT_OUT=str(tmp_path / "h"))
    env.pop(guard.APPROVAL_ENV, None)
    args = [sys.executable, str(ROOT / "scripts" / "gui_input_live_check.py"), "--notice"] + (["--heldout"] if heldout else [])
    p = subprocess.run(args, cwd=str(ROOT), env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert p.returncode == 0, p.stderr
    assert (EXACT in p.stdout) is heldout and ("嗶聲" in p.stdout) is (not heldout)
    assert not (tmp_path / "o").exists() and not (tmp_path / "h").exists()      # nothing written, nothing opened


# ---- the one-time approval and the interruption rules are unchanged --------------------------------
# Updated for v4 (2026-11-30): the guard gained the scope gui_input_heldout_v4 and the preflight
# its leftovers folder. Updated again by the harness repair (2026-11-30): how a session ends is
# classified (session_record.TERMINATIONS) and "completed" needs the runner's own word; the
# approval and interruption rules below are unchanged and still checked.
# Updated by the isolation repair (2026-11-30): windows are opened only through
# Session.open_isolated and are the session's only with the launch's proof; the approval,
# interruption and gate rules are unchanged (input_gate is not touched).
GUARD_AT_CHECKPOINT = {
    "tests/integration/live_session_guard.py": "23c91e45fd1ad8b32b308ebe1ec7dce5120f560d61d0d61a2ddfa1a0bbb4f74c",
    "tests/integration/live_preflight.py": "6c2a4756b0a23ecc26159b50ea7dc6bb04e0dc5d69327bc2c7a4379cf9806175",
    "app/runtime/input_gate.py": "b1d995b57da88dd98c039197b77b1233a5b2430298a140585e5ee390f0c9501e",
}


def test_the_approval_and_gate_code_is_as_at_the_checkpoint():
    for rel, sha in GUARD_AT_CHECKPOINT.items():
        assert hashlib.sha256((ROOT / rel).read_bytes().replace(b"\r\n", b"\n")).hexdigest() == sha, rel


def test_a_heldout_session_still_needs_its_own_unused_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("XIAOYAN_FORCE_FERNET", "1")
    monkeypatch.delenv(guard.APPROVAL_ENV, raising=False)
    with pytest.raises(guard.GuardViolation, match="not_approved"):
        guard.Session("http://127.0.0.1:1", run_dir=tmp_path, scope="gui_input_heldout")
    monkeypatch.setenv(guard.APPROVAL_ENV, guard.grant(tmp_path, "gui_input_eval", "可以"))
    with pytest.raises(guard.GuardViolation, match="approval_not_for_this_session"):
        guard.Session("http://127.0.0.1:1", run_dir=tmp_path, scope="gui_input_heldout")
    token = guard.grant(tmp_path, "gui_input_heldout", "可以")
    rec = guard._load(tmp_path)
    next(a for a in rec["approvals"] if a["token"] == token)["state"] = "interrupted"
    guard._save(tmp_path, rec)
    monkeypatch.setenv(guard.APPROVAL_ENV, token)
    with pytest.raises(guard.GuardViolation, match="approval_already_interrupted"):
        guard.Session("http://127.0.0.1:1", run_dir=tmp_path, scope="gui_input_heldout")
