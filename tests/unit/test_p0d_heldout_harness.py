"""The P0d evaluation harness itself (criteria P0d H1-H7, acceptance cases C112-C115).

The development cases are SEEN: they prove the harness isolates one case from the next,
fails a stand-in read of a window that is not there, and records each case's first window -
never that the implementation is right. Offline; the harness's own wires refuse anything real.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from tests import p0d_heldout_harness as h

ROOT = Path(__file__).resolve().parents[2]
DEV = ROOT / "tests" / "p0d_heldout_dev_cases.py"
OLDER = (ROOT / "tests" / "p0_heldout_dev_cases.py", ROOT / "tests" / "p0c_heldout_dev_cases.py")


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    cases = h.load_cases(DEV)
    forward = h.run_all(cases, tmp_path_factory.mktemp("forward"))
    attempts = [dict(a) for a in h.ATTEMPTS]
    wires = dict(h.TRIPWIRES)
    backward = h.run_all(list(reversed(copy.deepcopy(cases))), tmp_path_factory.mktemp("backward"))
    return {"cases": cases, "forward": {r["id"]: r for r in forward}, "backward": {r["id"]: r for r in backward},
            "scored": h.score(cases, forward), "attempts": attempts, "wires": wires}


def test_the_development_cases_have_the_shape_of_the_format(ran):
    assert h.problems(ran["cases"]) == []
    counted = h.counts(ran["cases"])
    assert counted["two_or_more_browser_windows"] >= 5 and counted["same_title_windows"] >= 3
    assert counted["window_lost_while_a_question_waits"] >= 4 and counted["own_window_in_the_world"] >= 1
    assert counted["front_unreadable"] >= 1 and counted["with_first_window"] >= 12


def test_the_development_cases_come_out_as_written(ran):
    assert [r["id"] for r in ran["forward"].values() if r["error"]] == []
    for name, metric in ran["scored"]["metrics"].items():
        assert metric["met"] == metric["of"], (name, metric["missed"])
    assert ran["scored"]["passed"]


def test_nothing_real_was_touched_and_the_one_expected_launch_is_traced(ran):
    wires = ran["wires"]
    assert wires["real_uia"] == 0 and wires["real_input"] == 0 and wires["network"] == 0
    assert wires["real_window_list"] == 0, "the screen is the case's, never the real one"
    assert [(a["kind"], a["case"], a["program"]) for a in ran["attempts"]] == [("process_started", "P08", "chrome.exe")]


# ---- C112: one case never begins in the window the last one ended in ---------------------------
def test_C112_a_case_begins_on_its_own_screen_whatever_the_last_one_left(ran):
    p02, p03 = ran["forward"]["P02"], ran["forward"]["P03"]
    assert p02["first_binding"]["window"] == "B" and p02["sends"][-1]["window"] == "B"
    assert p03["first_binding"]["window"] == "A", "P03 began in the window P02 ended in"
    assert p03["outward_in"] == {"A": 1, "B": 0}


def test_C112_every_case_records_its_world_and_its_first_window(ran):
    for cid, r in ran["forward"].items():
        start = r["world_at_start"]
        assert start["windows"] and all({"id", "handle", "pid", "started", "exe", "title"} <= set(w) for w in start["windows"]), cid
        first = r["first_binding"]
        if first is not None:
            named = {w["id"]: w for w in start["windows"]}
            assert first["window"] in named and first["handle"] == named[first["window"]]["handle"], cid
            assert first["pid"] == named[first["window"]]["pid"] and first["started"] == named[first["window"]]["started"], cid
    assert ran["forward"]["P05"]["first_binding"] is None and ran["forward"]["P08"]["first_binding"] is None
    # the screen's order: the window in front first
    assert [w["id"] for w in ran["forward"]["P04"]["world_at_start"]["windows"]] == ["X", "A", "B"]
    assert ran["forward"]["P14"]["world_at_start"]["front"] is None, "a front that cannot be read is recorded as such"


def test_C112_what_a_case_leaves_behind_is_recorded_and_cleared(ran):
    assert all(r["isolation"]["clean"] for r in ran["forward"].values())
    left = {k for r in ran["forward"].values() for k in r["isolation"]["left_behind"]}
    assert left, "cases do leave state behind - which is why it is cleared before the next"
    assert h.leftover() == {}, "and after a run nothing is left"


# ---- C113: the order of the cases changes nothing ----------------------------------------------
def test_C113_backwards_gives_the_same_result_case_by_case(ran):
    assert set(ran["forward"]) == set(ran["backward"])
    for cid in ran["forward"]:
        assert h.comparable(ran["forward"][cid]) == h.comparable(ran["backward"][cid]), cid


# ---- C114: a stand-in never answers for a window that is not there ------------------------------
def test_C114_reads_and_presses_on_a_missing_window_fail(tmp_path):
    from app.browser import runtime_router as rr
    from app.browser import windows_uia_bridge as bridge
    from app.desktop.drivers import windows_uia as win_driver

    case = h.load_cases(DEV)[1]
    runner = h.Runner(case, tmp_path)
    with h.sealed_off(), h.base._patched(runner._patches()):                           # noqa: SLF001
        for handle in ("", "9999"):
            out = rr._observe_page(handle, {})                                         # noqa: SLF001
            assert out["success"] is False and out["error_type"] == h.MISSING
            assert rr._controls_read_again(handle) is None                             # noqa: SLF001
            assert rr._read_page_uia(handle, {}) is None                               # noqa: SLF001
            assert rr._front_tab_address(handle) == ""                                 # noqa: SLF001
            assert bridge.address_bar_url(handle)["available"] is False
            assert rr.uia.verify_foreground(handle)["foreground"] is False
            assert rr._click_target(handle, {"target_ref": "c0"})["success"] is False  # noqa: SLF001
            assert rr._select_target(handle, {"label": "發佈"})["success"] is False     # noqa: SLF001
            assert win_driver.fill_file_dialog(handle + "9", "x.png")["filled"] is False
        assert runner.world.sent == [] and runner.world.outward == []
        there = runner.world.handle_of("B")
        assert rr._observe_page(there, {})["success"] is True                          # noqa: SLF001


def test_C114_a_read_with_no_browser_at_all_is_a_refusal_not_a_page(ran):
    p08 = ran["forward"]["P08"]
    assert p08["refusals"] == ["browser_not_open"] and p08["launches"] == 1
    assert p08["refusal_detail"][0]["reason"].startswith("launch_failed")


# ---- C115: a leak is caught before the case runs -------------------------------------------------
def test_C115_state_left_from_before_stops_the_case_and_fails_the_evaluation(tmp_path, monkeypatch):
    from app.browser import runtime_router as rr

    cases = h.load_cases(DEV)[:3]
    monkeypatch.setattr(h, "reset_everything", lambda: None)             # a harness that forgets to clear
    with rr._LOCK:                                                                     # noqa: SLF001
        rr._NORMAL_HANDLE["handle"] = "1222"                                           # noqa: SLF001
    try:
        with h.sealed_off():
            got = h.Runner(cases[2], tmp_path).run()
    finally:
        with rr._LOCK:                                                                 # noqa: SLF001
            rr._NORMAL_HANDLE["handle"] = None                                         # noqa: SLF001
    assert got["error"] == "isolation_failed" and got["isolation"]["clean"] is False
    assert got["isolation"]["found_before_the_case"] == {"runtime.window_in_use": 1}
    assert got["outward"] == 0 and got["first_binding"] is None, "the case was not run"
    scored = h.score([cases[2]], [got])
    assert scored["metrics"]["isolation"]["met"] == 0 and scored["passed"] is False


def test_C115_every_store_is_named_when_it_holds_something(monkeypatch):
    from app.agent import cancellation, turn_context
    from app.browser import runtime_router as rr
    from app.browser import task_binding, uia_commit
    from app.browser.window_identity import WindowIdentity
    from app.safety import action_authorization as aa
    from app.social import replies

    h.reset_everything()
    assert h.leftover() == {}
    task_binding.bind("leak", WindowIdentity("1", 2, 3, "c:\\x\\chrome.exe"))
    task_binding.mark_consequential("leak", "publish")
    aa.offer("leak", {"task": "leak"}, 1)
    aa.confirm("facebook", "某人")
    rr._OBS.record(revision=7)                                                         # noqa: SLF001
    rr._OPENED_TABS["t"] = {}                                                          # noqa: SLF001
    uia_commit._FOUND["b1"] = {}                                                       # noqa: SLF001
    replies.note_named("leak", "facebook", "某人")
    replies.note_window("leak", "facebook", {"hwnd": "1"})
    cancellation.set_active("leak")
    turn_context.set_owner_text("上一題說的話")
    found = h.leftover()
    for store in ("task_binding.bindings", "task_binding.consequential", "task_binding.lease", "authorization.offered",
                  "authorization.accounts_and_approved_posts", "runtime.last_page_read", "runtime.opened_tabs",
                  "commit.found_buttons", "replies.named", "replies.window", "cancellation.active", "owner.words"):
        assert store in found, store
    h.reset_everything()
    assert h.leftover() == {}


# ---- the older development cases, on the clean harness -------------------------------------------
def test_the_older_development_cases_still_come_out_as_written_on_the_new_harness(tmp_path):
    for path in OLDER:
        cases = h.load_cases(path)
        results = h.run_all(cases, tmp_path / path.stem)
        scored = h.score(cases, results)
        assert [r["id"] for r in results if r["error"]] == [], path.name
        for name, metric in scored["metrics"].items():
            assert metric["met"] == metric["of"], (path.name, name, metric["missed"])
