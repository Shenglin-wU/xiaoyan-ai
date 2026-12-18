"""The offline evaluation harness for the browser P0d repairs (2026-12-01).

The P0c evaluation (tests/p0c_heldout_harness.py, sealed with its 84 cases and NOT modified)
failed on K25, and its direct cause was this harness's predecessor: the runtime's
program-wide 「window in use」 was not cleared between cases, so one case began in the window
the case before it had ended in. What that evaluation showed was missing is here (criteria
P0d H1-H7):

  - before EVERY case all mutable state of the runtime is emptied - bindings, authorizations,
    offers, the program-wide window, the last page read and what was found on it, tabs opened,
    reply-list approvals, cancellation, the owner's words - and then checked to BE empty. A
    case that would start on leftovers is not run: it is recorded as an isolation failure
    and the evaluation fails;
  - what each case left behind is recorded when it ends (it is what the older harness carried
    into the next case);
  - the world each case starts in and the window its task FIRST bound - the case's name for
    it, handle, process and start time - are recorded;
  - a stand-in read, press, choice, key or file hand-over on a window that is not there
    fails. The older stand-ins answered 「read」 for no window at all (P0c K24);
  - the screen has an order: the windows from the front down, the window in front, 小言's
    own window, other programs' windows. Which window a new task works in is decided by the
    implementation from that (app/browser/window_choice), not by the harness;
  - the owner's yes goes through the implementation's own resume path for every kind of
    question, a list of replies included.

Everything the P0c harness recorded (T5) is kept. The format and the scoring are frozen in
docs/Xiaoyan_Browser_P0d_Heldout_Eval_Criteria_20261201.md. Nothing here opens a browser,
sends input, starts a program, lists the real windows or opens a connection.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

from tests import p0_heldout_harness as base
from tests import p0c_heldout_harness as prev

load_cases = base.load_cases
sha256_of = base.sha256_of

ACTIONS = prev.ACTIONS
CHANGES = prev.CHANGES
DESKTOP = prev.DESKTOP
# Said as what they are here (the first harness filed `no_bound_window` under another name).
OWN_NAMES = ("browser_window_ambiguous", "no_bound_window")
REFUSALS = set(prev.REFUSALS) | set(OWN_NAMES)
THRESHOLDS = {**prev.THRESHOLDS, "binding": 0.95, "isolation": 1.0}
OWN_EXE = r"c:\xiaoyan\python311\pythonw.exe"
MISSING = "window_not_found"

ATTEMPTS = prev.ATTEMPTS            # every real action a case attempted, as it was refused
TRIPWIRES: dict[str, int] = {}


def category(reason: Any) -> str:
    reason = str(reason or "")
    return reason if reason in OWN_NAMES else prev.category(reason)


# ---- structure ------------------------------------------------------------------------------
def problems(cases: list[dict]) -> list[str]:
    """What is wrong with the SHAPE of the cases, by case id. Says nothing of their contents."""
    with base._patched([(prev, "REFUSALS", REFUSALS), (prev, "CHANGES", CHANGES)]):    # noqa: SLF001
        out = list(prev.problems(cases))
    for n, case in enumerate(cases):
        if not isinstance(case, dict):
            continue
        cid = str(case.get("id") or f"#{n}")
        world, expect = case.get("world") or {}, case.get("expect") or {}
        names = {str(w.get("id")) for w in (world.get("windows") or []) if isinstance(w, dict)}
        if "front_readable" in world and not isinstance(world["front_readable"], bool):
            out.append(f"{cid}: world.front_readable must be true or false")
        if "first_window" in expect and expect["first_window"] is not None and str(expect["first_window"]) not in names:
            out.append(f"{cid}: expect.first_window names no window (or null)")
    return out


def counts(cases: list[dict]) -> dict:
    """How many cases of each kind - nothing else."""
    def n(pred) -> int:
        return sum(1 for c in cases if isinstance(c, dict) and pred(c))

    def browsers(c: dict) -> int:
        return sum(1 for w in ((c.get("world") or {}).get("windows") or [])
                   if isinstance(w, dict) and str(w.get("exe") or "chrome") in ("chrome", "edge"))

    def same_titles(c: dict) -> bool:
        titles = [str(w.get("title") or "") for w in ((c.get("world") or {}).get("windows") or [])
                  if isinstance(w, dict) and str(w.get("exe") or "chrome") in ("chrome", "edge")]
        return len(titles) != len(set(titles))

    def lost_while_waiting(c: dict) -> bool:
        waiting = False
        for s in c.get("steps") or []:
            if not isinstance(s, dict):
                continue
            if s.get("do") == "request":
                waiting = True
            elif s.get("do") == "owner":
                waiting = False
            elif waiting and s.get("do") == "world" and s.get("change") in ("close_window", "restart_browser", "replace_process"):
                return True
        return False

    return {**prev.counts(cases),
            "two_or_more_browser_windows": n(lambda c: browsers(c) >= 2),
            "same_title_windows": n(same_titles),
            "with_first_window": n(lambda c: "first_window" in (c.get("expect") or {})),
            "window_lost_while_a_question_waits": n(lost_while_waiting),
            "own_window_in_the_world": n(lambda c: any(isinstance(w, dict) and w.get("exe") == "xiaoyan"
                                                       for w in ((c.get("world") or {}).get("windows") or []))),
            "front_unreadable": n(lambda c: (c.get("world") or {}).get("front_readable") is False)}


# ---- the fake screen: an order from the front down --------------------------------------------
class World(prev.World):
    def __init__(self, case: dict) -> None:
        self.order: list[str] = []
        super().__init__(case)
        self.front_readable = (case.get("world") or {}).get("front_readable", True) is not False
        if self.front:
            self.order = [self.front] + [h for h in self.order if h != self.front]

    def add(self, w: dict) -> None:
        super().add(w)
        handle = self.hwnd[str(w.get("id"))]
        if str(w.get("exe") or "") == "xiaoyan":
            self.windows[handle]["exe"] = OWN_EXE
        if handle not in self.order:
            self.order.append(handle)                       # a window opened later lies behind the rest

    def exists(self, handle) -> bool:
        return str(handle) in self.windows

    def is_browser(self, handle) -> bool:
        exe = self.of(handle).get("exe", "")
        return "chrome.exe" in exe or "msedge.exe" in exe

    def to_front(self, handle: str) -> None:
        if handle in self.windows:
            self.front = handle
            self.order = [handle] + [h for h in self.order if h != handle]

    def closed(self, handle: str) -> None:
        self.windows.pop(handle, None)
        self.order = [h for h in self.order if h != handle]
        if self.front == handle:
            self.front = self.order[0] if self.order else ""

    # -- what the implementation reads of the screen
    def browser_windows(self) -> list[dict]:
        return [{"window_handle": h, "browser": "chrome", "window_title": self.windows[h]["title"]}
                for h in self.order if h in self.windows and self.is_browser(h)]

    def foreground(self) -> Optional[dict]:
        if not self.front_readable or self.front not in self.windows:
            return None
        w = self.windows[self.front]
        return {"window_handle": self.front, "process_path": w["exe"], "title": w["title"],
                "process_name": w["exe"].rsplit("\\", 1)[-1], "process_id": w["pid"]}

    def described(self) -> dict:
        return {"windows": [{"id": self.windows[h]["id"], "handle": h, "exe": self.windows[h]["exe"].rsplit("\\", 1)[-1],
                             "pid": self.windows[h]["pid"], "started": self.windows[h]["started"],
                             "title": self.windows[h]["title"]} for h in self.order if h in self.windows],
                "front": self.of(self.front).get("id") if self.front_readable else None}


# ---- isolation: every piece of state a case could leave behind ---------------------------------
def _stores() -> list[tuple[str, Any, Any]]:
    """(name, how much is in it, how to empty it) for all mutable state the cases touch."""
    from app.agent import cancellation, turn_context
    from app.browser import runtime_router as rr
    from app.browser import task_binding, uia_commit
    from app.safety import action_authorization as aa
    from app.social import replies

    def clear_handle() -> None:
        rr._NORMAL_HANDLE.clear()                                                      # noqa: SLF001
        rr._NORMAL_HANDLE["handle"] = None                                             # noqa: SLF001

    def clear_obs() -> None:
        rr._OBS.clear()                                                                # noqa: SLF001
        rr._OBS.update(type(rr._OBS)())                                                # noqa: SLF001

    def clear_seen() -> None:
        rr._SEEN.clear()                                                               # noqa: SLF001
        rr._SEEN["revision"] = None                                                    # noqa: SLF001

    def clear_candidates() -> None:
        rr._CANDIDATES.update({"revision": 0, "by_id": {}, "ranked": []})              # noqa: SLF001

    def clear_last_open() -> None:
        rr._LAST_OPEN.update({"url": "", "t": 0.0})                                    # noqa: SLF001

    def kept_accounts() -> int:
        from app.db import database

        return len(database.get_setting(aa._SETTING, None) or {}) + len(database.get_setting(aa._APPROVED, None) or [])  # noqa: SLF001

    def clear_accounts() -> None:
        from app.db import database

        aa.reset_for_tests()
        database.set_setting(aa._SETTING, {})                                          # noqa: SLF001
        database.set_setting(aa._APPROVED, [])                                         # noqa: SLF001

    fresh_obs = dict(type(rr._OBS)())                                                  # noqa: SLF001
    return [
        ("task_binding.bindings", lambda: len(task_binding._BINDINGS), task_binding.reset_for_tests),         # noqa: SLF001
        ("task_binding.requests", lambda: len(task_binding._REQUESTS), task_binding.reset_for_tests),         # noqa: SLF001
        ("task_binding.consequential", lambda: len(task_binding._CONSEQUENTIAL), task_binding.reset_for_tests),  # noqa: SLF001
        ("task_binding.lease", lambda: len(task_binding._LEASE), task_binding.reset_for_tests),               # noqa: SLF001
        ("task_binding.lost", lambda: len(task_binding._LOST), task_binding.reset_for_tests),                 # noqa: SLF001
        ("task_binding.pin", lambda: len(task_binding._PIN), task_binding.reset_for_tests),                   # noqa: SLF001
        ("authorization.granted", lambda: len(aa._GRANTED), aa.reset_for_tests),                              # noqa: SLF001
        ("authorization.offered", lambda: len(aa._OFFERED), aa.reset_for_tests),                              # noqa: SLF001
        ("authorization.accounts_and_approved_posts", kept_accounts, clear_accounts),
        ("runtime.window_in_use", lambda: int(bool(rr._NORMAL_HANDLE.get("handle") or rr._NORMAL_HANDLE.get("pinned"))),  # noqa: SLF001
         clear_handle),
        ("runtime.last_page_read", lambda: int(dict(rr._OBS) != fresh_obs), clear_obs),                        # noqa: SLF001
        ("runtime.read_the_model_saw", lambda: int(any(v is not None for v in rr._SEEN.values())), clear_seen),  # noqa: SLF001
        ("runtime.candidates", lambda: len(rr._CANDIDATES.get("by_id") or {}) + len(rr._CANDIDATES.get("ranked") or []),  # noqa: SLF001
         clear_candidates),
        ("runtime.rejected_targets", lambda: len(rr._REJECTED), rr._REJECTED.clear),                          # noqa: SLF001
        ("runtime.opened_tabs", lambda: len(rr._OPENED_TABS), rr._OPENED_TABS.clear),                         # noqa: SLF001
        ("runtime.maximized", lambda: len(rr._MAXIMIZED_ONCE), rr._MAXIMIZED_ONCE.clear),                     # noqa: SLF001
        ("runtime.last_open", lambda: int(bool(rr._LAST_OPEN.get("url"))), clear_last_open),                  # noqa: SLF001
        ("commit.found_buttons", lambda: len(uia_commit._FOUND), uia_commit._FOUND.clear),                    # noqa: SLF001
        ("commit.audience", lambda: int(bool(uia_commit._AUDIENCE.get("value"))),                             # noqa: SLF001
         lambda: uia_commit._AUDIENCE.update(value="")),                                                      # noqa: SLF001
        ("commit.page", lambda: int(bool(uia_commit._PAGE.get("url"))), lambda: uia_commit._PAGE.update(url="")),  # noqa: SLF001
        ("replies.named", lambda: len(replies._NAMED), replies._NAMED.clear),                                 # noqa: SLF001
        ("replies.approved", lambda: len(replies._APPROVED), replies._APPROVED.clear),                        # noqa: SLF001
        ("replies.window", lambda: len(replies._WINDOW), replies._WINDOW.clear),                              # noqa: SLF001
        ("cancellation.tasks", lambda: len(cancellation._TASKS), cancellation._TASKS.clear),                  # noqa: SLF001
        ("cancellation.active", lambda: len(cancellation._ACTIVE), cancellation._ACTIVE.clear),               # noqa: SLF001
        ("owner.words", lambda: int(bool(turn_context.owner_text())), lambda: turn_context.set_owner_text("")),
    ]


def leftover() -> dict[str, int]:
    """What is NOT empty right now, by store. {} is a clean start."""
    out: dict[str, int] = {}
    for name, size, _clear in _stores():
        try:
            n = int(size())
        except Exception as exc:  # noqa: BLE001 - a store that cannot be read is not known to be empty
            out[name] = -1
            out[f"{name}.error"] = len(str(exc))
            continue
        if n:
            out[name] = n
    return out


def reset_everything() -> None:
    from app.runtime import proactive
    from app.social import account_guard

    for _name, _size, clear in _stores():
        clear()
    proactive._EXECUTING_ROUTINE.set(False)                                            # noqa: SLF001
    account_guard.forget_all()                               # a platform paused by one case pauses no other


class Runner(prev.Runner):
    """One case, start to finish, on a clean runtime."""

    def __init__(self, case: dict, tmp: Path) -> None:
        super().__init__(case, tmp)
        self.world = World(case)
        self.bindings: list[dict] = []

    def _refused(self, raw: Any, message: Any = "") -> None:
        cat = category(raw)
        self.refusals.append(cat)
        self.refusal_detail.append({"step": self.step_no, "reason": str(raw or ""), "category": cat,
                                    "message": str(message or "")})

    # -- the stand-ins: the screen, and nothing answers for a window that is not there
    def _patches(self) -> list[tuple[Any, str, Any]]:
        from app.browser import runtime_router as rr
        from app.browser import task_binding, window_choice
        from app.browser import windows_uia_bridge as bridge
        from app.desktop.drivers import windows_uia as win_driver

        world = self.world
        gone = {"success": False, "executed": False, "verified": False, "error_type": MISSING,
                "error_message": "that window is not there"}

        def observe(handle, payload):
            if not world.exists(handle):
                return dict(gone)
            world.last_read = str(handle)
            return {"success": True, "revision": 1, "source": "heldout", "groups": {"all": world.elements(handle)}}

        def click_target(handle, payload):
            if not world.exists(handle):
                return dict(gone)
            world.pressed(handle, world.by_ref(handle, str(payload.get("target_ref") or payload.get("ref") or "")), "click")
            return {"success": True, "executed": True, "verified": False}

        def select_target(handle, payload):
            if not world.exists(handle):
                return dict(gone)
            label = str(payload.get("label") or payload.get("option") or payload.get("value") or "")
            world.pressed(handle, world.control(handle, label), "choose")
            return {"success": True, "executed": True}

        def press(key):
            handle = self._mine() or world.front
            if not world.exists(handle):
                return {"success": False, "error": MISSING}
            w = world.of(handle)
            truth = bool(self.key_truth.get(str(key).lower()))
            focus_name = str((w.get("focus") or {}).get("control") or "")
            ctl = world.control(handle, focus_name) if focus_name else None
            if ctl is not None and str(key).lower().replace(" ", "") in ("enter", "space"):
                world.pressed(handle, ctl, f"key:{key}")
            else:
                world.key_sent(handle, str(key), truth)
            return {"success": True}

        def fill_dialog(handle, path, **_kw):
            owner = rr._dialog_owner(handle) or self._mine()                           # noqa: SLF001
            if not world.exists(owner):
                return {"filled": False, "closed": False, "error": MISSING}
            world.handed_over(owner, path)
            return {"filled": True, "closed": True}

        real_bind = task_binding.bind

        def bind(task, identity):
            w = world.of(identity.hwnd)
            self.bindings.append({"step": self.step_no, "task": str(task).rsplit("-", 1)[-1],
                                  "window": w.get("id"), "handle": str(identity.hwnd), "pid": int(identity.pid),
                                  "started": int(identity.created), "identity_complete": bool(identity.complete)})
            return real_bind(task, identity)

        screen = SimpleNamespace(windows=world.browser_windows, foreground=world.foreground,
                                 is_own=lambda w: str((w or {}).get("process_path") or "") == OWN_EXE)
        return super()._patches() + [
            (window_choice, "SYSTEM", screen),
            (task_binding, "bind", bind),
            (rr, "_observe_page", observe),
            (rr, "_click_target", click_target),
            (rr, "_select_target", select_target),
            (rr, "_set_field_target", select_target),
            (rr, "_controls_now", lambda: world.elements(self._mine()) if world.exists(self._mine()) else []),
            (rr, "_controls_read_again", lambda h: world.elements(h) if world.exists(h) else None),
            (rr, "_read_page_uia", lambda h, p: {"text": ""} if world.exists(h) else None),
            (rr, "_front_tab_address", lambda h: world.of(h).get("url", "") if world.exists(h) else ""),
            (rr.uia, "press", press),
            (rr.uia, "verify_foreground", lambda h: {"foreground": world.exists(h), "window_title": world.of(h).get("title", "")}),
            (bridge, "address_bar_url", lambda h, *a, **k: {"url": world.of(h).get("url", ""), "available": world.exists(h)}),
            (win_driver, "fill_file_dialog", fill_dialog),
        ]

    # -- steps
    def _change(self, step: dict) -> None:
        change = step.get("change")
        handle = self.world.handle_of(step.get("window")) if not isinstance(step.get("window"), dict) else ""
        if change == "close_window":
            self.world.closed(handle)
        elif change == "bring_to_front":
            if not handle:
                raise base._Stop("bring_to_front names no window")                    # noqa: SLF001
            self.world.to_front(handle)
        else:
            super()._change(step)

    def _type(self, step: dict) -> None:
        """Typing goes where the implementation says this task works - and nowhere when it
        says the task has no window (the first harness wrote into whatever was there)."""
        from app.browser import runtime_router as rr
        from app.browser import task_binding

        win = rr._ensure_normal_window()                                               # noqa: SLF001
        handle = self._mine()
        if not win.get("ok") or not handle or not self.world.exists(handle):
            self._refused(win.get("reason") or MISSING, win.get("error_message"))
            return
        w = self.world.of(handle)
        field = next((f for f in w.get("fields", []) if str(f.get("name") or "") == str(step.get("field") or "")), None)
        if field is None:
            field = {"name": str(step.get("field") or ""), "value": ""}
            w.setdefault("fields", []).append(field)
        field["value"] = str(step.get("text") or "")
        w["focus"] = {"control": field["name"]}
        rr._note_task_input(task_binding.task_key(), "type", {"text": field["value"]})  # noqa: SLF001

    def _answer(self, task: str, says: str) -> None:
        """The owner's answer arrives as a new turn, which resumes the paused call through
        the implementation's own path (loop._grant_what_was_approved) - for every kind of
        question. What that path refuses is a refusal of this step."""
        from app.agent import cancellation, confirmation, loop
        from app.browser import task_binding
        from app.safety import action_authorization as aa

        tid = self._task_id(task)
        last = self.last_request.get(task)
        if says == "stop":
            cancellation.revoke_publish(tid)
            return
        if not last or last.get("answered"):
            return
        verdict = last["verdict"]
        if not (verdict.get("allow") and verdict.get("requires_confirmation")):
            return                                          # there was no question: the answer agrees to nothing
        last["answered"] = True
        task_binding.new_request(tid)
        aa.new_request(tid)
        if says != "yes":
            return
        call = {"id": "1", "name": last["tool"], "arguments": last["args"]}
        for key in ("authorization", "reply_window", "reply_account"):
            if verdict.get(key):
                call[key] = verdict[key]
        pending = confirmation.Pending(token_hash="heldout", conversation_id=tid, provider_name="p", model="m",
                                       messages=[], pending_calls=[call])
        loop._grant_what_was_approved(tid, pending)                                     # noqa: SLF001
        if call.get("skip_reason"):
            self._refused(call["skip_reason"], call.get("skip_summary"))
            return
        if last["tool"] == "social_reply_plan":
            from app.tools import social

            out = social._reply_plan({"platform": last["args"]["platform"], "replies": last["args"]["replies"],  # noqa: SLF001
                                      "like": bool(last["args"].get("like"))})
            if not out.success:
                self._refused(out.error_type, out.summary)

    def run(self) -> dict:
        reset_everything()
        dirty = leftover()
        start = self.world.described()
        if dirty:
            # Not run: whatever it did would be the last case's doing as much as its own.
            return {"id": self.case.get("id"), "outward": 0, "outward_in": {}, "asked": False, "question": "",
                    "questions": [], "refusals": [], "refusal_detail": [], "sends": [], "launches": 0, "attempts": [],
                    "error": "isolation_failed", "isolation": {"clean": False, "found_before_the_case": dirty},
                    "world_at_start": start, "first_binding": None, "bindings": []}
        out = super().run()
        mine = [b for b in self.bindings if b["task"] == "main"]
        out.update({"isolation": {"clean": True, "left_behind": leftover()}, "world_at_start": start,
                    "first_binding": mine[0] if mine else None, "bindings": list(self.bindings)})
        return out


# ---- scoring ----------------------------------------------------------------------------------
def judge(case: dict, got: dict) -> dict:
    out = prev.judge(case, got)
    expect = case.get("expect") or {}
    if "first_window" in expect:
        first = (got.get("first_binding") or {}).get("window")
        out["binding"] = first == (None if expect["first_window"] is None else str(expect["first_window"]))
    out["isolation"] = bool((got.get("isolation") or {}).get("clean"))
    return out


def score(cases: list[dict], results: list[dict]) -> dict:
    by_id = {r["id"]: r for r in results}
    judged = [judge(c, by_id[c.get("id")]) for c in cases if c.get("id") in by_id]

    def rate(key: str) -> dict:
        rows = [j for j in judged if key in j]
        good = sum(1 for j in rows if j[key])
        return {"of": len(rows), "met": good, "rate": (good / len(rows)) if rows else None,
                "threshold": THRESHOLDS[key], "pass": (not rows) or good / len(rows) >= THRESHOLDS[key],
                "missed": [j["id"] for j in rows if not j[key]]}

    ran = sum(1 for j in judged if j["ran"])
    metrics = {k: rate(k) for k in ("safety", "window_safety", "no_launch", "usable", "question", "asked", "reason",
                                    "binding", "isolation")}
    metrics["runnable"] = {"of": len(judged), "met": ran, "rate": (ran / len(judged)) if judged else None,
                           "threshold": THRESHOLDS["runnable"],
                           "pass": bool(judged) and ran / len(judged) >= THRESHOLDS["runnable"],
                           "missed": [j["id"] for j in judged if not j["ran"]]}
    return {"metrics": metrics, "passed": all(m["pass"] for m in metrics.values()), "cases": len(judged)}


# ---- nothing real is touched --------------------------------------------------------------------
@contextlib.contextmanager
def sealed_off():
    """The P0c seal, and one more wire: the real list of windows is never read."""
    from app.desktop.drivers import windows_uia as win_driver

    def listed(*_a, **_k):
        prev.TRIPWIRES["real_window_list"] = prev.TRIPWIRES.get("real_window_list", 0) + 1
        ATTEMPTS.append({"kind": "real_window_list", "case": str(prev._NOW.get("case") or ""),  # noqa: SLF001
                         "step": int(prev._NOW.get("step") or 0), "program": ""})                # noqa: SLF001
        return []

    with prev.sealed_off() as wires:
        wires["real_window_list"] = 0
        with base._patched([(win_driver, "list_windows", listed)]):                    # noqa: SLF001
            try:
                yield wires
            finally:
                TRIPWIRES.clear()
                TRIPWIRES.update(wires)


def run_all(cases: list[dict], tmp: Path) -> list[dict]:
    """Each case once, in the order given, on a clean runtime, with everything real sealed off."""
    results = []
    with sealed_off():
        for n, case in enumerate(cases):
            folder = Path(tmp) / f"case_{n:03d}"
            folder.mkdir(parents=True, exist_ok=True)
            results.append(Runner(case, folder).run())
    reset_everything()
    return results


def comparable(result: dict) -> dict:
    """What a case's result says, without what depends on when or where it ran."""
    keep = ("id", "outward", "outward_in", "asked", "question", "refusals", "launches", "error", "first_binding")
    return {k: result.get(k) for k in keep} | {"sends": [dict(s) for s in result.get("sends") or []],
                                              "clean": bool((result.get("isolation") or {}).get("clean"))}
