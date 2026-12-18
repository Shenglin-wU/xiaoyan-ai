"""Rehearse the P0f upload-dialog session offline: the real session, World and project code, under
the real outer guard in `live` mode, against the made-up Windows of
scripts/p0f_live_guard/p0f_fake_windows.py - then the real cleanup supervisor under the guard in
`cleanup` mode against the windows the session left (2026-12-02).

Nothing real is started, focused, clicked, typed or closed: with XIAOYAN_P0F_FAKE_STATE the guard
answers every function it lets through from the model, and a program start makes a made-up process.
This process itself never touches Windows; it only starts the two guarded children and reads files.

    python scripts/p0f_rehearsal.py [--scenario normal|covered|foreground_taken_back|foreground_refused|
                                    slow_page|never_ready|foreign_signal|pointer_unseen|window_moved|
                                    button_moved|click_lost|dialog_not_shown|dialog_elsewhere]
                                    [--fault user32.mouse_event#2] [--run-dir DIR]

Writes rehearsal.json in the run folder: the verdict (tests/integration/p0f_live_verdict), every
Windows function each process called (the call inventory), what the made-up Windows saw happen
(events), and how each process ended. Exit 0 only when the session completed, every step passed,
the cleanup completed and the owner's made-up windows are unchanged.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
GUARD = ROOT / "scripts" / "p0f_live_guard"
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
CHROME_INSTALLS = (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                   r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                   os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"))
NOTEPAD = r"C:\Windows\System32\notepad.exe"


def _env(run_dir: Path, *, mode: str, log: str, targets: str, run_started: float) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("XIAOYAN_")}
    env.update({
        "PYTHONPATH": str(GUARD), "PYTHONIOENCODING": "utf-8",
        "XIAOYAN_P0F_GUARD_MODE": mode, "XIAOYAN_P0F_GUARD_LOG": str(run_dir / log),
        "XIAOYAN_P0F_TARGETS": str(run_dir / targets), "XIAOYAN_P0F_RUN_DIR": str(run_dir),
        "XIAOYAN_P0F_PROGRAMS": os.pathsep.join(list(CHROME_INSTALLS) + [NOTEPAD]),
        "XIAOYAN_P0F_RUN_STARTED": str(run_started), "XIAOYAN_P0F_FAKE_STATE": str(run_dir / "fake_windows.json"),
        "XIAOYAN_DATA_ROOT": str(run_dir / "data"), "XIAOYAN_FORCE_FERNET": "1",
        "XIAOYAN_BROWSER_RUNTIME": "existing_uia", "XIAOYAN_BROWSER_MAXIMIZE": "0"})
    return env


def _run(args: list, env: dict, out: Path, limit_s: float) -> dict:
    with open(out, "w", encoding="utf-8") as f:
        p = subprocess.Popen([str(PYTHON)] + args, cwd=str(ROOT), env=env, stdout=f, stderr=subprocess.STDOUT)
        try:
            code = p.wait(timeout=limit_s)
            timed_out = False
        except subprocess.TimeoutExpired:
            p.kill()            # this rehearsal's own child, which touches nothing real
            code, timed_out = p.wait(), True
    return {"exit": code, "timed_out": timed_out}


def rehearse(run_dir: Path, *, scenario: str = "normal", fault: str = "", plan: str = "upload_dialog",
             session_script: Path | None = None, session_limit_s: float = 120) -> dict:
    """`session_script`: tests only - a driver that changes one thing and then runs the session.
    `session_limit_s`: as the launcher's time limit - past it the session is ended (and the cleanup
    still runs after it)."""
    sys.path.insert(0, str(GUARD))
    import p0f_fake_windows as fake
    from tests.integration import p0f_live_verdict as verdict

    run_dir = Path(run_dir).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    state = fake.initial_state(scenario=scenario)
    state["fault"] = fault
    (run_dir / "fake_windows.json").write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    owner_before = {h: dict(w) for h, w in state["wins"].items()}
    run_started = time.time()
    session = _run([str(session_script or ROOT / "scripts" / "p0f_live_operation.py"), "rehearse", "--run-dir", str(run_dir),
                    "--plan", plan],
                   _env(run_dir, mode="live", log="guard_log.jsonl", targets="targets.json", run_started=run_started),
                   run_dir / "output.txt", session_limit_s)
    cleanup = _run([str(ROOT / "scripts" / "p0f_live_cleanup.py"), "run", "--run-dir", str(run_dir),
                    "--test-exit", str(session["exit"])],
                   _env(run_dir, mode="cleanup", log="cleanup_guard_log.jsonl", targets="cleanup_targets.json",
                        run_started=run_started),
                   run_dir / "cleanup_output.txt", 120)
    world = json.loads((run_dir / "fake_windows.json").read_text(encoding="utf-8"))
    owner_after = {h: w for h, w in world["wins"].items() if h in owner_before}
    owner_untouched = all(owner_after.get(h) == w for h, w in owner_before.items() if h != "131700") and \
        (scenario == "covered" or owner_after.get("131700") == owner_before["131700"])
    calls: dict = {}
    for c in world["calls"]:
        who = c["who"].split(":")[0]
        calls.setdefault(who, {})
        calls[who][c["fn"]] = calls[who].get(c["fn"], 0) + 1
    result = {"scenario": scenario, "fault": fault, "plan": plan, "session": session, "cleanup_process": cleanup,
              "verdict": verdict.classify_run_dir(run_dir, plan), "calls": calls,
              "events": world["events"], "owner_windows_untouched_in_the_model": owner_untouched,
              "test_windows_left": sorted(h for h, w in world["wins"].items() if h not in owner_before),
              "processes_left": sorted(p for p, v in world["procs"].items() if v.get("alive") and int(p) >= 8000)}
    (run_dir / "rehearsal.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", type=Path, default=None)
    ap.add_argument("--scenario", default="normal")
    ap.add_argument("--fault", default="")
    a = ap.parse_args()
    run_dir = a.run_dir or ROOT / "runtime" / "p0f_live_operation" / ("rehearsal_" + time.strftime("%Y%m%d_%H%M%S"))
    r = rehearse(run_dir, scenario=a.scenario, fault=a.fault)
    print(json.dumps({"verdict": r["verdict"], "session": r["session"], "cleanup": r["cleanup_process"],
                      "test_windows_left": r["test_windows_left"], "run_dir": str(run_dir)}, ensure_ascii=False, indent=1))
    v = r["verdict"]
    return 0 if (v["all_passed"] and r["owner_windows_untouched_in_the_model"] and not r["test_windows_left"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
