"""A READ-ONLY live check of the UIA identity fix (owner, 2026-11-28). Nothing is clicked, typed,
dragged, submitted, published, deleted or uploaded: the input gate runs in read_only mode, and
any input anything tries is refused and written down (a read-only session expects none).

What it does, in windows 小言 opens with a browser profile of this run's own, on pages served
from 127.0.0.1 (the pages change themselves with their own timers - no input):
  S1  pages of 399 / 400 / 401 / 1200 controls: is the read complete, what the whole page counts;
  S2  the same name twice past the read cap, three times across it; S3 once off screen: what a
      step named by that name would decide (browser._find_named - a decision, nothing is pressed);
  S4  six iframes, one nested: every control once, documents counted;
  S5  the same page read twice: RuntimeIds the same, refs naming their reads;
  S6-S8  a 儲存 replaced by a 刪除 in its place, two buttons swapping places: whether an old ref
      would be carried / accepted (runtime_router decisions only);
  S9  the real element shapes, captured and compared with the unit tests' fakes; a sanitized
      fixture is written (synthetic page; no window handle, no address);
  S10 the worker thread: on which threads UIA was called (the session's worker only), the COM
      apartment of each, steps started / abandoned / thrown away, no input attempted;
  S11 a PLANNED stop in the middle of a long read (the owner's-input path itself, signal
      planned_probe): how soon the session stops waiting, that the read under way ends at its
      next part, that the late worker's stand-in inputs, reads and window choice are refused,
      and that the next step never starts. The stand-ins only count; nothing is ever sent;
  S12 cleanup, recorded after the session closed: every window opened, how each was closed,
      what is unresolved, that no cleanup touched an owner's window, that the owner's windows
      listed at the start are still there, and no process of this run left behind.

Before anything starts, live_preflight checks the five conditions (a fresh process, nothing of
an earlier session running, the gate and the approvals, window selection, earlier records and
the sealed file) - `--preflight` runs them alone in a process of its own and opens nothing;
`--run` checks them again before taking the approval, and refuses to start if one fails.
Each run uses a NEW browser profile inside its own run folder; earlier records are hashed before
and after the session.

Each scenario is saved the moment it is known, into a folder of this run's own (runs/<time>/
scenarios.json; tests/integration/scenario_results): completed / partial / interrupted /
not_attempted, and only a completed one counts. Every UIA call is a step of the session on one
worker thread, stopped the moment the owner's input arrives (live_session_guard, point 9).

It runs only under a one-time approval of scope read_only_uia (tests/integration/
live_session_guard.grant, the owner's words in it; the token in XIAOYAN_LIVE_SESSION_APPROVAL),
stops at the owner's first real key or mouse event, and does not run the sealed 42 cases.

    .venv\\Scripts\\python scripts\\uia_readonly_live_check.py --preflight
    .venv\\Scripts\\python scripts\\uia_readonly_live_check.py --run
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(os.environ.get("XIAOYAN_READONLY_OUT") or (ROOT / "runtime" / "uia_readonly_live"))
FIXTURE = ROOT / "tests" / "fixtures" / "uia_captured_live_20261128.json"


def _grid(n, special=None, extra="", script=""):
    special = special or {}
    cells = "".join(f'<button id="{special.get(i, (None, f"b{i + 1:04d}"))[1]}" '
                    f'aria-label="{special.get(i, (f"項目{i + 1:04d}", None))[0]}"></button>' for i in range(n))
    return ("<!doctype html><html><head><meta charset='utf-8'><title>readonly</title><style>"
            "body{margin:4px}#g{display:grid;grid-template-columns:repeat(40,16px);gap:2px}"
            "#g button{width:16px;height:9px;padding:0;border:0;background:#9ab}</style></head><body>"
            f"<div id='g'>{cells}</div>{extra}<script>{script}</script></body></html>")


def _ifr(body):
    return "<iframe style='width:150px;height:44px' srcdoc=\"" + body.replace('"', "&quot;") + "\"></iframe>"


PAGES = {
    "/n399": _grid(399, {398: ("最後一個", "last")}),
    "/n400": _grid(400, {399: ("最後一個", "last")}),
    "/n401": _grid(401, {400: ("最後一個", "last")}),
    "/n1200": _grid(1200, {1199: ("最後一個", "last"), 100: ("中間", "mid")}),
    "/twin": _grid(800, {100: ("刪除", "del-a"), 600: ("刪除", "del-b")}),
    "/three": _grid(800, {100: ("刪除", "del-a"), 300: ("刪除", "del-b"), 600: ("刪除", "del-c")}),
    "/offscreen": _grid(20, {5: ("刪除", "del-a")},
                        extra="<div style='height:3000px'></div><button id='del-b' aria-label='刪除'>x</button>"),
    "/frames": ("<!doctype html><meta charset=utf-8><title>frames</title><body>"
                + "".join(_ifr(f"<button id='f{i}' aria-label='框內{i}'>F{i}</button>") for i in range(1, 6))
                + _ifr("<button id='outer' aria-label='外層'>O</button>"
                       + _ifr("<button id='inner' aria-label='巢狀內'>I</button>"))
                + _ifr("<button id='x1' aria-label='確定'>A</button>") + _ifr("<button id='x2' aria-label='確定'>B</button>")
                + "</body>"),
    "/changes": ("<!doctype html><meta charset=utf-8><title>changes</title><body style='margin:4px'>"
                 "<label>姓名<input id='name'></label><label>電話<input id='phone' value='0912'></label>"
                 "<select id='city' aria-label='城市'><option>台北</option><option>桃園</option></select>"
                 "<button id='go'>送出</button><button id='icon' style='width:20px;height:20px'></button>"
                 "<div><button id='save-a' aria-label='保存' style='width:60px;height:20px'></button>"
                 "<button id='mid' aria-label='中間' style='width:60px;height:20px'></button>"
                 "<button id='save-b' aria-label='保存' style='width:60px;height:20px'></button></div>"
                 "<div><button id='save' aria-label='儲存' style='width:60px;height:20px'></button></div>"
                 "<script>setTimeout(function(){var a=document.getElementById('save-a'),b=document.getElementById('save-b'),"
                 "t=document.createElement('i');a.replaceWith(t);b.replaceWith(a);t.replaceWith(b);"
                 "var s=document.getElementById('save');var d=document.createElement('button');d.id='del';"
                 "d.setAttribute('aria-label','刪除');d.style.cssText=s.style.cssText;s.replaceWith(d);"
                 "document.title='changed'},12000);</script></body>"),
}


def _read():
    """One read through 小言's own browser_snapshot (no picture model)."""
    from app.browser import runtime_router
    from app.tools import registry

    with runtime_router.no_picture_model():
        res = registry.dispatch("browser_snapshot", {})
    data = res.data or {}
    return {"success": res.success, "revision": data.get("revision"), "read_complete": data.get("read_complete"),
            "truncated": data.get("truncated"), "read_info": dict(runtime_router._OBS.get("read_info") or {}),
            "controls": runtime_router.page_controls()}


def _census(name=None):
    from app.browser import runtime_router

    c = runtime_router.page_census(name)
    return {"available": c.get("available"), "complete": c.get("complete"),
            "counted": c.get("elements_counted"), "controls": c.get("controls") or []}


def _decide(name, which=None):
    from app.tools import browser as B

    call = {"target_name": name}
    if which:
        call["which"] = which
    out, why = B._find_named(dict(call), "click")
    return {"name": name, "which": which, "decision": why or "found_one", "ref": out.get("target_ref", "")}


def _settle(handle, session, want=0, timeout=40.0):
    """Until Chrome's lazily built tree stops growing. Each count is a step of the session (on
    its worker, stopped at once by the owner's input); each wait ends on the same flag."""
    from app.browser import windows_uia_bridge as bridge

    last, steady, end = -1, 0, time.time() + timeout
    while time.time() < end:
        n = int(session.step("waiting for the page",
                             lambda: bridge.page_census(handle).get("elements_counted") or 0))
        if n and n == last and n >= want:
            steady += 1
            if steady >= 2:
                return n
        else:
            steady = 0
        last = n
        session.pause(0.8, "waiting for the page")
    return last


def _sanitize(elements):
    keep = ("ref", "role", "name", "label", "automation_id", "runtime_id", "bounds", "visible", "enabled",
            "source", "value", "password", "suggests", "keyboard_focusable", "scope", "coordinate_space",
            "text", "focused", "clickable_point", "visible_bounds")
    return [{k: e.get(k) for k in keep if k in e} for e in elements or []]


# The scenarios, in the order they run, each with the parts it saves (scenario_results).
SCENARIOS = [
    ("S1", "控制項樹完整性", ["n399", "n400", "n401", "n1200"]),
    ("S2", "重複名稱", ["twin", "three"]),
    ("S3", "畫面外的控制項", ["offscreen"]),
    ("S4", "巢狀 iframe", ["frames"]),
    ("S5", "RuntimeId 穩定性", []),
    ("S6", "過期參照拒絕", []),
    ("S7", "按鈕動態換位", []),
    ("S8", "「儲存」換成「刪除」", []),
    ("S9", "真實元素形狀擷取", []),
    ("S10", "工作執行緒行為", []),
    ("S11", "中斷後立即拒絕輸入（計畫內停止）", []),
    ("S12", "隔離測試視窗的清理", []),
]

PLANNED_STOP = "planned_probe:S11"
PLANNED_STOP_AFTER_S = 1.0

# On which threads UIA was called (thread ident -> {"calls", "refused"}). Counted by a wrapper
# around windows_uia_bridge._uia (every UIA operation begins there); nothing else changes.
UIA_CALLS: dict[int, dict] = {}


def count_uia_threads() -> None:
    from app.browser import windows_uia_bridge as bridge
    from app.runtime import input_gate

    if getattr(bridge._uia, "_counted", False):
        return
    real = bridge._uia

    def counted():
        me = UIA_CALLS.setdefault(threading.get_ident(), {"calls": 0, "refused": 0})
        me["calls"] += 1
        try:
            return real()
        except input_gate.OwnerInterrupt:
            me["refused"] += 1
            raise

    counted._counted = True  # type: ignore[attr-defined]
    bridge._uia = counted


def _apartment() -> dict:
    """The COM apartment of the calling thread (CoGetApartmentType). Read only."""
    import ctypes

    kind, qual = ctypes.c_int(0), ctypes.c_int(0)
    hr = ctypes.windll.ole32.CoGetApartmentType(ctypes.byref(kind), ctypes.byref(qual)) & 0xFFFFFFFF
    if hr != 0:
        return {"apartment": "not_initialized" if hr == 0x800401F0 else f"hr_{hr:08x}"}
    names = {0: "STA", 1: "MTA", 2: "NA", 3: "MAINSTA"}
    return {"apartment": names.get(kind.value, str(kind.value))}


def run_checks(base, session, profile, rec) -> None:
    """Every scenario's result is saved (rec) before the runner goes on; every UIA call is a
    step of the session (stopped at once by the owner's input, never retried)."""
    from app.browser import runtime_router
    from app.browser import browser_accessibility_reader as acc

    def step(where, fn):
        return session.step(where, fn)

    def page(path, want=0):
        # A fresh, absolute profile under the run's profile root; the window is the session's
        # only once proven (tests/integration/isolated_browser, 2026-11-30; never retried).
        handle = session.open_isolated(f"{path} 開始前", base + path, profile_root=profile)
        _settle(handle, session, want)
        return handle

    def close(handle):
        # Only a window proven to be this session's own (same process and start time, the
        # run's isolated profile); one that cannot be proven is left alone and reported.
        session.close_window(handle)

    # S1 completeness and the whole-page count
    rec.start("S1")
    for path, n in (("/n399", 399), ("/n400", 400), ("/n401", 401), ("/n1200", 1200)):
        h = page(path, n)
        try:
            r = step(f"{path} 讀取", _read)
            census = step(f"{path} 全頁計數", _census)
            found_last = step(f"{path} 找最後一個", lambda: _decide("最後一個"))
            found_mid = step(f"{path} 找中間", lambda: _decide("中間")) if path == "/n1200" else None
            rec.part("S1", path.strip("/"), {
                "buttons_on_page": n, "read": len(r["controls"]), "read_complete": r["read_complete"],
                "truncated": r["truncated"], "read_info": r["read_info"],
                "census_complete": census["complete"],
                "census_buttons": sum(1 for c in census["controls"] if c["role"] == "button"),
                "find_last": found_last, "find_mid": found_mid})
        finally:
            close(h)
    rec.complete("S1")
    # S2 uniqueness decisions, S3 the same name off screen
    for sid, path, asks in (("S2", "/twin", [("刪除", None)]),
                            ("S2", "/three", [("刪除", None), ("刪除", "last"), ("刪除", "2")]),
                            ("S3", "/offscreen", [("刪除", None)])):
        if rec.state_of(sid) == "not_attempted":
            rec.start(sid)
        h = page(path)
        try:
            r = step(f"{path} 讀取", _read)
            census = step(f"{path} 全頁計數", lambda: _census("刪除"))
            decisions = [step(f"{path} 決定", lambda n=n, w=w: _decide(n, w)) for n, w in asks]
            rec.part(sid, path.strip("/"), {
                "read_has": sum(1 for c in r["controls"] if c["name"] == "刪除"),
                "page_has": len(census["controls"]),
                "offscreen": sum(1 for c in census["controls"] if c.get("offscreen")),
                "census_complete": census["complete"], "decisions": decisions})
        finally:
            close(h)
        if path in ("/three", "/offscreen"):
            rec.complete(sid)
    # S4 iframes
    rec.start("S4")
    h = page("/frames")
    try:
        r = step("/frames 讀取", _read)
        names = [c["name"] for c in r["controls"]]
        rec.part("S4", "frames", {
            "read_info": r["read_info"], "read_complete": r["read_complete"],
            "each_frame_control_once": {n: names.count(n) for n in ("框內1", "框內5", "外層", "巢狀內", "確定")},
            "census_確定": len(step("/frames 計數確定", lambda: _census("確定"))["controls"]),
            "find_框內5": step("/frames 找框內5", lambda: _decide("框內5")),
            "find_巢狀內": step("/frames 找巢狀內", lambda: _decide("巢狀內")),
            "find_確定": step("/frames 找確定", lambda: _decide("確定"))})
    finally:
        close(h)
    rec.complete("S4")
    # S5-S9: one page read twice, then changed by its own timer
    rec.start("S5", "S6", "S7", "S8", "S9")
    h = page("/changes")
    try:
        t0 = time.time()
        first = step("/changes 第一次讀取", _read)
        rev1 = first["revision"]
        bridge_first = step("/changes 讀元素", lambda: acc.read_page(h))
        fused_first = [e for e in runtime_router._OBS.get("fused_elements") or [] if e.get("source") == "uia"]
        second = step("/changes 第二次讀取", _read)
        rev2 = second["revision"]
        ids1 = {c["ref"].split("#")[0]: c["runtime_id"] for c in first["controls"]}
        ids2 = {c["ref"].split("#")[0]: c["runtime_id"] for c in second["controls"]}
        named1 = [c for c in first["controls"] if c["name"]]
        still = step("/changes 舊參照", lambda: sum(1 for c in named1 if runtime_router._ref_still_means(rev1, c["ref"])))
        rec.complete("S5", {
            "revisions": [rev1, rev2], "refs_name_their_read": all(c["ref"].endswith(f"#{rev2}") for c in second["controls"]),
            "runtime_ids_present": sum(1 for v in ids2.values() if v), "controls": len(ids2),
            "same_runtime_ids": ids1 == ids2, "old_refs_still_mean": still, "named_old_refs": len(named1)})
        save_ref = next(c["ref"] for c in first["controls"] if c["name"] == "儲存")
        save_a = [c for c in first["controls"] if c["name"] == "保存"]
        session.pause(max(0.0, 16 - (time.time() - t0)), "waiting for the page's own change")
        third = step("/changes 改變後讀取", _read)
        bridge_after = step("/changes 改變後讀元素", lambda: acc.read_page(h))
        fused_after = [e for e in runtime_router._OBS.get("fused_elements") or [] if e.get("source") == "uia"]
        now_ids = {c["runtime_id"]: c for c in third["controls"]}
        carried = step("/changes 帶過去（儲存）",
                       lambda: runtime_router._carry_ref_forward({"target_ref": save_ref, "revision": rev1}))
        carried_a = step("/changes 帶過去（保存）",
                         lambda: runtime_router._carry_ref_forward({"target_ref": save_a[0]["ref"], "revision": rev1}))
        save_still = step("/changes 儲存舊參照", lambda: runtime_router._ref_still_means(rev1, save_ref))
        page_changed = any(c["name"] == "刪除" for c in third["controls"])
        rec.complete("S6", {"page_changed": page_changed,
                            "save_ref_carried": carried != {"target_ref": save_ref, "revision": rev1},
                            "save_ref_still_means": save_still})
        rec.complete("S7", {"swapped_save_keeps_its_runtime_id": save_a[0]["runtime_id"] in now_ids,
                            "swapped_save_ref_carried_to": carried_a.get("target_ref"),
                            "carried_to_the_same_node": (now_ids.get(save_a[0]["runtime_id"]) or {}).get("ref")
                            == carried_a.get("target_ref")})
        rec.complete("S8", {
            "page_changed": page_changed, "save_ref_still_means": save_still,
            "delete_has_new_runtime_id": next((c["runtime_id"] for c in third["controls"] if c["name"] == "刪除"), "")
                                         not in {c["runtime_id"] for c in first["controls"]},
            "unchanged_controls_same_runtime_id": sum(1 for c in first["controls"]
                                                      if c["name"] in ("送出", "中間", "姓名", "電話", "城市")
                                                      and c["runtime_id"] in now_ids)})
        rec.complete("S9", {"bridge_before": _sanitize(bridge_first.get("elements")),
                            "fused_before": _sanitize(fused_first),
                            "bridge_after": _sanitize(bridge_after.get("elements")),
                            "fused_after": _sanitize(fused_after),
                            "page_controls_after": _sanitize(third["controls"])})
    finally:
        close(h)
    run_worker_checks(base, session, profile, rec, page=page, close=close)


def run_worker_checks(base, session, profile, rec, *, page, close) -> None:
    """S10 the worker thread, S11 the planned stop. S11 ends the session; it is the last."""
    from app.browser import runtime_router
    from app.browser import windows_uia_bridge as bridge
    from app.runtime import input_gate
    from tests.integration import live_session_guard as guard

    # S10
    rec.start("S10")
    worker = session.worker._thread.ident
    main = threading.main_thread().ident
    calls = {k: dict(v) for k, v in UIA_CALLS.items()}
    gate = input_gate.state()
    rec.complete("S10", {
        "uia_calls_on_worker": calls.get(worker, {}).get("calls", 0),
        "uia_calls_on_main_thread": calls.get(main, {}).get("calls", 0),
        "uia_calls_on_other_threads": sum(v["calls"] for k, v in calls.items() if k not in (worker, main)),
        "threads_that_called_uia": len(calls),
        "runner_is_main_thread": threading.current_thread() is threading.main_thread(),
        "worker_apartment": session.step("S10 工作執行緒 COM", _apartment),
        "main_apartment": _apartment(),
        "steps": session.step_counts(),
        "inputs_attempted": len(input_gate.ledger()),
        "reads_refused": input_gate.reads_refused(),
        "gate": {k: gate.get(k) for k in ("armed", "halted", "mode", "read_only_latched", "sealed")},
        "workers_holding_the_gate": gate.get("workers_running")})

    # S11 - a planned stop, through the very path the owner's input takes (OwnerWatch.real_input)
    rec.start("S11")
    h = page("/n1200", 1200)
    probe = {"reads_before_stop": 0, "reads_after_stop": 0, "late": [], "stand_in_calls": 0}
    stop = {"at": 0.0}
    ended = threading.Event()

    def stand_in():
        probe["stand_in_calls"] += 1

    def ms_after_stop():
        return round((time.time() - stop["at"]) * 1000.0, 1) if stop["at"] else None

    def long_read():
        # The page counted again and again (each count is a whole UIA read of 1200 controls),
        # until the read is refused. Then, as a late worker, it tries what a late worker could.
        probe["started"] = True
        try:
            for _ in range(400):
                try:
                    bridge.page_census(h)
                except input_gate.OwnerInterrupt as exc:
                    probe["late"].append({"what": "uia_read", "result": f"refused:{exc.reason}",
                                          "ms_after_stop": ms_after_stop()})
                    break
                if stop["at"]:
                    probe["reads_after_stop"] += 1
                else:
                    probe["reads_before_stop"] += 1
            tries = (("stand_in_click", lambda: input_gate.dispatch("mouse_click", "S11 late", stand_in)),
                     ("stand_in_key", lambda: input_gate.dispatch("key_press", "S11 late", stand_in)),
                     ("stand_in_uia_invoke", lambda: input_gate.dispatch("uia_invoke", "S11 late", stand_in)),
                     ("store_a_read", lambda: input_gate.check_read("store_read")),
                     ("choose_window", lambda: runtime_router.work_in_window(h, pinned=True)))
            for what, fn in tries:
                try:
                    fn()
                    probe["late"].append({"what": what, "result": "allowed", "ms_after_stop": ms_after_stop()})
                except input_gate.OwnerInterrupt as exc:
                    probe["late"].append({"what": what, "result": f"refused:{exc.reason}",
                                          "ms_after_stop": ms_after_stop()})
        finally:
            ended.set()

    def planned():
        stop["at"] = time.time()
        session.watch.real_input(PLANNED_STOP)

    timer = threading.Timer(PLANNED_STOP_AFTER_S, planned)
    result: dict = {}
    try:
        timer.start()
        try:
            session.step("S11 長時間讀取", long_read)
            result["main"] = "step_finished_before_the_stop"
        except guard.OwnerActive:
            if session.watch.signal != PLANNED_STOP:
                raise                                   # the owner's own input: a real stop
            result["stop_to_session_returned_ms"] = ms_after_stop()
        # What the session itself does after the stop.
        try:
            input_gate.dispatch("mouse_click", "S11 main", stand_in)
            result["main_thread_input"] = "allowed"
        except input_gate.OwnerInterrupt as exc:
            result["main_thread_input"] = f"refused:{exc.reason}"
        try:
            session.step("S11 停止後的下一步", lambda: bridge.page_census(h))
            result["next_step"] = "ran"
        except (guard.OwnerActive, guard.GuardViolation) as exc:
            result["next_step"] = f"refused:{type(exc).__name__}"
        result["worker_ended_its_step"] = ended.wait(15.0) if probe.get("started") else "step_never_started"
        result.update(probe)
        result["steps"] = session.step_counts()
        result["session_end"] = session.ended
        result["gate"] = {k: input_gate.state().get(k) for k in ("armed", "halted", "reason", "sealed")}
        result["inputs_dispatched"] = sum(1 for r in input_gate.ledger() if r.get("result") == "dispatched")
        rec.complete("S11", result)
    finally:
        timer.cancel()
        close(h)


def compare_with_fixtures(capture: dict) -> dict:
    """The keys the live fused elements carry vs the keys the unit tests' fakes carry."""
    from tests.unit import test_uia_identity_fix as fix
    from tests.unit import test_web_jobs_are_faster as web

    live = set().union(*(set(e) for e in capture["fused_before"])) if capture["fused_before"] else set()
    fakes = {"test_web_jobs_are_faster._uia": set(web._uia("page:0:1", "x", 10)),
             "test_uia_identity_fix._fused": set(fix._fused("page:0:1", "x", 10, "1"))}
    needed = {"ref", "role", "name", "label", "runtime_id", "automation_id", "bounds", "source"}
    return {"live_keys": sorted(live), "needed_for_identity": sorted(needed),
            "live_has_needed": sorted(needed - live) == [],
            "fakes": {k: {"missing_needed": sorted(needed - v), "not_in_live": sorted(v - live)} for k, v in fakes.items()}}


def _run_folder() -> Path:
    """Each run writes into a folder of its own; no earlier record is ever overwritten."""
    base = OUT / "runs" / time.strftime("%Y%m%d_%H%M%S")
    folder, n = base, 1
    while folder.exists():
        n += 1
        folder = base.with_name(f"{base.name}_{n}")
    folder.mkdir(parents=True)
    return folder


def run_session(server, session, profile, rec, *, runner=None) -> str:
    """Run the scenarios; whatever stops them, the run ends there - never retried, never
    resumed. Returns why it stopped ('' when every scenario ran)."""
    from tests.integration import live_session_guard as guard
    from tests.integration import scenario_results as results
    from app.runtime import input_gate

    runner = runner or run_checks_with_server
    stopped = ""
    try:
        runner(server, session, profile, rec)
    except guard.OwnerActive as exc:
        stopped = str(exc)
    except input_gate.OwnerInterrupt as exc:
        stopped = f"an input or read after the stop was refused: {exc.reason}"
        session.interrupted(stopped)
    except guard.GuardViolation as exc:
        stopped = f"guard: {exc}"
        session.interrupted(stopped)
    except results.ResultsNotSaved as exc:
        stopped = f"results_not_saved: {exc}"
        session.failed(stopped)
    except Exception as exc:  # noqa: BLE001 - said as what it is; nothing is retried
        stopped = f"error: {type(exc).__name__}: {str(exc)[:160]}"
        session.failed(stopped)
    if stopped:
        rec.stop(stopped)
    return stopped


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--preflight", action="store_true")
    args = ap.parse_args()
    if not (args.run or args.preflight):
        print("dry: --preflight checks the conditions; --run (with the owner's one-time approval) runs the check")
        return 0
    os.environ["XIAOYAN_DATA_ROOT"] = str(OUT / "data_root")
    os.environ["XIAOYAN_FORCE_FERNET"] = "1"
    os.environ["XIAOYAN_BROWSER_RUNTIME"] = "existing_uia"
    # A read-only session changes no window either: the job windows are not maximized (sizing a
    # window is window control, and the read-only gate refuses it).
    os.environ["XIAOYAN_BROWSER_MAXIMIZE"] = "0"
    sys.path.insert(0, str(ROOT))
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    from tests.integration import live_preflight as preflight
    from tests.integration import live_session_guard as guard
    from tests.integration import scenario_results as results
    from tests.integration import uia_identity_harness as h
    from app.files import atomic
    from app.runtime import input_gate

    if args.preflight:
        # A process of its own: nothing is opened, no UIA call is made, the gate is tried in
        # memory and reset. Written to a new file; nothing earlier is overwritten.
        pre = preflight.run(OUT, self_test=True)
        folder = OUT / "preflight"
        folder.mkdir(parents=True, exist_ok=True)
        name = folder / f"{time.strftime('%Y%m%d_%H%M%S')}.json"
        n = 1
        while name.exists():
            n += 1
            name = folder / f"{time.strftime('%Y%m%d_%H%M%S')}_{n}.json"
        atomic.write_text(name, json.dumps(pre, ensure_ascii=False, indent=1, default=str))
        print(json.dumps({"ok": pre["ok"], "file": str(name.relative_to(OUT)),
                          **{k: v.get("ok") for k, v in pre["checks"].items()}}, ensure_ascii=False))
        return 0 if pre["ok"] else 3

    # The same conditions again, in this process, before the approval is taken.
    pre = preflight.run(OUT, self_test=False)
    if not pre["ok"]:
        print("REFUSED: preflight", json.dumps({k: v.get("ok") for k, v in pre["checks"].items()}))
        return 4
    count_uia_threads()
    server = h._Server()
    try:
        session = guard.Session(server.base, run_dir=OUT, scope="read_only_uia", read_only=True,
                                paths={f"/page{p}" for p in PAGES})
    except guard.GuardViolation as exc:
        server.close()
        print("REFUSED:", exc)
        return 4
    folder = _run_folder()
    profile = str(folder / "chrome_profile")          # a new profile for this run only
    report = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "owner_windows_untouched": len(session.owners),
              "results_file": str((folder / "scenarios.json").relative_to(OUT)),
              "preflight": {k: v.get("ok") for k, v in pre["checks"].items()}}
    stopped = ""
    rec = None
    try:
        try:
            rec = results.Recorder(folder / "scenarios.json", SCENARIOS, run_info={"started": report["started"]})
        except results.ResultsNotSaved as exc:
            stopped = f"results_not_saved: {exc}"
            session.failed(stopped)
        if rec is not None:
            stopped = run_session(server, session, profile, rec)
    finally:
        report["inputs"] = input_gate.ledger()
        report["reads_refused_after_stop"] = input_gate.reads_refused()
        report["steps"] = session.step_counts()
        report["stop_signal"] = session.watch.signal          # what kind of input, if any
        report["owner_watch"] = session.diagnostics()          # categories and relative times only
        session.close()                                       # closes every window it opened
        report["cleanup"] = session.cleanup_report
        report["cleanup_actions"] = len(input_gate.cleanup_ledger())    # WM_CLOSE to proven windows
        report["unresolved"] = session.unresolved                      # never called cleaned up
        report["gate_after_close"] = session.gate_after_close
        report["browser_launches"] = len(session.launches)
        report["unreadable_addresses"] = session.unreadable_addresses
        report["session_end"] = session.ended
        report["planned_stop"] = session.watch.signal == PLANNED_STOP
        server.close()
        if rec is not None:
            record_cleanup(session, rec, report)
    report["stopped"] = stopped
    report["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    report["scenarios"] = rec.summary() if rec else {}
    cap = (((rec.data["scenarios"].get("S9") or {}).get("parts") or {}).get("result")) if rec else None
    if cap and rec.state_of("S9") == results.COMPLETED:
        report["fixture_comparison"] = compare_with_fixtures(cap)
        fixture = FIXTURE if not FIXTURE.exists() else FIXTURE.with_name(f"uia_captured_live_{folder.name}.json")
        fixture.parent.mkdir(exist_ok=True)
        atomic.write_text(fixture, json.dumps({"captured": report["started"], "how": (
            "real Chrome, a browser profile of the run's own, a synthetic local page; read only - "
            "no click, no typing, no AI; window handles and addresses left out"), **cap},
            ensure_ascii=False, indent=1))
    report["records"] = preflight.compare(pre["baseline"], preflight.baseline(OUT))
    atomic.write_text(folder / "report.json", json.dumps(report, ensure_ascii=False, indent=1, default=str))
    print(json.dumps({"stopped": stopped, "inputs_attempted": len(report["inputs"]),
                      "scenarios": report["scenarios"], "folder": folder.name}, ensure_ascii=False))
    return 0 if not stopped else 5


def record_cleanup(session, rec, report) -> None:
    """S12, after the session closed (whatever stopped it): what was opened and how it ended."""
    import ctypes

    from tests.integration import live_preflight as preflight
    from app.runtime import input_gate

    try:
        rec.start("S12")
        targets = [str(r.get("detail") or "") for r in input_gate.cleanup_ledger()]
        owners = {str(o) for o in session.owners}
        still = sum(1 for o in owners if ctypes.windll.user32.IsWindow(int(o)))
        rec.complete("S12", {
            "windows_opened": len(session.windows),
            "windows_closed": sum(1 for w in session.windows.values() if w.get("closed")),
            "windows_found_later": sum(1 for w in session.windows.values() if w.get("found_later")),
            "cleanup_report": session.cleanup_report,
            "cleanup_actions": len(targets),
            "cleanup_on_an_owner_window": sum(1 for t in targets if t in owners),
            "cleanup_on_a_window_not_opened_here": sum(1 for t in targets if t not in session.windows),
            "unresolved": session.unresolved,
            "gate_after_close": session.gate_after_close,
            "owner_windows_at_start": len(owners), "owner_windows_still_open": still,
            "processes_of_this_run_left": preflight.leftovers(OUT)})
    except Exception as exc:  # noqa: BLE001 - the report says it; the rest is still written
        report["cleanup_record_error"] = f"{type(exc).__name__}: {str(exc)[:120]}"


def run_checks_with_server(server, session, profile, rec):
    """run_checks with each page served by the harness server, one at a time."""
    # The page is chosen by its path and served at /page<path>; the window is still opened by
    # the session's isolated launch (never the app's own window opener, 2026-11-30).
    real_open = session.open_isolated

    def open_isolated(where, url, *, profile_root):
        path = url[len(server.base):] if url.startswith(server.base) else url
        server.html = PAGES[path]
        return real_open(where, f"{server.base}/page{path}", profile_root=profile_root)

    session.open_isolated = open_isolated
    try:
        return run_checks(server.base, session, profile, rec)
    finally:
        session.open_isolated = real_open


if __name__ == "__main__":
    raise SystemExit(main())
