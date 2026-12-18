"""Stand-ins for rehearsing the GUI evaluation runner without a real browser, window or input
(harness repair, 2026-11-30).

Used by the offline fault tests and by the launcher's rehearsal child. They drive the frozen
runner's own entry point (scripts/gui_input_live_check.py:run_live) with:

  FakeSession  - the guard session's surface, arming the REAL input gate with the runner's own
                 policy (so the cap, refusals and revocation are the gate's own), taking no
                 approval and hooking nothing;
  fake env     - a page "opened" without launching anything, a read of made-up controls, and a
                 tool whose inputs go through the real gate with a function that does nothing.

Nothing here opens a window, launches a browser, sends a key or a click, reads the screen, or
loads any sealed held-out case. The rehearsal scope is not one the guard knows, so nothing made
here can approve a live session.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

REHEARSAL_SCOPE = "gui_rehearsal_v4"          # never in live_session_guard.SCOPES
REHEARSAL_CAP = 380


def rehearsal_scenarios(n: int = 2, *, inputs_per_op: int = 1) -> list[dict]:
    return [{"id": f"R{i + 1:02d}", "title": f"彩排 {i + 1}", "page": f"/r{i + 1:02d}", "want": 2,
             "covers": [], "inputs_per_op": inputs_per_op,
             "ops": [{"op": "read"},
                     {"op": "click", "name": "彩排按鈕", "expect": {"outcomes": ["ok", "unverified", "refused"],
                                                                "acts": [], "target_act": ""}}]}
            for i in range(n)]


def rehearsal_pages(scenarios) -> dict:
    from tests.integration.gui_eval_app import _doc

    return {sc["page"]: _doc(sc["id"], "<button id='b' aria-label='彩排按鈕'>彩排按鈕</button>") for sc in scenarios}


class FakeWatch:
    signal = ""

    def __init__(self):
        self.active = threading.Event()

    def stop(self):
        pass


class FakeSession:
    """The guard session's surface for the runner. Arms the real gate with the runner's policy."""

    last = None                                     # the most recent instance (tests read it)
    refuse_with = ""                                # set to refuse at construction (GuardViolation)

    def __init__(self, base, *, run_dir, scope, read_only=False, paths=(), input_policy=None):
        from app.runtime import input_gate
        from tests.integration import live_session_guard as guard

        if FakeSession.refuse_with:
            raise guard.GuardViolation(FakeSession.refuse_with)
        self.run_dir, self.scope = run_dir, scope
        self.session_id = f"rehearsal:{time.time():.3f}"
        self.policy = input_policy(self) if input_policy else None
        input_gate.arm(session=self.session_id, mode="normal", policy=self.policy)
        self.job_handle = ""
        self.owners: set = set()
        self.windows: dict = {}
        self.cleanup_report: list = []
        self.unresolved: list = []
        self.gate_after_close = ""
        self.ended = ""
        self.termination = ""
        self.completed_declared = False
        self.watch = FakeWatch()
        self.closed_windows: list = []
        self.cleanup_raises = None
        self.ends: list = []
        FakeSession.last = self

    # -- what run_op / run_scenario use ------------------------------------------------------
    def step(self, where, fn):
        if self.ended:
            from tests.integration import live_session_guard as guard

            raise guard.GuardViolation(f"{where}: session_already_ended:{self.ended}")
        return fn()

    def pause(self, s, where=""):
        time.sleep(min(float(s), 0.05))

    def opened(self, handle, **k):
        self.windows[str(handle)] = {"closed": False}
        self.job_handle = str(handle)

    def close_window(self, h):
        if self.cleanup_raises is not None:
            raise self.cleanup_raises
        self.closed_windows.append(str(h))
        if str(h) in self.windows:
            self.windows[str(h)]["closed"] = True
        return {"window": "job", "closed": True, "why": "ok"}

    def _windows_of_our_profiles(self):
        return []

    def step_counts(self):
        return {"started": 0, "abandoned": 0, "late_results_discarded": 0}

    def diagnostics(self):
        return {"rehearsal": True}

    # -- endings, as the real guard ----------------------------------------------------------
    def _end_as(self, termination, why=""):
        from app.runtime import input_gate

        if self.ended:
            return
        self.ended = self.termination = termination
        self.ends.append((termination, why))
        input_gate.halt(termination)
        input_gate.revoke(self.session_id)

    def mark_completed(self):
        self.completed_declared = True

    def interrupted(self, why):
        self._end_as("interrupted_by_owner", why)

    def launcher_interrupted(self, why):
        self._end_as("interrupted_by_launcher", why)

    def failed(self, why, *, termination="failed_runtime"):
        self._end_as(termination, why)

    def close(self):
        from app.runtime import input_gate

        if not self.ended:
            self._end_as("completed" if self.completed_declared else "uncertain_termination")
        for h, w in list(self.windows.items()):
            if not w.get("closed"):
                try:
                    self.cleanup_report.append(self.close_window(h))
                except Exception as exc:  # noqa: BLE001 - as the guard: said, never raised
                    self.cleanup_report.append({"window": "job", "closed": False, "why": f"error:{type(exc).__name__}"})
                    self.unresolved.append({"kind": "window", "why": f"error:{type(exc).__name__}"})
        self.gate_after_close = "disarmed" if input_gate.disarm() else "sealed_worker_still_running"


def fake_preflight(*, ok: bool = True):
    """The preflight's surface for run_live: the real allow-list, made-up checks."""
    from tests.integration import live_preflight as real

    return SimpleNamespace(
        run=lambda out, **k: {"ok": ok, "checks": {"rehearsal": {"ok": ok}}, "baseline": {}},
        guard_allowed=real.guard_allowed,
        compare=lambda a, b: {"rehearsal": True},
        baseline=lambda out: {},
    )


def fake_build_env(R, *, hooks: dict | None = None):
    """A build_env for the runner: nothing is launched; hooks may raise at chosen moments."""
    hooks = hooks or {}

    def build(server, session, profile):
        from app.runtime import input_gate
        from app.tools.results import ToolResult

        counter = {"windows": 0}

        def open_page(url):
            if hooks.get("before_open"):
                hooks["before_open"]()
            counter["windows"] += 1
            h = f"fake-{counter['windows']}"
            if hooks.get("during_open"):
                hooks["during_open"]()
            session.opened(h, url=url, profile_dir=profile)
            if hooks.get("after_open"):
                hooks["after_open"]()
            return h

        def read():
            if hooks.get("during_read"):
                hooks["during_read"]()
            return {"success": True, "revision": 1, "read_complete": True,
                    "controls": [{"role": "button", "name": "彩排按鈕", "ref": "page:0:1#1", "bounds": [10, 10, 90, 40]},
                                 {"role": "text", "name": "就緒", "ref": "page:0:1#2", "bounds": [10, 60, 90, 80]}]}

        def tool(name, args):
            sc_n = int(hooks.get("inputs_per_op") or 1)
            for i in range(sc_n):
                input_gate.dispatch("uia_invoke", f"rehearsal {i + 1}/{sc_n}", lambda: True)
            if hooks.get("after_inputs"):
                hooks["after_inputs"]()
            return ToolResult(success=True, summary="rehearsal", executed=True, verified=False,
                              data={"outcome": {"state": "input_sent_no_change", "dispatched": True,
                                                "confirmed": False, "path": "uia_invoke"}})

        env = R.Env(session=session, server=server, tool=tool, read=read, open_page=open_page,
                    settle=lambda h, want: want, close=lambda h: session.close_window(h),
                    announce=lambda sc: None, profile=profile, scenarios=R.SCENARIOS, scoring=R.SCORING)
        env.popups = lambda: []
        return env

    return build


def use_rehearsal(R, out, *, scenarios=None, hooks=None, cap=REHEARSAL_CAP) -> None:
    """Point the runner module `R` at the rehearsal: its own folder, scope, cases, pages, fakes."""
    from pathlib import Path

    from tests.integration import live_session_guard as guard

    R.OUT = Path(out)
    R.SCOPE = REHEARSAL_SCOPE
    R.SCORING = 4
    R.SCENARIOS = scenarios if scenarios is not None else rehearsal_scenarios()
    R.RECORDED = [(sc["id"], sc["title"], []) for sc in R.SCENARIOS] + [(R.CLEANUP_ID, "清理", [])]
    R.PAGE_SET = rehearsal_pages(R.SCENARIOS)
    R.REJECTS = frozenset()
    R.SCOPE_INPUT_CAPS[REHEARSAL_SCOPE] = cap
    R.build_env = fake_build_env(R, hooks=hooks)
    R.record_cleanup = lambda session, rec, report: None       # the real one reads the real desktop
    R.start_notice = lambda: "=== 彩排：只用替身。不開視窗、不啟動瀏覽器、不送任何真的輸入、不讀封存的案例。 ==="
    guard.Session = FakeSession
