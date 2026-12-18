"""The reviewed launcher for the v4 GUI held-out evaluation (harness repair, 2026-11-30).

Why it exists: the v4 attempt of 2026-11-30 15:51 was typed as one long line into an
interactive terminal tool, which sent Ctrl-C two seconds later and spent the one-time approval
with no case run. This launcher is started by a short command (or as a background process) and
runs the evaluation as a SEPARATE child:

  - the child is the frozen entry point `scripts/gui_input_live_check.py --run --heldout-v4`
    (or, rehearsing, tests/integration/gui_rehearsal_child.py with stand-ins only);
  - its own process group, stdin closed, output to a log file: a Ctrl-C typed or injected into the
    launcher's console reaches the launcher only, which turns it into ONE controlled stop (Ctrl-Break
    to the child, recorded as interrupted_by_launcher) - never a silent kill;
  - a fresh run folder per attempt (the run tag); the child writes its durable record there;
  - a startup deadline: no record in time -> controlled stop, then end the child, recorded;
  - exit code and ending recorded in launches/<tag>.json (never the approval token);
  - never retried, never resumed; it never creates or grants an approval.

Live mode refuses unless the environment holds a token that the owner's approval record shows
as granted for scope gui_input_heldout_v4, unused, and recent. Rehearsal mode refuses if any
token is present.

    python scripts/gui_v4_launch.py --rehearsal [--mode normal|slow|cap|crash|slow_start] [--out DIR]
    python scripts/gui_v4_launch.py --live
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
LIVE_SCOPE = "gui_input_heldout_v4"
LIVE_OUT = ROOT / "runtime" / "gui_input_heldout_v4"
REHEARSAL_OUT = ROOT / "runtime" / "gui_v4_rehearsal"
APPROVAL_MAX_AGE_S = 2 * 3600          # an approval older than this is not fresh: refused
STARTUP_TIMEOUT_S = 60.0               # the child must write its record by then
STOP_GRACE_S = 45.0                    # after a controlled stop, how long the child has to end
RUN_CEILING_S = 3 * 3600               # never let an attempt run unbounded
EXIT_REFUSED, EXIT_STARTUP_TIMEOUT, EXIT_CHILD_KILLED = 10, 31, 32
CREATE_NEW_PROCESS_GROUP = 0x00000200


def check_live_approval(out: Path, env: dict, *, now=time.time) -> tuple[bool, str]:
    """A fresh, explicit owner approval for the live scope, unused. Read only - never creates one."""
    from tests.integration import live_session_guard as guard

    token = str(env.get(guard.APPROVAL_ENV, "") or "").strip()
    if not token:
        return False, "no_owner_approval_in_the_environment"
    try:
        data = guard._load(out)
    except Exception as exc:  # noqa: BLE001
        return False, f"approval_record_unreadable:{type(exc).__name__}"
    rec = next((a for a in data.get("approvals") or [] if a.get("token") == token), None)
    if rec is None:
        return False, "approval_not_on_record"
    if rec.get("scope") != LIVE_SCOPE:
        return False, "approval_for_another_scope"
    if rec.get("state") != "unused":
        return False, f"approval_already_{rec.get('state')}"
    if now() - float(rec.get("granted_at") or 0) > APPROVAL_MAX_AGE_S:
        return False, "approval_not_fresh"
    return True, ""


def _find_record(out: Path, tag: str) -> Path | None:
    hits = sorted((out / "runs").glob(f"*_{tag}*/session_record.json"))
    return hits[0] if hits else None


def _read_record(path: Path | None) -> dict:
    if path is None:
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _stop_child(proc, *, grace_s: float) -> dict:
    """One controlled stop (Ctrl-Break to the child's group); ended by force only if it does not end
    within the grace. Said exactly as it happened."""
    out = {"controlled_stop_sent": False, "ended_within_grace": False, "killed": False}
    if proc.poll() is not None:
        out["ended_within_grace"] = True
        return out
    try:
        if os.name == "nt":
            os.kill(proc.pid, signal.CTRL_BREAK_EVENT)
        else:
            proc.send_signal(signal.SIGINT)
        out["controlled_stop_sent"] = True
    except OSError as exc:
        out["controlled_stop_error"] = type(exc).__name__
    try:
        proc.wait(timeout=grace_s)
        out["ended_within_grace"] = True
    except subprocess.TimeoutExpired:
        proc.kill()
        out["killed"] = True
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            out["still_running_after_kill"] = True
    return out


def launch(*, mode: str, out: Path, child_args: list[str], env: dict, startup_timeout_s: float = STARTUP_TIMEOUT_S,
           stop_grace_s: float = STOP_GRACE_S, stop_after_phase: str = "", ceiling_s: float = RUN_CEILING_S) -> dict:
    """Start the child once, watch it, record how it ended. Never retried."""
    from app.files import atomic

    out = Path(out)
    tag = secrets.token_hex(4)
    launches = out / "launches"
    launches.mkdir(parents=True, exist_ok=True)
    log_path = launches / f"{tag}.log"
    rec_path = launches / f"{tag}.json"
    child_env = dict(env)
    child_env["XIAOYAN_GUI_RUN_TAG"] = tag
    record = {"tag": tag, "mode": mode, "started": time.time(), "child": [Path(a).name for a in child_args[:2]],
              "retried": False, "launcher_stop": None, "startup_timeout": False}

    def save():
        atomic.write_text(rec_path, json.dumps(record, ensure_ascii=False, indent=1, default=str))

    try:
        with open(log_path, "wb") as log:
            proc = subprocess.Popen([sys.executable, "-X", "utf8", *child_args], cwd=str(ROOT), env=child_env,
                                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                    creationflags=CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0)
    except OSError as exc:
        record.update(startup_failed=f"{type(exc).__name__}: {str(exc)[:120]}", exit_code=None,
                      termination="failed_preflight", ended=time.time())
        save()
        return record
    record["child_pid"] = proc.pid
    save()
    rec_file = None
    try:
        deadline = time.time() + startup_timeout_s
        while rec_file is None and proc.poll() is None and time.time() < deadline:
            time.sleep(0.2)
            rec_file = _find_record(out, tag)
        rec_file = rec_file or _find_record(out, tag)
        if rec_file is None and proc.poll() is None:
            record["startup_timeout"] = True
            record["launcher_stop"] = _stop_child(proc, grace_s=stop_grace_s)
        else:
            record["record_seen_at"] = time.time()
            save()
            end_by = time.time() + ceiling_s
            while proc.poll() is None:
                if stop_after_phase and rec_file is not None:
                    phases = [p.get("phase") for p in (_read_record(rec_file).get("phases") or [])]
                    if stop_after_phase in phases:
                        record["launcher_stop"] = {"reason": f"rehearsal_stop_after:{stop_after_phase}",
                                                   **_stop_child(proc, grace_s=stop_grace_s)}
                        break
                if time.time() > end_by:
                    record["launcher_stop"] = {"reason": "run_ceiling", **_stop_child(proc, grace_s=stop_grace_s)}
                    break
                time.sleep(0.2)
                rec_file = rec_file or _find_record(out, tag)
    except KeyboardInterrupt:
        # A Ctrl-C reached the launcher (its console): one controlled stop of the child, recorded.
        record["launcher_stop"] = {"reason": "ctrl_c_at_the_launcher", **_stop_child(proc, grace_s=stop_grace_s)}
    finally:
        try:
            proc.wait(timeout=stop_grace_s)
        except subprocess.TimeoutExpired:
            record["launcher_stop"] = {"reason": "did_not_end", **_stop_child(proc, grace_s=stop_grace_s)}
        record["exit_code"] = proc.returncode
        rec_file = rec_file or _find_record(out, tag)
        child = _read_record(rec_file)
        record["run_folder"] = rec_file.parent.name if rec_file else ""
        if child.get("termination"):
            record["termination"] = child["termination"]
        elif rec_file is not None:
            # The child never wrote its ending (killed, crashed): the next inspection records it.
            from tests.integration import session_record as srec

            found = srec.recover_incomplete(out)
            mine = next((f for f in found if f.get("folder") == rec_file.parent.name), None)
            record["termination"] = (mine or {}).get("termination", "uncertain_termination")
            record["recovered"] = bool(mine)
        else:
            record["termination"] = "failed_preflight" if record.get("startup_timeout") else "uncertain_termination"
        if record.get("startup_timeout"):
            record["exit_code_meaning"] = "startup_timeout"
        record["ended"] = time.time()
        save()
    return record


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--live", action="store_true")
    g.add_argument("--rehearsal", action="store_true")
    ap.add_argument("--mode", default="normal")
    ap.add_argument("--out", default="")
    ap.add_argument("--startup-timeout", type=float, default=STARTUP_TIMEOUT_S)
    ap.add_argument("--stop-grace", type=float, default=STOP_GRACE_S)
    ap.add_argument("--stop-after-phase", default="")
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    from tests.integration import live_session_guard as guard
    from tests.integration import session_record as srec

    env = dict(os.environ)
    if args.rehearsal:
        if env.get(guard.APPROVAL_ENV, "").strip():
            print(json.dumps({"refused": "a rehearsal never runs with an approval token in its environment"}))
            return EXIT_REFUSED
        out = Path(args.out) if args.out else REHEARSAL_OUT
        out.mkdir(parents=True, exist_ok=True)
        child = [str(ROOT / "tests" / "integration" / "gui_rehearsal_child.py"), "--out", str(out), "--mode", args.mode]
        rec = launch(mode=f"rehearsal:{args.mode}", out=out, child_args=child, env=env,
                     startup_timeout_s=args.startup_timeout, stop_grace_s=args.stop_grace,
                     stop_after_phase=args.stop_after_phase)
    else:
        out = LIVE_OUT
        ok, why = check_live_approval(out, env)
        if not ok:
            print(json.dumps({"refused": why}))
            return EXIT_REFUSED
        found = srec.recover_incomplete(out)            # earlier attempts that never ended: recorded
        if found:
            print(json.dumps({"earlier_attempts_recorded_as_uncertain": [f.get("folder") for f in found]}))
        child = [str(ROOT / "scripts" / "gui_input_live_check.py"), "--run", "--heldout-v4"]
        rec = launch(mode="live", out=out, child_args=child, env=env,
                     startup_timeout_s=args.startup_timeout, stop_grace_s=args.stop_grace)
    print(json.dumps({k: rec.get(k) for k in ("tag", "mode", "run_folder", "exit_code", "termination",
                                               "startup_timeout", "launcher_stop")}, ensure_ascii=False, default=str))
    if rec.get("startup_timeout"):
        return EXIT_STARTUP_TIMEOUT
    if (rec.get("launcher_stop") or {}).get("killed"):
        return EXIT_CHILD_KILLED
    code = rec.get("exit_code")
    return int(code) if isinstance(code, int) else srec.EXIT_CODES["uncertain_termination"]


if __name__ == "__main__":
    raise SystemExit(main())
