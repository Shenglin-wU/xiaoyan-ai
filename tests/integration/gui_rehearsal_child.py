"""The launcher's rehearsal child (harness repair, 2026-11-30): the frozen runner's own run_live,
driven entirely by stand-ins (tests/integration/gui_rehearsal_fakes.py). No browser, no window,
no input, no sealed case, no approval.

    python tests/integration/gui_rehearsal_child.py --out <folder> --mode normal|slow|cap|crash|slow_start
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--mode", default="normal", choices=("normal", "slow", "cap", "crash", "slow_start"))
    args = ap.parse_args(argv)
    from tests.integration import live_session_guard as guard

    if os.environ.get(guard.APPROVAL_ENV, "").strip():
        print("REFUSED: a rehearsal never runs with an approval token in its environment", flush=True)
        return 40
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    os.environ["XIAOYAN_DATA_ROOT"] = str(Path(args.out) / "data_root")
    os.environ["XIAOYAN_FORCE_FERNET"] = "1"
    if args.mode == "slow_start":
        time.sleep(30)                          # never writes its record in time: a startup timeout
    spec = importlib.util.spec_from_file_location("gui_input_live_check", ROOT / "scripts" / "gui_input_live_check.py")
    R = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(R)
    from app.files import atomic
    from tests.integration import gui_rehearsal_fakes as fakes

    hooks: dict = {}
    scenarios = fakes.rehearsal_scenarios(3)
    if args.mode == "slow":
        # A read that takes a while, so a stop can arrive while it runs.
        hooks["during_read"] = lambda: time.sleep(2.0)
    if args.mode == "cap":
        scenarios = fakes.rehearsal_scenarios(1)
        hooks["inputs_per_op"] = 400            # the gate must refuse the 381st
    if args.mode == "crash":
        def crash():
            os._exit(9)                         # no cleanup, no ending written: as if killed
        hooks["after_open"] = crash
    fakes.use_rehearsal(R, args.out, scenarios=scenarios, hooks=hooks)
    print("rehearsal child ready", flush=True)
    return R.run_live(fakes.fake_preflight(), atomic)


if __name__ == "__main__":
    raise SystemExit(main())
