"""The reviewed launcher, rehearsed end to end with real child processes and stand-ins only
(harness repair, 2026-11-30): no browser, no window, no real input, no sealed case, no approval.

Each mode runs `scripts/gui_v4_launch.py --rehearsal` as a real process; the child is
tests/integration/gui_rehearsal_child.py driving the frozen runner's run_live with fakes.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _launch(out: Path, *extra):
    env = dict(os.environ)
    env.pop("XIAOYAN_LIVE_SESSION_APPROVAL", None)
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / "gui_v4_launch.py"), "--rehearsal", "--out", str(out), *extra],
                       cwd=str(ROOT), env=env, capture_output=True, text=True, encoding="utf-8", timeout=240)
    launch = json.loads((sorted((out / "launches").glob("*.json"))[-1]).read_text(encoding="utf-8"))
    runs = sorted((out / "runs").iterdir()) if (out / "runs").exists() else []
    rec = json.loads((runs[-1] / "session_record.json").read_text(encoding="utf-8")) if runs else {}
    return p, launch, rec, (runs[-1] if runs else None)


def test_a_normal_rehearsal_completes_and_records_everything(tmp_path):
    p, launch, rec, folder = _launch(tmp_path, "--mode", "normal")
    assert p.returncode == 0 and launch["exit_code"] == 0 and launch["termination"] == "completed"
    assert rec["termination"] == "completed" and rec["cases"]["completed"] == 3
    assert rec["input_cap"]["gate_max_inputs"] == 380 and rec["input_cap"]["verified_on_gate"]
    assert rec["inputs"]["accounting_complete"] and rec["inputs"]["count"] == 3
    assert {x.name for x in folder.iterdir()} >= {"session_record.json", "report.json", "scenarios.json"}
    assert not (folder / "chrome_profile").exists()                          # nothing was launched


def test_a_controlled_stop_mid_run_is_interrupted_by_the_launcher(tmp_path):
    p, launch, rec, folder = _launch(tmp_path, "--mode", "slow", "--stop-after-phase", "scenario_opening")
    assert launch["launcher_stop"]["controlled_stop_sent"] and launch["launcher_stop"]["ended_within_grace"]
    assert not launch["launcher_stop"]["killed"]
    assert launch["termination"] == rec["termination"] == "interrupted_by_launcher"
    assert p.returncode == launch["exit_code"] == 21
    assert rec["cases"]["completed"] == 0 and rec["cases"]["unattempted"] >= 1
    assert rec["inputs"]["accounting_complete"] and rec["inputs"]["zero_inputs_evidence"]
    assert (folder / "report.json").exists()


def test_the_cap_holds_at_380_in_a_real_child(tmp_path):
    p, launch, rec, _ = _launch(tmp_path, "--mode", "cap")
    states = [r["state"] for r in rec["inputs"]["records"]]
    assert states.count("dispatched") == 380 and rec["inputs"]["records"][-1]["why"] == "input_budget_spent"
    assert rec["termination"] == "failed_runtime" and p.returncode == 23


def test_a_child_killed_mid_run_is_found_and_recorded_uncertain(tmp_path):
    p, launch, rec, folder = _launch(tmp_path, "--mode", "crash")
    assert launch["exit_code"] == 9 and launch["termination"] == "uncertain_termination" and launch["recovered"]
    assert rec["state"] == "running"                                          # left exactly as it was
    recovery = json.loads((folder / "recovery.json").read_text(encoding="utf-8"))
    assert recovery["input_count"] == "input_count_unverified"


def test_a_child_that_never_starts_is_stopped_after_the_startup_deadline(tmp_path):
    p, launch, rec, folder = _launch(tmp_path, "--mode", "slow_start", "--startup-timeout", "4", "--stop-grace", "15")
    assert launch["startup_timeout"] and launch["launcher_stop"]["controlled_stop_sent"]
    assert p.returncode == 31 and folder is None and launch["retried"] is False


def test_no_rehearsal_output_holds_a_token(tmp_path):
    _launch(tmp_path, "--mode", "normal")
    for f in tmp_path.rglob("*"):
        if f.is_file() and f.suffix in (".json", ".log"):
            text = f.read_text(encoding="utf-8", errors="ignore")
            assert "XIAOYAN_LIVE_SESSION_APPROVAL" not in text or "never runs" in text
