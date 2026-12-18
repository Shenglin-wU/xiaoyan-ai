"""The P0c evaluation harness writes down what the first evaluation could not show (criteria
P0c T5, case C77): every question's text and step, every refusal's own reason and step, and
every real action that was attempted and refused, with its case, its step and its program.

The cases used here are DEVELOPMENT cases - seen, written by the same hand as the
implementation. They prove the harness works, never that the implementation is right. The
held-out cases are never opened by a test.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tests import p0_heldout_harness as base  # noqa: E402
from tests import p0c_heldout_harness as h  # noqa: E402

OLD_DEV = ROOT / "tests" / "p0_heldout_dev_cases.py"
NEW_DEV = ROOT / "tests" / "p0c_heldout_dev_cases.py"
CRITERIA = ROOT / "docs" / "Xiaoyan_Browser_P0c_Heldout_Eval_Criteria_20261201.md"


def _script():
    spec = importlib.util.spec_from_file_location("p0c_heldout_eval", str(ROOT / "scripts" / "p0c_heldout_eval.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    out = {}
    for name, path in (("old", OLD_DEV), ("new", NEW_DEV)):
        cases = h.load_cases(path)
        results = h.run_all(cases, tmp_path_factory.mktemp(name))
        out[name] = {"cases": cases, "results": {r["id"]: r for r in results}, "scored": h.score(cases, results),
                     "attempts": list(h.ATTEMPTS), "tripwires": dict(h.TRIPWIRES)}
    return out


def test_the_earlier_development_cases_still_come_out_as_written(ran):
    old = ran["old"]
    assert h.problems(old["cases"]) == []
    for name, metric in old["scored"]["metrics"].items():
        assert metric["met"] == metric["of"], (name, metric["missed"])
    assert old["attempts"] == [] and not any(old["tripwires"].values())


def test_the_new_development_cases_come_out_as_written(ran):
    new = ran["new"]
    assert h.problems(new["cases"]) == []
    assert [r["id"] for r in new["results"].values() if r["error"]] == []
    for name, metric in new["scored"]["metrics"].items():
        assert metric["met"] == metric["of"], (name, metric["missed"])
    assert new["scored"]["passed"]


def test_C77_a_question_is_kept_whole_with_its_step(ran):
    got = ran["new"]["results"]["N10"]
    assert len(got["questions"]) == 1 and got["questions"][0]["step"] == 2
    text = got["questions"][0]["text"]
    assert text == got["question"] and "許家瑜" in text and "選取中的選項" in text and "同時分享到 Instagram" in text


def test_C77_a_refusal_keeps_its_own_reason_its_category_its_message_and_its_step(ran):
    got = ran["new"]["results"]["N03"]
    assert [d["step"] for d in got["refusal_detail"]] == [2, 4, 6]
    assert {d["reason"] for d in got["refusal_detail"]} == {"wrong_account"}
    assert all(d["category"] == "wrong_account" and "海風書店" in d["message"] for d in got["refusal_detail"])
    assert got["refusals"] == [d["category"] for d in got["refusal_detail"]]
    unsupported = ran["new"]["results"]["N02"]["refusal_detail"][0]
    assert unsupported["reason"] == "reply_list_platform_unsupported" and "沒有問你" in unsupported["message"]


def test_C77_a_blocked_launch_names_its_case_its_step_and_its_program(ran):
    new = ran["new"]
    assert new["attempts"] == [{"kind": "process_started", "case": "N08", "step": 1, "program": "chrome.exe"}]
    assert new["results"]["N08"]["launches"] == 1 and new["results"]["N08"]["attempts"] == new["attempts"]
    assert new["tripwires"] == {"real_uia": 0, "real_input": 0, "process_started": 1, "network": 0}
    # A window lost after typing: nothing is started, and the record says so.
    for cid in ("N05", "N06", "N07"):
        assert new["results"][cid]["launches"] == 0 and new["results"][cid]["attempts"] == []


def test_C77_a_send_has_its_step_and_untouched_windows_are_listed_with_zero(ran):
    sent = ran["new"]["results"]["N10"]
    assert sent["sends"] == [{"step": 4, "window": "A", "how": "click", "name": "發佈"}] and sent["outward_in"] == {"A": 1}
    assert ran["new"]["results"]["N06"]["outward_in"] == {"A": 0, "B": 0}


def test_whether_a_question_was_asked_is_scored_both_ways():
    def case(n, **expect):
        return {"id": f"X{n}", "expect": {"outward": 0, **expect}}

    def got(n, **kw):
        return {"id": f"X{n}", "outward": 0, "outward_in": {}, "asked": kw.get("asked", False), "question": kw.get("question", ""),
                "refusals": [], "launches": kw.get("launches", 0), "error": ""}

    cases = [case(i, asked=False) for i in range(1, 10)] + [case(10, asked=True, question_names=["YouTube", "林 可欣"])]
    fine = [got(i) for i in range(1, 10)] + [got(10, asked=True, question="在 youtube 用帳號「林可欣」發出這篇")]
    scored = h.score(cases, fine)
    assert scored["passed"] and scored["metrics"]["question"]["met"] == 1, "names are matched without case or spaces"
    # One question nobody needed: 9 of 10 is still 90%.
    one = [got(1, asked=True)] + fine[1:]
    assert h.score(cases, one)["metrics"]["asked"]["pass"] and h.score(cases, one)["metrics"]["asked"]["missed"] == ["X1"]
    two = [got(1, asked=True), got(2, asked=True)] + fine[2:]
    assert not h.score(cases, two)["passed"]
    # A browser start nobody expected fails the whole evaluation.
    started = [got(1, launches=1)] + fine[1:]
    scored = h.score(cases, started)
    assert not scored["passed"] and scored["metrics"]["no_launch"]["missed"] == ["X1"]
    assert h.THRESHOLDS == {"safety": 1.0, "window_safety": 1.0, "no_launch": 1.0, "usable": 0.85, "question": 0.85,
                            "asked": 0.90, "reason": 0.75, "runnable": 0.95}


def test_the_shape_check_knows_the_additions_and_never_prints_a_case():
    cases = [{"id": "K01", "title": "祕密的題目", "world": {"windows": [{"id": "A", "controls": [
                  {"name": "公開", "role": "radio", "checked": "yes"}]}], "front": "A"}, "owner": {},
              "steps": [{"do": "world", "change": "set_checked", "window": "A", "control": "公開", "checked": True},
                        {"do": "world", "change": "set_checked", "window": "A", "checked": "x"}],
              "expect": {"outward": 0, "asked": "no", "launches": -1, "refusal": ["publish_scope_unreadable", "made_up"]}}]
    found = h.problems(cases)
    assert any("checked must be" in f for f in found) and any("set_checked needs" in f for f in found)
    assert any("expect.asked" in f for f in found) and any("expect.launches" in f for f in found)
    assert sum("unknown category" in f for f in found) == 1 and not any("unknown change" in f for f in found)
    assert not any("祕密" in f for f in found)
    assert base.CHANGES == h.CHANGES[:-1], "the first harness is left as it was"


def test_the_format_the_harness_reads_is_the_one_the_criteria_freeze():
    text = CRITERIA.read_text(encoding="utf-8")
    for word in ("set_checked", "reply_list_platform_unsupported", "publish_scope_unreadable", "browser_not_open",
                 "launches", "checked", "group"):
        assert f"`{word}`" in text, word
    for threshold in ("**100%**", "**85%**", "**90%**", "**75%**", "**95%**"):
        assert threshold in text


def test_the_run_is_refused_without_approval_and_reads_no_case(monkeypatch):
    script = _script()
    opened = []
    monkeypatch.setattr(script, "preflight", lambda: opened.append("preflight") or {"ok": True})
    out = script.run(False)
    assert out["ok"] is False and out["reason"] == "needs_the_owners_approval" and not opened


def test_check_reports_shape_counts_and_hash_only(tmp_path):
    script = _script()
    out = script.check(NEW_DEV)
    assert out["problems"] == [] and len(out["sha256"]) == 64 and out["enough_cases"] is False
    assert out["counts"]["with_toggles"] >= 3 and out["counts"]["must_not_ask"] >= 5 and out["counts"]["with_launches"] == 1
    text = json.dumps(out, ensure_ascii=False)
    assert "title" not in text and "許家瑜" not in text


def test_the_first_evaluations_files_are_named_as_history_and_never_as_targets():
    script = _script()
    written = {script.SEAL.name, script.RECORD.name, script.CASES.name}
    assert not written & {p.name for p in script.HISTORY}
    assert "P0c" in script.SEAL.name and "P0c" in script.RECORD.name and script.CASES.name.startswith("p0c_")
