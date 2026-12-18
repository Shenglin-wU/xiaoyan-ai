"""Two safeguards before the next real look (2026-12-10).

1. The observation page is started for ONE level. An old link once brought a 「填文字」
   consent into a run the owner had approved as 「看一眼」.
2. A session that makes no progress is stopped from outside. One once waited 47 minutes on
   a call that never came back. It is marked stuck, where its thread was is kept, its
   consent is taken back, and nothing it does if the call returns later reaches the page.

Offline: stand-in windows and pages, made-up Page names; no browser, no AI."""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from social_fixtures import ME, PAGE, REAL_PAGE_AS_PAGE, REAL_PAGE_URL, obs  # noqa: E402

from app.browser import runtime_router as rr  # noqa: E402
from app.social import identity, observation  # noqa: E402
from app.tools import results  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _own_data(tmp_path, monkeypatch):
    monkeypatch.setattr(observation, "_dir", lambda: tmp_path)
    monkeypatch.setenv(observation.REAL_ENV, "1")
    monkeypatch.delenv(observation.LEVEL_LOCK_ENV, raising=False)
    monkeypatch.setattr(rr, "_window_we_work_in", lambda: {"window_handle": "77"})
    monkeypatch.setattr(identity, "remember_pages", lambda *a, **k: None)
    observation._ABANDONED.clear()
    observation._RUNNING.update(id="", thread=0)
    yield
    observation._ABANDONED.clear()
    observation._RUNNING.update(id="", thread=0)


def _grant(level="look_and_open_composer"):
    acks = {"look": observation.PERSONAL_PAGE_ACKS,
            "look_and_open_composer": observation.PERSONAL_PAGE_COMPOSER_ACKS,
            "fill_draft": observation.PERSONAL_PAGE_FILL_ACKS}[level]
    return observation.grant(platform="facebook", kind="page", destination_name=PAGE, url=REAL_PAGE_URL,
                             identity=PAGE, minutes=10, level=level, account_kind=observation.PERSONAL,
                             where=observation.OWNER_TAB, manager_account=ME, acknowledged=list(acks),
                             draft_text="測試文字" if level == "fill_draft" else "")


# ── 1. the level the page was started for ─────────────────────────────────────
def test_with_a_level_named_only_that_level_can_be_agreed(monkeypatch):
    monkeypatch.setenv(observation.LEVEL_LOCK_ENV, "look_and_open_composer")
    assert observation.locked_level() == "look_and_open_composer"
    assert observation.consent_problem(_grant("look_and_open_composer")) == ""
    for other in ("fill_draft", "look"):
        with pytest.raises(ValueError, match="只開放「打開發文框看一眼」"):
            _grant(other)


def test_a_consent_of_another_level_made_earlier_cannot_start(monkeypatch):
    old = _grant("fill_draft")                                  # made before the page was started this way
    monkeypatch.setenv(observation.LEVEL_LOCK_ENV, "look_and_open_composer")
    assert "只開放" in observation.consent_problem(old)
    with pytest.raises(PermissionError, match="只開放"):
        observation.start(old["id"])


def test_without_a_level_named_nothing_changes_and_a_made_up_level_locks_nothing(monkeypatch):
    assert observation.locked_level() == ""
    assert observation.consent_problem(_grant("fill_draft")) == ""
    monkeypatch.setenv(observation.LEVEL_LOCK_ENV, "everything")
    assert observation.locked_level() == ""


def test_the_page_is_told_the_level_it_was_started_for(monkeypatch):
    from app.social import observation_plan

    monkeypatch.setenv(observation.LEVEL_LOCK_ENV, "look_and_open_composer")
    plan = observation_plan.plan()
    assert plan["level_lock"] == "look_and_open_composer"
    assert plan["level_names"]["look_and_open_composer"] == "打開發文框看一眼"
    page = (ROOT / "app" / "static" / "social_observe.html").read_text(encoding="utf-8")
    assert "lockbanner" in page and "PLAN.level_lock" in page and "stuck_no_progress" in page


def test_the_real_observation_page_does_not_start_without_a_level():
    env = {**os.environ, "XIAOYAN_REAL_OBSERVATION": "1", "PHASE1_PORT": "8899"}
    env.pop("XIAOYAN_OBSERVATION_LEVEL", None)
    got = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "scripts" / "phase1_preview.py")],
                         env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert got.returncode == 2 and "-Level" in got.stdout
    launcher = (ROOT / "scripts" / "observe_real_page.ps1").read_text(encoding="utf-8")
    assert "Mandatory = $true" in launcher and "XIAOYAN_OBSERVATION_LEVEL" in launcher


# ── 2. a session that makes no progress ───────────────────────────────────────
class Page:
    """The owner's tab: the Page; one call can be made to hang until released."""

    def __init__(self, hang_on=""):
        self.hang_on, self.release, self.calls = hang_on, threading.Event(), []
        self.hanging = threading.Event()
        self.open = False

    def dispatch(self, tool, args):
        self.calls.append(tool)
        if tool == self.hang_on and not self.release.is_set():
            self.hanging.set()
            self.release.wait(10)
        if tool == "browser_click":
            self.open = True
        return results.ok("", {})


def _start_in_background(page, *, window=None):
    c = _grant()
    s = observation.start(c["id"])

    @contextlib.contextmanager
    def ok_window():
        yield {"ok": True, "handle": "77", "tab_id": "1.1"}

    def observe(guard, handle, consent, evidence, step):
        guard("browser_snapshot", {})
        els = [{**e, "ref": f"r{i}", "bounds": e.get("bounds") or [10, 10 + 30 * i, 300, 35 + 30 * i]}
               for i, e in enumerate(REAL_PAGE_AS_PAGE)]
        return obs(REAL_PAGE_URL, els, "x")

    out = {}
    t = threading.Thread(target=lambda: out.update(r=observation.run(
        s["id"], dispatch=page.dispatch, window=window or ok_window, observe=observe,
        tab_now=lambda h: {"tab_id": "1.1", "url": REAL_PAGE_URL, "reason": ""})), daemon=True)
    t.start()
    return c, s, t, out


def _wait(cond, limit=8.0):
    end = time.time() + limit
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_a_call_that_never_returns_is_stopped_said_and_its_consent_taken_back(monkeypatch):
    monkeypatch.setattr(observation, "STUCK_AFTER_S", 0.4)
    monkeypatch.setattr(observation, "WATCH_EVERY_S", 0.05)
    page = Page(hang_on="browser_click")                        # the press on the composer entry hangs
    c, s, t, out = _start_in_background(page)
    assert page.hanging.wait(5)
    assert _wait(lambda: (observation.get_session(s["id"]) or {}).get("stuck"))
    rec = observation.get_session(s["id"])
    assert rec["state"] == "held" and rec["hold_reasons"] == ["stuck_no_progress"] and rec["stop"] is True
    assert rec["stuck"]["after_s"] >= 0.4 and rec["stuck"]["steps_done"] == ["check_tab", "look"]
    where = " ".join(rec["stuck"]["stack"])
    assert "dispatch" in where and "observation.py" in where   # where the thread was, as file:line function
    assert all(":" in line for line in rec["stuck"]["stack"])
    assert observation.get_consent(c["id"])["revoked"] is True

    # While it may still come back, no other session starts.
    other = observation.start(_grant()["id"])
    refused = observation.run(other["id"], dispatch=page.dispatch)
    assert refused["state"] == "refused" and refused["hold_reasons"] == ["previous_session_stuck_restart_the_page"]

    # The call comes back: nothing more reaches the page, and the stuck verdict stands.
    before = list(page.calls)
    page.release.set()
    t.join(5)
    assert not t.is_alive()
    assert page.calls == before                                 # no Escape, no read, nothing
    rec = observation.get_session(s["id"])
    assert rec["state"] == "held" and rec["stuck"] and rec["hold_reasons"] == ["stuck_no_progress"]
    assert observation._RUNNING["id"] == ""                     # it came back: the next one may start


def test_a_hang_before_the_first_step_is_caught_too(monkeypatch):
    monkeypatch.setattr(observation, "STUCK_AFTER_S", 0.3)
    monkeypatch.setattr(observation, "WATCH_EVERY_S", 0.05)
    release, entered = threading.Event(), threading.Event()

    @contextlib.contextmanager
    def hanging_window():
        entered.set()
        release.wait(10)                                        # choosing the window never answers
        yield {"ok": True, "handle": "77", "tab_id": "1.1"}

    page = Page()
    c, s, t, out = _start_in_background(page, window=hanging_window)
    assert entered.wait(5)
    assert _wait(lambda: (observation.get_session(s["id"]) or {}).get("stuck"))
    assert observation.get_session(s["id"])["stuck"]["steps_done"] == []
    release.set()
    t.join(5)
    assert page.calls == []                                     # nothing was read or pressed at all
    assert observation.get_session(s["id"])["state"] == "held"


def test_a_session_making_progress_is_left_alone(monkeypatch):
    monkeypatch.setattr(observation, "STUCK_AFTER_S", 0.4)
    monkeypatch.setattr(observation, "WATCH_EVERY_S", 0.05)
    page = Page()
    c, s, t, out = _start_in_background(page)
    t.join(5)
    rec = observation.get_session(s["id"])
    assert not rec.get("stuck") and rec["state"] in ("finished", "held")
    assert observation._RUNNING["id"] == "" and s["id"] not in observation._ABANDONED


def test_the_guard_refuses_everything_for_a_session_stopped_as_stuck():
    calls = []
    guard = observation.ReadOnlyGuard(lambda t, a: calls.append(t), host="www.facebook.com",
                                      level="look_and_open_composer", session_id="abc")
    guard("browser_snapshot", {})
    observation._ABANDONED.add("abc")
    for tool, args in (("browser_snapshot", {}), ("browser_press_key", {"key": "Escape"})):
        with pytest.raises(observation.ActionRefused, match="卡住"):
            guard(tool, args)
    assert calls == ["browser_snapshot"]
