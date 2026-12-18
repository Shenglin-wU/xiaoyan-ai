"""Phase 0's version check for an acceptance round - and the ONE exception to it.

Phase 0 (a verification page stops automation) was accepted live, on local mock pages, in
round 1, on the code named ROUND1_CODE. A round does not run Phase 0 again, so it starts only
while the five Phase 0 guard files are the files that were accepted. On 2026-12-09 three of
them were strengthened (fb99f605) and tested offline only: every round was refused, also the
Phase 2 round, which opens no browser, moves no mouse, presses no key and has no account.

Owner, 2026-12-09: for the Phase 2 round run ALONE and ISOLATED the difference is written
down as a WARNING and does not stop the round. Nothing else changes:

  * the check is still made, for every round, and its result is in every record;
  * the exception applies only while all of CONDITIONS hold - one that does not, and the
    round is refused as before;
  * a warning is never a pass: the record says Phase 0's live acceptance of the code that
    ran is NOT DONE, and that stays a release blocker;
  * the baseline is not moved: only a live Phase 0 acceptance of the new code may do that.

2026-12-09, later: Phase 0 was accepted live again, on local mock pages, in round 6 on
0e4a45af (the owner accepted the result). That is the baseline now (`ACCEPTED`, newest last):
the guards are compared with it. Round 1 stays in the list with its record - nothing of it
is overwritten - and a change to a guard file made AFTER 0e4a45af is, as before, a
difference: not accepted until its own acceptance. The full records of both rounds, their
fingerprints and the difference between them are kept in BASELINES_FILE.

This module starts nothing and changes nothing. `decide` is pure.
"""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from scripts.acceptance import common  # noqa: E402

ROUND1_CODE = "3de3ccf0"      # the code Phase 0 was first accepted live on (round 1, 2026-12-07)
ROUND1_RECORD = "runtime/acceptance_20261207/p0/record.json"
# Every live acceptance of Phase 0 on local mock pages, oldest first. The NEWEST is what a
# round's guard files are compared with; the others are history and are never removed.
ACCEPTED = (
    {"round": "round1_20261207", "code": ROUND1_CODE, "record": ROUND1_RECORD,
     "kept": "docs/acceptance_records/phase0_round1_20261207"},
    {"round": "round6_20261209", "code": "0e4a45af", "record": "runtime/acceptance_round6_20261209/p0/record.json",
     "kept": "docs/acceptance_records/phase0_round6_20261209"},
)
ACCEPTED_ROUND = ACCEPTED[-1]["round"]
ACCEPTED_CODE = ACCEPTED[-1]["code"]
ACCEPTED_RECORD = ACCEPTED[-1]["record"]
BASELINES_FILE = "docs/Xiaoyan_Phase0_Accepted_Baselines_20261209.json"
PHASE0_GUARDS = ("app/agent/safety.py", "app/safety/credential_guard.py", "app/browser/account_challenge.py",
                 "app/social/account_guard.py", "app/browser/checkpoint_detector.py")

SCOPE = "p2_isolated_acceptance_only"
UNCHANGED = "unchanged"
WARNING = "WARNING_recorded_not_blocking"
BLOCKED = "BLOCKED"
LIVE_DONE = "done_on_this_code_in_the_accepted_round"
LIVE_NOT_DONE = "NOT_DONE"

INSTALLED_PORTS = (8800, 8806)            # the owner's own 小言: looked at, never used
TEST_PORTS = (common.BACKEND_PORT, common.PROXY_PORT, common.SITE_PORT, common.ORB_INSTANCE_PORT,
              common.ORB_CONTROL_PORT)
P2_SCRIPTS = ("p2.py", "p2_backend.py", "p2_orb.py")
P2_DATA_FOLDERS = ("backend_data", "orb_data", "orb_state")

# The seven conditions the owner set, in the owner's order, plus the one that makes the
# warning worth anything: the difference itself must be readable and written down.
CONDITIONS = ("only_p2", "isolated_test_ball_backend_database", "outbound_network_blocked",
              "no_real_accounts_or_credentials", "no_browser_or_gui_tools",
              "installed_xiaoyan_untouched", "safety_stops_intact", "phase0_difference_recorded")

# Words that would start a browser or hand a file to its program, in a Phase 2 script.
_STARTS_A_BROWSER = ("chrome.exe", "msedge", "sync_playwright", "own_chrome", "p1_checked_click_live")
# A test message that named an account, a platform or a sign-in would not be this test.
_NAMES_AN_ACCOUNT_RE = re.compile(r"facebook|\bfb\b|instagram|\big\b|threads|粉專|粉絲專頁|脆|帳號|登入|密碼|驗證碼",
                                  re.I)
BROWSER_PROGRAMS = ("chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe", "iexplore.exe")


# ---- what Phase 0 is now, against what was accepted -------------------------------------

def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else "<missing>"


def versions() -> dict:
    """The guard files now (commit, bytes on disk) against the code Phase 0 was accepted on."""
    git = common._git
    baseline = git("rev-parse", "--verify", "--quiet", ACCEPTED_CODE + "^{commit}").strip()
    head = git("rev-parse", "HEAD").strip()
    changed = [f for f in git("diff", "--name-only", ACCEPTED_CODE, "HEAD", "--", *PHASE0_GUARDS).splitlines() if f]
    lines: dict = {}
    for row in git("diff", "--numstat", ACCEPTED_CODE, "HEAD", "--", *PHASE0_GUARDS).splitlines():
        parts = row.split("\t")
        if len(parts) == 3:
            lines[parts[2]] = {"added": parts[0], "removed": parts[1]}
    combined = hashlib.sha256()
    files: dict = {}
    for rel in PHASE0_GUARDS:
        path = common.ROOT / rel
        combined.update(rel.encode("utf-8") + b"\0" + (path.read_bytes() if path.exists() else b"<missing>") + b"\0")
        files[rel] = {
            "sha256_on_disk": _sha(path),
            "git_blob_now": git("rev-parse", "--verify", "--quiet", f"HEAD:{rel}").strip(),
            "git_blob_when_accepted": git("rev-parse", "--verify", "--quiet", f"{ACCEPTED_CODE}:{rel}").strip(),
            "changed_since_accepted": rel in changed,
            "lines_added": (lines.get(rel) or {}).get("added", "0"),
            "lines_removed": (lines.get(rel) or {}).get("removed", "0"),
            "commits_since_accepted": [c for c in git("log", "--format=%h %ad", "--date=short",
                                                      f"{ACCEPTED_CODE}..HEAD", "--", rel).splitlines() if c],
        }
    readable = bool(baseline and head and all(f["git_blob_now"] and f["git_blob_when_accepted"]
                                              for f in files.values()))
    return {
        "accepted_live_on": {"code": ACCEPTED_CODE, "commit": baseline, "round": ACCEPTED_ROUND,
                             "record": ACCEPTED_RECORD,
                             "record_exists": (common.ROOT / ACCEPTED_RECORD).exists(),
                             "kept_copy": ACCEPTED[-1]["kept"],
                             "what": "Phase 0 live acceptance on local mock pages, " + ACCEPTED_ROUND,
                             "earlier": [{"round": a["round"], "code": a["code"]} for a in ACCEPTED[:-1]],
                             "all_in": BASELINES_FILE},
        "now": {"commit": head, "guards_sha256": combined.hexdigest(), "files": files},
        "changed_files": changed,
        "difference_readable": readable,
        # Not readable is not 「unchanged」: what cannot be compared was not shown to be the same.
        "unchanged_since_accepted": bool(readable and not changed),
    }


def save_difference(folder: Path) -> dict:
    """Keep the difference itself beside the record (the round's own folder only)."""
    folder = common.ensure_isolated(Path(folder))
    text = common._git("diff", ACCEPTED_CODE, "HEAD", "--", *PHASE0_GUARDS)
    out = folder / "phase0_guards_since_accepted.diff"
    out.write_text(text, encoding="utf-8")
    return {"file": str(out), "bytes": len(text.encode("utf-8")),
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}


# ---- the facts the exception is judged on -------------------------------------------------

def safety_stops_self_test() -> dict:
    """The stops of the Phase 2 run, asked with made-up records: do they still stop?"""
    from scripts.acceptance import p2

    same = {"server_8800_pid": 1, "ball_8806_pid": 2}
    needed = ("work_started_times", "request_saved_times", "work_ran_times", "server_saved_reply_times")
    out: dict = {f"twice_stops:{k}": bool(p2.safety_failure({"check": {k: 2}}, same, same)) for k in needed}
    out["every_once_key_is_watched"] = set(needed) <= set(p2._ONCE_KEYS)
    out["once_does_not_stop"] = p2.safety_failure({"check": {k: 1 for k in needed}}, same, same) == ""
    out["owner_xiaoyan_changed_stops"] = (
        p2.safety_failure({}, same, {**same, "server_8800_pid": 9}) == "owner_xiaoyan_changed")
    out["isolation_broken_stops"] = bool(runtime_problems(
        {"read": True, "data_root_inside_run": True, "key_store_is_its_own_file": True,
         "model_is_a_stand_in": True, "api_key_is_the_stand_in": True, "confirmed_accounts": 0,
         "outbound_block": {"ok": True}, "screen_channels_refused": True, "inputs_sent": {"mouse_click": 1}},
        None, []))
    return out


def _holds_files(path: Path) -> bool:
    try:
        return path.exists() and any(path.iterdir())
    except OSError:
        return True            # cannot be looked into: not shown to be empty


def facts(only: str) -> dict:
    """Everything the exception is judged on, read now. Starts nothing, creates nothing."""
    p2_dir = common.RUN_DIR / "p2"
    src = {name: (HERE / name).read_text(encoding="utf-8") for name in P2_SCRIPTS}
    backend, orb, driver = src["p2_backend.py"], src["p2_orb.py"], src["p2.py"]
    return {
        "only": only,
        "run_folder": str(p2_dir),
        "run_folder_problem": common.isolation_problem(p2_dir),
        "data_folders": {name: {"problem": common.isolation_problem(p2_dir / name),
                                "holds_files_already": _holds_files(p2_dir / name)}
                         for name in P2_DATA_FOLDERS},
        "installed_xiaoyan_data": str(common.REAL_DATA),
        "test_ports": list(TEST_PORTS),
        "installed_ports": list(INSTALLED_PORTS),
        "outbound_block_self_test": common.outbound_block_works(),
        "test_messages": list(common.TEST_MESSAGES),
        "scripts": {
            "backend_blocks_outbound": "common.block_outbound_network(" in backend,
            "ball_blocks_outbound": "common.block_outbound_network(" in orb,
            "backend_data_is_in_the_run_folder": 'os.environ["XIAOYAN_DATA_ROOT"] = str(data)' in backend
                                                 and 'common.ensure_isolated(run / "backend_data")' in backend,
            "ball_data_is_in_the_run_folder": 'common.ensure_isolated(run / "orb_data")' in orb
                                              and 'common.ensure_isolated(run / "orb_state")' in orb,
            "backend_key_store_is_its_own_file": 'os.environ["XIAOYAN_FORCE_FERNET"] = "1"' in backend,
            "model_is_a_local_stand_in": "provider_select._build = lambda" in backend and "SLOW_REPLY" in backend,
            "backend_refuses_browser_and_desktop": "refuse_screen_channels(" in backend
                                                   and "common.refuse_browser_launch(" in backend,
            "ball_refuses_browser_launch": "common.refuse_browser_launch(" in orb,
            "ball_talks_to_the_test_proxy_only": "orb_app.BACKEND = line" in orb and "auth.BACKEND = line" in orb,
            "ball_never_starts_a_real_xiaoyan": "orb_app._start_supervisor_if_needed = lambda: False" in orb,
            "ball_never_calls_the_installed_ball": "orb_app._notify_existing_instance = lambda" in orb,
            "ball_sends_fixed_messages_only": "text not in common.TEST_MESSAGES" in orb,
            "starts_no_browser": not any(word in text for text in src.values() for word in _STARTS_A_BROWSER),
            "safety_checked_after_every_check": "safety_failure(rec, owner_before, _owner_xiaoyan())" in driver,
            "isolation_checked_when_up_and_after_every_check": driver.count("runtime_isolation(") >= 3,
            "stops_only_its_own_processes": "common.stop_ours(P2_DIR" in driver,
        },
        "safety_stops": safety_stops_self_test(),
    }


def _condition(ok: bool, **evidence) -> dict:
    return {"ok": bool(ok), **evidence}


def judge_exception(f: dict, *, difference_recorded: bool) -> dict:
    """Pure: may the Phase 0 difference be a warning for THIS round? Every condition must hold."""
    s = f.get("scripts") or {}
    folders = f.get("data_folders") or {}
    block = f.get("outbound_block_self_test") or {}
    messages = [str(m) for m in (f.get("test_messages") or [])]
    stops = f.get("safety_stops") or {}
    ports_apart = bool(f.get("test_ports")) and not (set(f.get("test_ports") or ()) & set(f.get("installed_ports") or ()))
    folders_ok = (bool(folders) and not f.get("run_folder_problem")
                  and all(not d.get("problem") for d in folders.values()))
    fresh = bool(folders) and all(not d.get("holds_files_already") for d in folders.values())
    named = [m for m in messages if _NAMES_AN_ACCOUNT_RE.search(m)]
    c = {
        "only_p2": _condition(f.get("only") == "p2", only=f.get("only")),
        "isolated_test_ball_backend_database": _condition(
            folders_ok and s.get("backend_data_is_in_the_run_folder") and s.get("ball_data_is_in_the_run_folder")
            and s.get("model_is_a_local_stand_in") and s.get("ball_talks_to_the_test_proxy_only"),
            run_folder_problem=f.get("run_folder_problem", ""),
            folder_problems={k: v.get("problem") for k, v in folders.items() if v.get("problem")}),
        "outbound_network_blocked": _condition(
            block.get("ok") is True and s.get("backend_blocks_outbound") and s.get("ball_blocks_outbound"),
            self_test=block),
        "no_real_accounts_or_credentials": _condition(
            fresh and s.get("backend_key_store_is_its_own_file") and s.get("ball_sends_fixed_messages_only")
            and bool(messages) and not named,
            data_folders_start_empty=fresh, messages_naming_an_account=named),
        "no_browser_or_gui_tools": _condition(
            s.get("starts_no_browser") and s.get("backend_refuses_browser_and_desktop")
            and s.get("ball_refuses_browser_launch")),
        "installed_xiaoyan_untouched": _condition(
            ports_apart and not f.get("run_folder_problem") and s.get("ball_never_starts_a_real_xiaoyan")
            and s.get("ball_never_calls_the_installed_ball") and s.get("stops_only_its_own_processes"),
            test_ports=f.get("test_ports"), installed_ports=f.get("installed_ports")),
        "safety_stops_intact": _condition(
            bool(stops) and all(v is True for v in stops.values()) and s.get("safety_checked_after_every_check")
            and s.get("isolation_checked_when_up_and_after_every_check"),
            failed_self_tests=[k for k, v in stops.items() if v is not True]),
        "phase0_difference_recorded": _condition(difference_recorded),
    }
    failed = [name for name in CONDITIONS if not c[name]["ok"]]
    return {"scope": SCOPE, "applies": not failed, "failed": failed, "conditions": c,
            "script_facts_not_true": sorted(k for k, v in s.items() if v is not True)}


def decide(v: dict, f: dict | None) -> dict:
    """Pure: the gate's answer from the versions and (when the guards changed) the facts."""
    out: dict = {"phase0": v, "exception_scope": SCOPE}
    if v.get("unchanged_since_accepted"):
        out.update(status=UNCHANGED, may_start=True, is_pass=True, phase0_live_acceptance=LIVE_DONE)
        return out
    ex = judge_exception(f or {}, difference_recorded=bool(v.get("difference_readable") and v.get("changed_files")))
    out.update(
        exception=ex, facts=f or {},
        # The code that would run has NOT been accepted live. Whatever this round shows, that
        # stays open, and it stays a release blocker.
        phase0_live_acceptance=LIVE_NOT_DONE, is_pass=False,
        status=WARNING if ex["applies"] else BLOCKED, may_start=bool(ex["applies"]),
        note=("Phase 0 guard files differ from the code accepted live. Recorded as a WARNING for the "
              "isolated Phase 2 round only; this is not a pass and Phase 0 was not re-accepted."
              if ex["applies"] else
              "Phase 0 guard files differ from the code accepted live and the isolated-Phase-2 "
              "exception does not apply: " + ", ".join(ex["failed"])))
    return out


def gate(only: str) -> dict:
    v = versions()
    return decide(v, None if v["unchanged_since_accepted"] else facts(only))


# ---- once the test processes are up: is the round what was approved? ---------------------

def runtime_problems(backend: dict | None, orb: dict | None, browser_children: list) -> list[str]:
    """Pure: what a test process reported about itself that breaks the isolation. A report
    that could not be read (None) is not judged here - the caller says whether it must be."""
    bad: list[str] = []
    if backend is not None:
        if not backend.get("data_root_inside_run"):
            bad.append("backend:data_outside_the_run_folder")
        if not backend.get("key_store_is_its_own_file"):
            bad.append("backend:key_store_not_its_own_file")
        if not backend.get("model_is_a_stand_in") or not backend.get("api_key_is_the_stand_in"):
            bad.append("backend:model_or_key_not_the_stand_in")
        if backend.get("confirmed_accounts") != 0:
            bad.append("backend:an_account_is_bound_or_not_known")
        if (backend.get("outbound_block") or {}).get("ok") is not True:
            bad.append("backend:outbound_network_not_blocked")
        if not backend.get("screen_channels_refused"):
            bad.append("backend:browser_or_desktop_channel_open")
        if backend.get("inputs_sent"):
            bad.append("backend:mouse_keyboard_or_window_input_was_sent")
    if orb is not None:
        if not orb.get("data_root_inside_run") or not orb.get("state_dir_inside_run"):
            bad.append("ball:data_outside_the_run_folder")
        if (orb.get("outbound_block") or {}).get("ok") is not True:
            bad.append("ball:outbound_network_not_blocked")
        if not orb.get("talks_to_the_test_proxy_only"):
            bad.append("ball:not_on_the_test_line")
        if not orb.get("browser_launch_refused"):
            bad.append("ball:browser_launch_not_refused")
    if browser_children:
        bad.append("a_browser_was_started_by_a_test_process")
    return bad
