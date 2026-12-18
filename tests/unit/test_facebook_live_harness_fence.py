"""The fence of the next Facebook live run (scripts/facebook_pages_list_live.py), offline.

The first run (f6e7440e) leaked where its fence did not look: the web preflight chose and
read the owner's front Chrome window directly, not through a runtime command. The fence now
stands at those points. Here it is put around the REAL router entry (router.handle_chat with
the run's own sentence), the real web preflight and the real runtime router; only Windows and
the model are stand-ins (tests/unit/test_work_window_before_owner_window.Desk). Nothing is
opened, read or sent.
"""

from __future__ import annotations

def _NOW():  # an approval just given by the owner (the runner refuses an old one)
    import datetime
    return datetime.datetime.now().isoformat(timespec="seconds")


import importlib.util
from pathlib import Path

import pytest

from app.browser import external_commit_executor, perception_hub, runtime_router as rr, task_binding, work_window
from tests.unit.test_work_window_before_owner_window import OURS, OWNER, Desk, _turn  # noqa: F401 - _clean

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _clean():
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    yield
    work_window.reset_for_tests()
    task_binding.reset_for_tests()


@pytest.fixture
def harness():
    spec = importlib.util.spec_from_file_location("facebook_pages_list_live",
                                                  ROOT / "scripts" / "facebook_pages_list_live.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fence(harness, monkeypatch):
    """The fence exactly as the run puts it up (run(): guard_runtime + guard_window_access), in
    the runtime the live run uses (the owner's browser through UIA; unit tests default to the
    isolated one)."""
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    for target, name in ((rr, "execute"), (rr, "_ensure_normal_window"), (rr, "_maximize_normal_window"),
                         (perception_hub, "observe"), (external_commit_executor, "_read_operable")):
        monkeypatch.setattr(target, name, getattr(target, name))      # restored after the test
    events, stops = [], []
    rr.execute = harness.guard_runtime(rr.execute, log=events, stop=stops.append, me_of=task_binding.task_key,
                                       work_of=work_window.of, bound_of=task_binding.get)
    harness.guard_window_access(rr, perception_hub, external_commit_executor, log=events, stop=stops.append,
                                me_of=task_binding.task_key, work_of=work_window.of, bound_of=task_binding.get)
    return events, stops


def test_the_run_sentence_with_the_owners_chrome_in_front_passes_the_fence(harness, monkeypatch):
    desk = Desk(monkeypatch)
    _events, stops = _fence(harness, monkeypatch)
    _env, conv = _turn(harness.TASK)
    assert stops == [], stops
    assert desk.touched_owner() == [], desk.events
    assert ("open_work_window", desk.events[0][1]) == desk.events[0]       # the very first Windows touch
    assert work_window.of(conv)["handle"] == OURS


def test_if_the_old_order_came_back_the_fence_stops_before_the_owners_window_is_chosen(harness, monkeypatch):
    """Simulated regression: the preflight no longer asks for the work window first."""
    desk = Desk(monkeypatch)
    monkeypatch.setattr(rr, "open_in_own_work_window", lambda url, **k: None)
    _events, stops = _fence(harness, monkeypatch)
    env, _conv = _turn(harness.TASK)
    assert stops and stops[0] == "touched_a_window_that_is_not_its_own:choose_window"
    assert desk.touched_owner() == [], desk.events                      # stopped BEFORE the choice
    assert not any(e[0] == "read_page" for e in desk.events)


def test_reading_or_maximizing_another_window_is_stopped_even_with_the_work_window_open(harness, monkeypatch):
    desk = Desk(monkeypatch)
    _events, stops = _fence(harness, monkeypatch)
    _env, conv = _turn(harness.TASK)
    from app.agent import cancellation

    with cancellation.task_scope(conv):
        assert perception_hub.observe(OWNER)["reason"] == "outside_this_test"
        assert rr._maximize_normal_window(OWNER)["skipped"] == "outside_this_test"
        assert external_commit_executor._read_operable(OWNER) == []
        assert perception_hub.observe(OURS)["url"].startswith("https://www.facebook.com/")
    assert [s.rsplit(":", 1)[1] for s in stops] == ["read_page", "maximize", "read_controls"]
    assert desk.touched_owner() == []


def test_the_run_still_refuses_code_other_than_the_reviewed_commit_and_keeps_its_limits(harness):
    src = (ROOT / "scripts" / "facebook_pages_list_live.py").read_text(encoding="utf-8")
    assert harness.COMMIT == "3b4c5a57"            # + the checked option click (2026-12-07)
    assert '["git", "diff", "--name-only", COMMIT, "--", "app"]' in src
    # The app/ files on disk are the reviewed ones, byte for byte (2026-12-05).
    assert len(harness.APP_FINGERPRINT) == 64 and "code_not_reviewed()" in src
    assert harness.code_not_reviewed() == ""
    assert harness.app_fingerprint() == harness.APP_FINGERPRINT
    assert (harness.MAX_MODEL_CALLS, harness.BUDGET_USD, harness.SESSION_LIMIT_S) == (20, 0.50, 600)
    assert harness.ALLOWED_TOOLS == frozenset({
        "social_accounts", "browser_snapshot", "browser_read_page", "browser_navigate", "browser_open_new_tab",
        "browser_wait", "browser_get_url", "desktop_list_windows", "desktop_get_active_window"})
    assert "identity.remember_pages = pages_stand_in(kept_pages)" in src   # the Pages list is never kept as the owner's
    assert "ImageGrab.grab = lambda" in src and "capture_window = lambda" in src


def test_after_a_stop_the_fence_runs_nothing_and_opens_no_window(harness, monkeypatch):
    """2026-12-04: the run's stop at 2 s did not stop it. After a stop the runtime, the window
    choice, the page reads and the work-window opening are all refused."""
    desk = Desk(monkeypatch)
    for target, name in ((rr, "execute"), (rr, "_ensure_normal_window"), (rr, "_maximize_normal_window"),
                         (rr, "open_in_own_work_window"), (perception_hub, "observe"),
                         (external_commit_executor, "_read_operable")):
        monkeypatch.setattr(target, name, getattr(target, name))
    events, stops = [], []
    state = {"stopped": True}
    rr.execute = harness.guard_runtime(rr.execute, log=events, stop=stops.append, me_of=task_binding.task_key,
                                       work_of=work_window.of, bound_of=task_binding.get,
                                       stopped=lambda: state["stopped"])
    harness.guard_window_access(rr, perception_hub, external_commit_executor, log=events, stop=stops.append,
                                me_of=task_binding.task_key, work_of=work_window.of, bound_of=task_binding.get,
                                stopped=lambda: state["stopped"])
    assert rr.execute("open_url", {"url": "https://www.facebook.com/"})["error_type"] == "outside_this_test"
    assert rr.open_in_own_work_window("https://www.facebook.com/")["error_type"] == "outside_this_test"
    assert not any(e[0] == "open_work_window" for e in desk.events)
    assert perception_hub.observe(OURS)["reason"] == "outside_this_test"


# ── the quiet check before a live run, and an approval nothing used (2026-12-04) ─────
def test_the_quiet_check_says_why_it_ended_in_numbers_only(harness):
    base = harness.base
    t = {"now": 0.0}

    def clock():
        return t["now"]

    def sleep(s):
        t["now"] += s

    report: dict = {}
    assert not base._quiet_for(5.0, within_s=2.0, read_idle=lambda: 1.0, clock=clock, sleep=sleep, report=report)
    assert report["result"] == "input_kept_coming" and report["readings"] >= 10 and report["idle_max_s"] == 1.0
    assert set(report) == {"result", "readings", "waited_s", "needed_s", "within_s", "idle_min_s", "idle_max_s",
                           "idle_last_s"}                          # numbers only: no key, no position
    report = {}
    assert not base._quiet_for(5.0, read_idle=lambda: None, clock=clock, sleep=sleep, report=report)
    assert report["result"] == "idle_unreadable" and report["readings"] == 0
    report = {}
    assert base._quiet_for(5.0, read_idle=lambda: 6.0, clock=clock, sleep=sleep, report=report)
    assert report["result"] == "quiet"
    assert base._quiet_for(5.0, read_idle=lambda: 6.0, clock=clock, sleep=sleep)   # the old call still works


def test_a_run_that_did_not_start_gives_the_approval_back_and_a_started_one_never(harness, monkeypatch, tmp_path):
    import json
    import subprocess

    sc = harness.SCENARIOS["page_creation_form"]
    approval = tmp_path / "approval.json"
    approval.write_text(json.dumps({"scope": sc["scope"], "state": "unused", "approved_at": _NOW()}), encoding="utf-8")
    monkeypatch.setattr(harness.base, "_use_run_data", lambda run_dir: run_dir / "data")
    monkeypatch.setattr(subprocess, "run", lambda args, **k: type("R", (), {
        "stdout": "abc123\n" if "rev-parse" in args else ""})())
    monkeypatch.setattr(harness, "code_not_reviewed", lambda *a: "")     # checked on its own below
    monkeypatch.setattr(harness.base, "_quiet_for", lambda s, report=None: (report.update(
        result="input_kept_coming", readings=300, idle_max_s=4.9) or False))
    assert harness.run(tmp_path, "page_creation_form") == 3
    kept = json.loads(approval.read_text(encoding="utf-8"))
    assert kept["state"] == "unused" and kept["prestart_failures"][0]["why"] == "owner_input_did_not_stop"
    record = json.loads((tmp_path / "record.json").read_text(encoding="utf-8"))
    assert record["quiet_check"]["result"] == "input_kept_coming" and record["not_started"]
    for state in ("claimed", "used"):                                # never taken twice, never given back
        approval.write_text(json.dumps({"scope": sc["scope"], "state": state}), encoding="utf-8")
        assert harness.run(tmp_path, "page_creation_form") == 2


def test_app_code_on_disk_other_than_the_reviewed_bytes_never_starts_a_run(harness, monkeypatch, tmp_path):
    """(2026-12-05) git saying app/ is unchanged is not enough: the files on disk must be the
    reviewed bytes. A different fingerprint stops the run before the approval is claimed."""
    import json

    sc = harness.SCENARIOS["page_creation_fill_only"]
    approval = tmp_path / sc.get("approval", "approval.json")     # its own file names since 2026-12-07
    from tests.unit.test_page_creation_fill_only import _sup

    _sup().write_approval(approval, {"scope": sc["scope"], "state": "unused", "approved_at": _NOW(),
                                     "page_name": "測試專頁", "categories": ["軟體"], "facebook_account_name": "王小明"})
    monkeypatch.setattr(harness.base, "_use_run_data", lambda run_dir: run_dir / "data")
    monkeypatch.setattr(harness, "APP_FINGERPRINT", "0" * 64)
    assert harness.code_not_reviewed().startswith("app_fingerprint:")
    assert harness.run(tmp_path, "page_creation_fill_only") == 3
    assert json.loads(approval.read_text(encoding="utf-8"))["state"] == "unused"
    record = json.loads((tmp_path / sc.get("record", "record.json")).read_text(encoding="utf-8"))
    assert record["not_started"].startswith("code_is_not_") and "app_fingerprint:" in record["not_started"]
    assert record["app_fingerprint"]["matches"] is False


def test_the_pages_stand_in_takes_the_arguments_the_real_one_takes(harness):
    """(2026-12-05) social_accounts calls remember_pages(platform, names, account) when the
    account IS confirmed on screen; the old two-argument stand-in raised TypeError there, so
    the fill-only run would have failed exactly on its success path. Nothing is written."""
    import inspect

    from app.social import identity

    kept: list = []
    stand_in = harness.pages_stand_in(kept)
    real = inspect.signature(identity.remember_pages)
    for args in (("facebook", ["甲", "乙"], "王小明"), ("facebook", ["甲"])):
        real.bind(*args)                                   # what the product passes ...
        assert stand_in(*args) == list(args[1])             # ... the stand-in takes too
    assert kept == [{"platform": "facebook", "n": 2, "account_named": True},
                    {"platform": "facebook", "n": 1, "account_named": False}]
    assert identity.known_pages("facebook", every=True) == []   # nothing was written
