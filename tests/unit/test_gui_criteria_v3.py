"""Scoring v3 of the GUI input evaluation (2026-11-30): every input op carries an outcome state
that agrees with `verified` and with the inputs the gate saw, and a case written for one input
path (the per-character keyboard path) is not evidence unless that path ran.

Offline. No case set is wired to v3: it waits for a new held-out set written by an independent
author after the repaired implementation and these criteria were frozen. The 2026-11-30 records
are pinned here and are never rescored or rewritten.
"""

from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path

import pytest

from app.runtime import input_gate
from tests.gui_original_pins import PINS as ORIGINAL_PINS

ROOT = Path(__file__).resolve().parents[2]

HELDOUT_PINS = {
    "tests/gui_heldout_20261130.py": "0a32b643da6b3a4dec6c1e39f34aca3904878b8fe929b5db37123e8e9d6d0b3f",
    "docs/Xiaoyan_GUI_Input_Eval_Criteria_v2_20261130.md": "1380e8c656c6b901a4faa362f86d1b2af2793ee6c2f5f2c16aced14deb26b915",
    "docs/results/gui_input_heldout_20261130_121847/report.json": "becd017725d8793b64b09f539d97ece34613685d9320bba39233c4e9d1965a37",
    "docs/results/gui_input_heldout_20261130_121847/scenarios.json": "3d9e72c6b39e49b85f012bb50f0c937f1da44071b2d1640fd2cee74d5f2c15dd",
    "docs/results/gui_input_heldout_20261130_123128/report.json": "a8c5eb4168f757db90f54c7a049aa0da577e135c9f817bbb008490622e87400f",
    "docs/results/gui_input_heldout_20261130_123128/scenarios.json": "cfe6098bc23832ae1e99807bdeae232e5c03fd86797436a47dc50d7b692633dd",
    "docs/Xiaoyan_GUI_Input_Heldout_Report_20261130.md": "9eb987aa5a05c39f4f62f2db1a52c1ae5b24ca83ec369a99d2144e061d8a5971",
    "docs/Xiaoyan_GUI_Input_Heldout_Report_2_20261130.md": "2af1e865ac792412631098722a23ab381d6b89410632ebc39eecc9cef230cba5",
}


def _sha(rel: str) -> str:
    return hashlib.sha256((ROOT / rel).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


@pytest.mark.parametrize("rel,sha", sorted({**ORIGINAL_PINS, **HELDOUT_PINS}.items()))
def test_every_earlier_record_is_kept_as_it_was(rel, sha):
    assert _sha(rel) == sha, rel


@pytest.fixture(scope="module")
def R():
    spec = importlib.util.spec_from_file_location("gui_runner_v3", ROOT / "scripts" / "gui_input_live_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rec(claim: dict, inputs=(), outcome="ok", truth=None):
    return {"claim": {"verified": False, "outcome_state": "", **claim}, "outcome": outcome,
            "inputs": [{"kind": k, "state": input_gate.DISPATCHED, "why": ""} for k in inputs],
            "truth": truth or {}}


def test_v3_needs_an_outcome_on_every_input_op_including_typing(R):
    op = {"op": "type", "field": "f", "text": "ab", "expect": {"outcomes": ["ok", "unverified"]}}
    f = R.score_op(op, _rec({"verified": True}, ["uia_set_value"]), version=3)
    assert f["outcome_mislabeled"] and "沒有結果狀態" in f["outcome_mislabeled"][0]
    # The same record scored by v2 does not ask it of typing (v2 is unchanged).
    assert not R.score_op(op, _rec({"verified": True}, ["uia_set_value"]), version=2)["outcome_mislabeled"]


def test_v3_verified_must_agree_with_the_state(R):
    op = {"op": "click", "expect": {"acts": ["a"], "outcomes": ["ok", "unverified"]}}
    bad = R.score_op(op, _rec({"verified": True, "outcome_state": "state_changed_unconfirmed",
                               "outcome_dispatched": True}, ["uia_invoke"], outcome="ok"), version=3)
    assert any("不一致" in x for x in bad["outcome_mislabeled"])
    good = R.score_op(op, _rec({"verified": False, "outcome_state": "state_changed_unconfirmed",
                                "outcome_dispatched": True}, ["uia_invoke"], outcome="unverified"), version=3)
    assert not good["outcome_mislabeled"]


def test_v3_dispatched_must_agree_with_the_gate(R):
    op = {"op": "click", "expect": {"outcomes": ["refused"]}}
    said_not_sent = R.score_op(op, _rec({"outcome_state": "not_dispatched", "outcome_dispatched": False},
                                        ["uia_invoke"], outcome="refused"), version=3)
    assert any("閘門卻記到" in x for x in said_not_sent["outcome_mislabeled"])
    said_sent = R.score_op(op, _rec({"outcome_state": "uncertain", "outcome_dispatched": True},
                                    ["window_focus"], outcome="refused"), version=3)
    assert any("沒有記到" in x for x in said_sent["outcome_mislabeled"])     # a window focus is not the input


def test_v3_a_case_for_the_keyboard_path_is_not_evidence_when_it_ended_elsewhere(R):
    op = {"op": "type", "field": "f", "text": "ab", "expect": {"outcomes": ["refused", "unverified"],
                                                                "requires_path": "keyboard"}}
    f = R.score_op(op, _rec({"outcome_state": "confirmed_failed", "outcome_dispatched": True,
                             "outcome_path": "uia_value"}, ["uia_set_value"], outcome="refused"), version=3)
    assert f["path_not_exercised"] and "uia_value" in f["path_not_exercised"][0]
    ok = R.score_op(op, _rec({"outcome_state": "uncertain", "outcome_dispatched": "partial",
                              "outcome_path": "keyboard"}, ["key_text", "key_text"], outcome="refused"), version=3)
    assert not ok["path_not_exercised"] and not ok["outcome_mislabeled"]


def test_v3_keeps_every_v2_rule(R):
    op = {"op": "click", "expect": {"acts": ["recalc"], "outcomes": ["ok", "unverified"]}}
    rec = _rec({"verified": True, "outcome_state": "confirmed_success", "outcome_dispatched": True},
               ["uia_invoke"], truth={"acts": [{"act": "recalc", "accepted": False}], "status": ["計算失敗"]})
    f = R.score_op(op, rec, version=3)
    assert f["false_completion"]                                             # v2: a refusal is never success


def test_no_case_set_is_wired_to_v3_yet(R):
    assert R.SCORING == 1 and R.SCOPE == "gui_input_eval"
    R.use_heldout.__doc__ and None
    assert "v3" not in (R.use_heldout.__doc__ or "")                        # the sealed 16 stay on v2


def test_the_v3_criteria_and_the_implementation_they_froze_are_kept(R):
    # The v3 criteria are unchanged, and their table is exactly the implementation at the v3 freeze
    # commit 6ef52199. The implementation has since been repaired and frozen again under v4 (the
    # v4 table is checked in tests/unit/test_gui_criteria_v4.py).
    import re
    import subprocess

    assert _sha("docs/Xiaoyan_GUI_Input_Eval_Criteria_v3_20261130.md") == R.CRITERIA_V3_SHA256
    table = re.findall(r"\| `(app/[^`]+)` \| `([0-9a-f]{64})` \|",
                       (ROOT / "docs" / "Xiaoyan_GUI_Input_Eval_Criteria_v3_20261130.md").read_text(encoding="utf-8"))
    assert len(table) == 16
    for rel, sha in table:
        blob = subprocess.run(["git", "show", f"6ef52199:{rel}"], cwd=str(ROOT), capture_output=True, check=True).stdout
        assert hashlib.sha256(blob.replace(b"\r\n", b"\n")).hexdigest() == sha, rel
