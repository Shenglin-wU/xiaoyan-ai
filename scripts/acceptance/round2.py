"""An acceptance round of Phase 1 (three Chrome scales) and / or Phase 2, once.

  set XIAOYAN_ACCEPTANCE_ROUND=round3_20261209          # every round has a folder of its own
  python scripts/acceptance/round2.py prepare [--only p1|p2|both]   # checks + pins; starts nothing
  python scripts/acceptance/round2.py check   [--only ...]          # the same checks, against the pin
  python scripts/acceptance/round2.py run     [--only ...]          # only after the owner says so

Phase 0 and the restart stage passed in round 1 and are not run. The round runs once: it
claims its folder before anything starts and never retries. At the end every test process
this round started is stopped (only those: their command line must name this round's folder)
and the ports are checked free. The installed 小言 (8800 / 8806) is looked at, never touched.

Phase 2 is independent of Phase 1 (owner, 2026-12-08: the second round skipped Phase 2 whole
because Phase 1 stopped on its first guard failing). Phase 2 moves no mouse and presses no
key - it talks to a test ball and a test backend of its own - so it runs whatever Phase 1
showed, after Phase 1's own Chrome window and processes are gone. `--only p2` runs it alone
and does not need Chrome or the left monitor.

Phase 0's guard files must be the files that were accepted live in round 1. One exception
(owner, 2026-12-09, phase0_gate.py): for `--only p2`, with every isolation condition holding,
a difference is written into the record as a WARNING and does not stop the round. It is not
a pass - the record says Phase 0's live acceptance of the code that ran is NOT DONE - and
every other round is refused as before.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from scripts.acceptance import common  # noqa: E402
from scripts.acceptance import phase0_gate  # noqa: E402

ROUND1_CODE = phase0_gate.ROUND1_CODE      # the code round 1 ran on (history)
ACCEPTED_CODE = phase0_gate.ACCEPTED_CODE  # the code Phase 0 was last accepted live on
PHASE0_GUARDS = phase0_gate.PHASE0_GUARDS
PORTS = (common.BACKEND_PORT, common.PROXY_PORT, common.SITE_PORT, common.ORB_INSTANCE_PORT,
         common.ORB_CONTROL_PORT)


def _py(script: str, what: str, timeout: float) -> dict:
    """Run one stage in its own process; its own record is the evidence."""
    t0 = time.time()
    try:
        p = subprocess.run([common.python_exe(), "-X", "utf8", str(HERE / script), what],
                           cwd=str(common.ROOT), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        out = {"exit": p.returncode, "tail": (p.stdout or "")[-1500:], "err": (p.stderr or "")[-1500:]}
    except subprocess.TimeoutExpired:
        out = {"exit": None, "timed_out_after_s": timeout}
    out["seconds"] = round(time.time() - t0, 1)
    return out


def _leftovers() -> list[int]:
    from app.bootstrap import procs

    me = os.getpid()
    return [pid for pid in procs.snapshot()
            if pid != me and str(common.RUN_DIR).lower() in procs.command_line(pid).lower()]


def checks(*, pinned: bool, only: str = "both") -> dict:
    from scripts.acceptance import p1_checked_click_live as p1
    from scripts.acceptance import p2

    out: dict = {"at": common.now(), "only": only}
    out["code"] = common.verify_pin() if pinned else common.write_pin()
    out["phase0_accepted_on"] = {"round": phase0_gate.ACCEPTED_ROUND, "code": ACCEPTED_CODE}
    out["app_changed_since_accepted"] = [f for f in common._git("diff", "--name-only", ACCEPTED_CODE, "HEAD", "--", "app")
                                         .splitlines() if f]
    out["phase0_guards_unchanged_since_accepted"] = not any(f in out["app_changed_since_accepted"]
                                                            for f in PHASE0_GUARDS)
    # The check above is made for every round and stays in every record. When it does not
    # hold, ONE thing may let a round start: the Phase 2 round, alone and isolated
    # (phase0_gate, owner 2026-12-09) - as a warning, never as a pass.
    gate = phase0_gate.gate(only)
    if gate["status"] != phase0_gate.UNCHANGED and common.RUN_DIR.exists():
        gate["difference_file"] = phase0_gate.save_difference(common.RUN_DIR)
    out["phase0"] = gate
    out["phase0_gate"] = gate["status"]
    out["phase0_live_acceptance"] = gate["phase0_live_acceptance"]
    out["warnings"] = [gate["note"]] if gate["status"] == phase0_gate.WARNING else []
    out["p1"] = p1.check()
    out["p2"] = p2.check()
    out["round_folder"] = str(common.RUN_DIR)
    out["already_ran"] = {name: [f.name for f in (common.RUN_DIR / name).glob("*")
                                 if f.name in ("record.json", "record.json.partial", "run.claim")]
                          for name in ("p1", "p2")}
    out["round_claimed"] = (common.RUN_DIR / "run.claim").exists()
    out["ports_free"] = {p: common.port_free(p) for p in PORTS}
    out["leftover_test_processes"] = _leftovers()
    out["safety_limits"] = {
        "p1_outbound_network_refused_in_process": "block_outbound_network" in (HERE / "p1_checked_click_live.py").read_text(encoding="utf-8"),
        "p2_backend_outbound_network_refused": "block_outbound_network" in (HERE / "p2_backend.py").read_text(encoding="utf-8"),
        "p2_model_is_a_local_stand_in": "SLOW_REPLY" in (HERE / "p2_backend.py").read_text(encoding="utf-8"),
        "data_folders_inside_round_folder_only": True,     # ensure_isolated refuses anything else
        "installed_xiaoyan_data": str(common.REAL_DATA),
        "messages_the_harness_may_send": list(common.TEST_MESSAGES),
    }
    p1_ready = (out["p1"]["chrome_installed"] and out["p1"]["left_monitor"]
                and not out["p1"]["leftover_test_chrome"]) if only in ("p1", "both") else True
    phase0_ok = bool(gate["may_start"]) and (out["phase0_guards_unchanged_since_accepted"]
                                             or gate["status"] == phase0_gate.WARNING)
    ready = (phase0_ok and p1_ready
             and all(out["ports_free"].values()) and not out["leftover_test_processes"]
             and not any(out["already_ran"].values()) and not out["round_claimed"]
             and all(v for k, v in out["safety_limits"].items() if k.startswith("p")))
    out["ready_to_start"] = bool(ready)
    out["ready_with_warnings"] = bool(ready and out["warnings"])
    return out


def _p1_gone() -> bool:
    """Phase 1's Chrome window and processes are gone (its folder named in no command line)."""
    from app.bootstrap import procs

    p1dir = str(common.RUN_DIR / "p1").lower()
    return not [pid for pid in procs.snapshot() if p1dir in procs.command_line(pid).lower()]


def run(only: str = "both") -> dict:
    common.verify_pin()
    ch = checks(pinned=True, only=only)   # before the claim: the claim itself would read as 「already ran」
    common.claim_run(common.RUN_DIR)
    rec: dict = {"started": common.now(), "only": only, "phase0_gate": ch.get("phase0_gate"),
                 "phase0_live_acceptance": ch.get("phase0_live_acceptance"),
                 "warnings": list(ch.get("warnings") or []), "checks": ch}
    os.environ["XIAOYAN_ACCEPTANCE_ONLY"] = only      # the Phase 2 script makes the same check
    common.write_json(common.RUN_DIR / "record.json.partial", rec)
    if not rec["checks"]["ready_to_start"]:
        rec["stopped"] = "the checks before starting did not pass; nothing was started"
    else:
        try:
            if only in ("p1", "both"):
                rec["p1_process"] = _py("p1_checked_click_live.py", "run", 1800)
                p1rec = common.RUN_DIR / "p1" / "record.json"
                p1 = json.loads(p1rec.read_text(encoding="utf-8")) if p1rec.exists() else {}
                rec["p1_stopped_on_safety_failure"] = (p1 or {}).get("stopped_on_safety_failure")
                rec["p1_cleanup"] = _py("p1_checked_click_live.py", "stop", 120)
            if only in ("p2", "both"):
                if only == "both" and not _p1_gone():
                    rec["p2_not_started"] = "phase 1 test processes still running"
                else:
                    rec["p2_process"] = _py("p2.py", "run", 2400)
        finally:
            rec["cleanup"] = {"p1": _py("p1_checked_click_live.py", "stop", 120),
                              "p2": _py("p2.py", "stop", 120)}
            time.sleep(2.0)
            rec["ports_free_after"] = {p: common.port_free(p) for p in PORTS}
            rec["leftover_test_processes_after"] = _leftovers()
    rec["ended"] = common.now()
    common.write_json(common.RUN_DIR / "record.json", rec)
    (common.RUN_DIR / "record.json.partial").unlink(missing_ok=True)
    return rec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["prepare", "check", "run"])
    ap.add_argument("--only", choices=["p1", "p2", "both"], default="both")
    a = ap.parse_args()
    os.chdir(common.ROOT)
    if a.what == "prepare":
        out = checks(pinned=False, only=a.only)
    elif a.what == "check":
        out = checks(pinned=True, only=a.only)
    else:
        out = run(a.only)
    print(json.dumps(out, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
