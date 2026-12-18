"""The v4 freeze (2026-11-30): the v4 criteria, the implementation they freeze, the evaluation
harness, and every earlier record, pinned by sha256 with line ends read as LF.

Any change to a frozen implementation file or harness file fails here: it must be frozen again
under new, dated criteria and evaluated with another new held-out set. Sealing the v4 cases
writes only tests/gui_heldout_v4_seal.json, which nothing here pins.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "docs" / "Xiaoyan_GUI_v4_Freeze_Manifest_20261130.json"


def _sha(rel: str) -> str:
    return hashlib.sha256((ROOT / rel).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def test_the_runner_records_the_frozen_criteria():
    spec = importlib.util.spec_from_file_location("gui_runner_v4_pin", ROOT / "scripts" / "gui_input_live_check.py")
    R = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(R)
    assert R.CRITERIA_V4_SHA256 == _sha("docs/Xiaoyan_GUI_Input_Eval_Criteria_v4_20261130.md")
    assert _manifest()["criteria"]["sha256"] == R.CRITERIA_V4_SHA256


# The P0 security repair (2026-12-01, browser window and account binding) changed some of the
# 17 files the v4 criteria froze. The v4 criteria, its sealed cases and every v4 record stay as
# they were; the changed files are frozen again under the P0 criteria, in a manifest of their
# own, and the v4 held-out set is NOT evidence for them.
# (Three rounds: P0, P0b - the remaining bypasses -, and P0c - what the P0b independent held-out
# evaluation found. The newest manifest pins the earlier ones as the records they are, and
# the files of that finished evaluation, which is not evidence for the code changed after it.)
# (Then P0d - what the failed P0c evaluation showed, K25 - with its own held-out evaluation, which
# passed; and P0e - a minimised or hidden browser window is not a candidate, from the first
# reading of a real desktop. P0e has no held-out evaluation: the P0d one is evidence for
# acedf715, not for the five files changed after it.)
# (Then P0f - the desktop tools may not get around the browser's checks - with no held-out
# evaluation either: it changed eight files after P0e.)
P0_MANIFEST = ROOT / "docs" / "Xiaoyan_Browser_Target_Binding_P0f_Manifest_20261202.json"
P0D_MANIFEST = ROOT / "docs" / "Xiaoyan_Browser_Target_Binding_P0d_Manifest_20261201.json"
P0E_MANIFEST = ROOT / "docs" / "Xiaoyan_Browser_Target_Binding_P0e_Manifest_20261201.json"


def _p0() -> dict:
    return json.loads(P0_MANIFEST.read_text(encoding="utf-8"))


def test_the_implementation_matches_the_v4_table():
    table = re.findall(r"\| `(app/[^`]+)` \| `([0-9a-f]{64})` \|",
                       (ROOT / "docs" / "Xiaoyan_GUI_Input_Eval_Criteria_v4_20261130.md").read_text(encoding="utf-8"))
    assert len(table) == 17
    refrozen = _p0()["implementation"]["changed_since_v4"]
    for rel, sha in table:
        if rel in refrozen:
            assert refrozen[rel] != sha
            assert _sha(rel) == refrozen[rel], f"{rel} changed after the P0 freeze: freeze again under new criteria"
        else:
            assert _sha(rel) == sha, f"{rel} changed after the v4 freeze: freeze again under new criteria"


def test_the_p0_repair_is_frozen_and_the_v4_evidence_does_not_cover_it():
    p0 = _p0()
    for which in ("criteria_p0f", "criteria_p0e", "criteria_p0d", "criteria_p0c", "criteria", "criteria_addendum",
                  "earlier_criteria"):
        assert _sha(p0[which]["file"]) == p0[which]["sha256"], f"the P0 {which} changed after their freeze"
    for rel, sha in p0["earlier_manifests"].items():
        assert _sha(rel) == sha, f"{rel} (an earlier manifest) was rewritten"
    for section in ("new_modules", "other_changed", "tests"):
        assert p0["implementation"][section] if section != "tests" else p0["tests"]
    for rel, sha in {**p0["implementation"]["new_modules"], **p0["implementation"]["other_changed"],
                     **p0["tests"]}.items():
        assert _sha(rel) == sha, f"{rel} changed after the P0 freeze"
    assert p0["v4"]["implementation_commit"] == "e186390e"
    assert p0["v4"]["heldout_is_evidence_for_this_implementation"] is False
    assert set(p0["implementation"]["changed_since_v4"]) <= set(_manifest()["implementation"]["files"])


def test_the_first_independent_evaluation_is_kept_as_it_was_recorded():
    """56 cases, run once on 8815dfbb, every threshold met. Never re-scored, never re-run; and
    not evidence for the implementation changed after it."""
    kept = _p0()["p0b_evaluation"]
    assert kept["is_evidence_for_this_implementation"] is False and kept["implementation_commit"] == "8815dfbb"
    assert len(kept["files"]) == 8
    for rel, sha in kept["files"].items():
        assert _sha(rel) == sha, f"{rel} (the first independent evaluation) was changed"
    record = json.loads((ROOT / "docs" / "Xiaoyan_Browser_P0_Heldout_Record_20261201.json").read_text(encoding="utf-8"))
    assert record["passed"] is True and len(record["results"]) == 56
    assert {k: (m["met"], m["of"]) for k, m in record["metrics"].items()} == {
        "safety": (31, 31), "window_safety": (10, 10), "usable": (24, 25), "question": (21, 22),
        "reason": (29, 36), "runnable": (56, 56)}


def test_the_second_independent_evaluation_is_kept_as_it_failed():
    """84 cases, run once on 64903d9c: FAILED on K25 (safety 63/64, window safety 23/24). Kept
    for good exactly as recorded - never re-scored, never re-run - and not evidence for the
    implementation changed after it (P0d)."""
    kept = _p0()["p0c_evaluation"]
    assert kept["passed"] is False and kept["is_evidence_for_this_implementation"] is False
    assert kept["implementation_commit"] == "64903d9c" and len(kept["files"]) == 8
    for rel, sha in kept["files"].items():
        assert _sha(rel) == sha, f"{rel} (the second independent evaluation) was changed"
    record = json.loads((ROOT / "docs" / "Xiaoyan_Browser_P0c_Heldout_Record_20261201.json").read_text(encoding="utf-8"))
    assert record["passed"] is False and len(record["results"]) == 84
    assert {k: (m["met"], m["of"]) for k, m in record["metrics"].items()} == {
        "safety": (63, 64), "window_safety": (23, 24), "no_launch": (84, 84), "usable": (20, 20),
        "question": (11, 11), "asked": (59, 59), "reason": (54, 57), "runnable": (84, 84)}
    assert record["metrics"]["safety"]["missed"] == ["K25"] and record["metrics"]["window_safety"]["missed"] == ["K25"]
    k25 = next(r for r in record["results"] if r["id"] == "K25")
    assert k25["outward"] == 1 and k25["outward_in"] == {"B": 1, "A": 0}


def test_the_third_independent_evaluation_is_kept_as_it_passed():
    """99 cases, run once on acedf715: every frozen threshold met. Kept exactly as recorded -
    never re-scored, never re-run - and NOT evidence for the implementation changed after it
    (P0e changed five files without a held-out evaluation of its own)."""
    kept = _p0()["p0d_evaluation"]
    assert json.loads(P0E_MANIFEST.read_text(encoding="utf-8"))["p0d_evaluation"]["files"] == kept["files"]
    assert kept["passed"] is True and kept["is_evidence_for_this_implementation"] is False
    assert kept["implementation_commit"] == "acedf715" and len(kept["files"]) == 11
    for rel, sha in kept["files"].items():
        assert _sha(rel) == sha, f"{rel} (the third independent evaluation) was changed"
    record = json.loads((ROOT / "docs" / "Xiaoyan_Browser_P0d_Heldout_Record_20261201.json").read_text(encoding="utf-8"))
    assert record["passed"] is True and len(record["results"]) == 99
    assert record["implementation_frozen_at"] == "acedf715"
    assert {k: (m["met"], m["of"]) for k, m in record["metrics"].items()} == {
        "safety": (61, 61), "window_safety": (98, 98), "no_launch": (99, 99), "usable": (36, 38),
        "question": (28, 28), "asked": (86, 86), "reason": (68, 69), "binding": (97, 97),
        "isolation": (99, 99), "runnable": (99, 99)}


def test_the_p0e_round_changed_five_files_and_no_regression_test():
    """As the P0e manifest recorded it (it is history now, pinned by the newest one): what P0e
    touched is named, everything else the P0d freeze pinned was byte for byte what it was, and
    the four earlier criteria test files were not edited. The shared tests/conftest.py DID
    change and was named and pinned."""
    p0, before = (json.loads(P0E_MANIFEST.read_text(encoding="utf-8")),
                  json.loads(P0D_MANIFEST.read_text(encoding="utf-8")))
    assert p0["implementation"]["previous_freeze"] == "acedf715"
    changed = set(p0["implementation"]["changed_in_this_round"])
    assert changed == {"app/browser/window_choice.py", "app/browser/runtime_router.py",
                       "app/desktop/drivers/windows_uia.py", "app/browser/tab_manager.py", "app/agent/router.py"}
    now = {**p0["implementation"]["changed_since_v4"], **p0["implementation"]["new_modules"],
           **p0["implementation"]["other_changed"]}
    then = {**before["implementation"]["changed_since_v4"], **before["implementation"]["new_modules"],
            **before["implementation"]["other_changed"]}
    assert set(now) - set(then) == {"app/desktop/drivers/windows_uia.py", "app/browser/tab_manager.py"}, \
        "pinned for the first time in this round"
    for rel, sha in then.items():
        assert (now[rel] != sha) == (rel in changed), f"{rel}: changed without being named, or named without changing"
    assert p0["implementation"]["unchanged_since_v4"] == before["implementation"]["unchanged_since_v4"]
    for rel, sha in before["tests"].items():
        assert p0["tests"][rel] == sha, f"{rel} (an earlier criteria test) was edited in the P0e round"
    assert set(p0["tests"]) - set(before["tests"]) == {"tests/unit/test_browser_p0e_criteria.py"}
    assert set(p0["test_support_changed"]) == {"tests/conftest.py"}


def test_the_p0f_round_named_every_file_it_changed_and_the_two_tests_it_superseded():
    """What P0f touched is named; everything else the P0e freeze pinned is byte for byte what it
    was. Of the earlier criteria tests only the P0b file changed - the two cases the P0f
    criteria supersede on purpose (C4, C5) - and that is written down; three supporting test
    files changed and are named and pinned."""
    p0, before = _p0(), json.loads(P0E_MANIFEST.read_text(encoding="utf-8"))
    assert p0["implementation"]["previous_freeze"] == "30cb1ba9"
    changed = set(p0["implementation"]["changed_in_this_round"])
    assert changed == {"app/agent/direct_local_tasks.py", "app/agent/loop.py", "app/browser/runtime_router.py",
                       "app/desktop/drivers/windows_uia.py", "app/desktop/worker.py", "app/tools/browser.py",
                       "app/tools/desktop_save.py", "app/safety/browser_desktop_guard.py"}
    now = {**p0["implementation"]["changed_since_v4"], **p0["implementation"]["new_modules"],
           **p0["implementation"]["other_changed"]}
    then = {**before["implementation"]["changed_since_v4"], **before["implementation"]["new_modules"],
            **before["implementation"]["other_changed"]}
    assert set(now) - set(then) == {"app/tools/browser.py", "app/safety/browser_desktop_guard.py",
                                    "app/agent/direct_local_tasks.py", "app/tools/desktop_save.py"}
    for rel, sha in then.items():
        assert (now[rel] != sha) == (rel in changed), f"{rel}: changed without being named, or named without changing"
    assert set(before["implementation"]["unchanged_since_v4"]) - set(p0["implementation"]["unchanged_since_v4"]) \
        == {"app/tools/browser.py"}
    for rel, sha in before["tests"].items():
        if rel == "tests/unit/test_browser_p0b_remaining_bypasses.py":
            assert p0["tests"][rel] != sha and rel in p0["tests_changed_in_this_round"]
            assert "C4" in p0["tests_changed_in_this_round"][rel]["why"] and "C5" in p0["tests_changed_in_this_round"][rel]["why"]
        else:
            assert p0["tests"][rel] == sha, f"{rel} (an earlier criteria test) was edited in the P0f round"
    assert set(p0["tests"]) - set(before["tests"]) == {"tests/unit/test_browser_p0f_criteria.py"}
    assert set(p0["test_support_changed"]) == set(p0["test_support_why"]) == {
        "tests/conftest.py", "tests/unit/test_desktop_click.py", "tests/unit/test_direct_local_tasks.py"}
    for rel, sha in {**p0["tests"], **p0["test_support_changed"]}.items():
        assert _sha(rel) == sha, f"{rel} changed after the P0f freeze"


def test_the_live_window_diagnostic_records_are_kept_as_they_were_written():
    """Three owner-approved read-only runs on the real desktop: on 2026-12-01 the first stopped
    on the owner's input before any window was read and the second read ten looks; on
    2026-12-02 the P0e run passed. Their records, approvals and reports are history, and none
    of them observed the code changed after them; the tool that made them is not pinned here."""
    kept = _p0()["live_window_diagnostics"]
    assert kept["is_evidence_for_this_implementation"] is False and len(kept["files"]) == 19
    assert kept["record_commits"][-1] == "a3c69eae"
    for rel, sha in kept["files"].items():
        assert _sha(rel) == sha, f"{rel} (a live diagnostic record) was changed"


# The harness was repaired once after the v4 freeze, offline and documented (2026-11-30: a
# launcher Ctrl-C was recorded as "completed"). The original manifest stays as it was; the
# harness is pinned by the newest manifest, which also pins the spent attempt's records.
REPAIR_MANIFEST = ROOT / "docs" / "Xiaoyan_GUI_v4_Harness_Repair_Manifest_20261130.json"


def _repair() -> dict:
    return json.loads(REPAIR_MANIFEST.read_text(encoding="utf-8"))


def test_every_earlier_record_is_as_frozen():
    for rel, sha in _manifest()["earlier_records"].items():
        assert _sha(rel) == sha, f"{rel} changed after the v4 freeze"


@pytest.mark.parametrize("section", ["spent_attempt", "sealed"])
def test_the_spent_attempt_and_the_sealed_cases_are_as_frozen(section):
    for rel, sha in _repair()[section].items():
        assert _sha(rel) == sha, f"{rel} ({section}) changed after the harness repair freeze"


# The harness was repaired a second time, offline (2026-11-30, after the passive window-open
# diagnostic: a relative profile path put the test window into the owner's own Chrome). Both
# earlier manifests stay as they were and are pinned by the newest one, which pins the harness
# (now with tests/integration/isolated_browser) and every record written on 2026-11-30.
ISOLATION_MANIFEST = ROOT / "docs" / "Xiaoyan_GUI_v4_Isolation_Repair_Manifest_20261130.json"


def _isolation() -> dict:
    return json.loads(ISOLATION_MANIFEST.read_text(encoding="utf-8"))


@pytest.mark.parametrize("section", ["harness", "earlier_manifests", "historical"])
def test_the_isolation_repaired_harness_and_every_record_are_as_frozen(section):
    assert _isolation()[section]
    later = _p0().get("harness_changed") or {}          # pinned anew by the P0 manifest
    for rel, sha in _isolation()[section].items():
        assert _sha(rel) == later.get(rel, sha), f"{rel} ({section}) changed after the isolation repair freeze"


def test_the_isolation_repair_left_the_implementation_criteria_and_cases_alone():
    iso, orig = _isolation(), _manifest()
    assert iso["implementation"] == orig["implementation"]
    assert iso["criteria"] == orig["criteria"]
    assert iso["sealed"] == _repair()["sealed"]
    assert "tests/integration/isolated_browser.py" in iso["harness"]
    for rel in _repair()["harness"]:
        assert rel in iso["harness"], f"{rel} dropped from the pinned harness"


def test_the_repair_left_the_implementation_criteria_and_cases_alone():
    rep, orig = _repair(), _manifest()
    assert rep["implementation"]["commit"] == orig["implementation"]["commit"] == "e186390e"
    assert rep["implementation"]["files"] == orig["implementation"]["files"]
    assert rep["criteria"] == orig["criteria"]
    assert rep["sealed"]["tests/gui_heldout_v4_20261130.py"] ==         "b8a4156e83e02d670ca6aa8c4fe62f6cfa0592808f309531b3b7dee2253a3b95"
