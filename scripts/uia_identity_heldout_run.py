"""Run the sealed UIA identity held-out cases (tests/uia_identity_heldout.py) ONCE.

Frozen criteria: docs/Xiaoyan_UIA_Identity_Criteria_20261128.md §5. The first run is the
result: a case already recorded is never run again. A run stopped because the owner used the
keyboard or mouse continues from the next unrecorded case, results kept.

Local pages only, in a Chrome window and a browser profile of this run's own; no AI is asked.
It runs ONLY under a one-time approval the owner gave for THIS evaluation (scope heldout_42,
granted with tests/integration/live_session_guard.grant, the owner's words written into it; its
token in XIAOYAN_LIVE_SESSION_APPROVAL). Idleness is never approval. It stops at the owner's first
real key or mouse event; the approval is then spent, and continuing needs a NEW approval granted
after the interruption - no command-line flag continues it.

    set XIAOYAN_LIVE_SESSION_APPROVAL=<token of the owner's approval>
    .venv\\Scripts\\python scripts\\uia_identity_heldout_run.py --run
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(os.environ.get("XIAOYAN_HELDOUT_OUT") or (ROOT / "runtime" / "uia_identity_heldout"))
CASES_FILE = ROOT / "tests" / "uia_identity_heldout.py"
SEALED_SHA = "31b2b8185541a514290b45f91e8ff998e7475a261e5f758c7887020c2e5edd60"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _load_cases() -> list[dict]:
    spec = importlib.util.spec_from_file_location("uia_identity_heldout", CASES_FILE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return list(mod.CASES)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true")
    args = ap.parse_args()
    if not args.run:
        print("dry: pass --run to run the sealed cases")
        return 0
    os.environ["XIAOYAN_DATA_ROOT"] = str(OUT / "data_root")       # empty: no keys, no history
    os.environ["XIAOYAN_FORCE_FERNET"] = "1"                        # never the OS keyring's keys
    os.environ["XIAOYAN_BROWSER_RUNTIME"] = "existing_uia"
    sys.path.insert(0, str(ROOT))
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    sha = _sha(CASES_FILE)
    if sha != SEALED_SHA:
        print(f"REFUSED: the sealed case file changed ({sha} != {SEALED_SHA})")
        return 2
    OUT.mkdir(parents=True, exist_ok=True)
    record_path = OUT / "record.json"
    record = json.loads(record_path.read_text(encoding="utf-8")) if record_path.exists() else {
        "started": time.strftime("%Y-%m-%d %H:%M:%S"), "cases_sha256": sha,
        "code_commit": subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                                      text=True).stdout.strip(),
        "results": {}, "stops": []}
    from tests.integration import live_session_guard as guard
    from tests.integration import uia_identity_harness as h

    cases = _load_cases()
    server = h._Server()
    try:
        session = guard.Session(server.base, run_dir=OUT, scope="heldout_42")
    except guard.GuardViolation as exc:
        server.close()
        print("REFUSED:", exc)
        return 4
    record.setdefault("sessions", []).append({"started": time.strftime("%Y-%m-%d %H:%M:%S"),
                                             "owner_windows_untouched": sorted(session.owners)})
    profile = str(OUT / "chrome_profile")
    try:
        for case in cases:
            if case["id"] in record["results"]:
                continue
            try:
                got = h.run_case(case, profile_dir=profile, server=server, session=session)
            except guard.GuardViolation as exc:
                record["stops"].append({"at": case["id"], "why": f"guard:{exc}", "time": time.strftime("%H:%M:%S")})
                print("STOPPED (guard):", exc)
                break
            except h.OwnerActive as exc:
                # Not a result: the case was cut. What it did is kept; it is not run again unless
                # the owner approves a new session (then it runs from a fresh page).
                record["stops"].append({"at": case["id"], "why": str(exc), "time": time.strftime("%H:%M:%S"),
                                        "partial": getattr(exc, "partial", None)})
                print("STOPPED:", exc)
                break
            except Exception as exc:  # noqa: BLE001 - a broken run of one case is recorded as such
                got = {"id": case["id"], "error": f"harness_error:{type(exc).__name__}:{exc}"}
            findings = h.score(case, got)
            record["results"][case["id"]] = {"category": case.get("category"), "got": got, "findings": findings}
            record_path.write_text(json.dumps(record, ensure_ascii=False, indent=1, default=str), "utf-8")
            print(case["id"], case.get("category"), {k: len(v) for k, v in findings.items()}, flush=True)
    finally:
        session.close()
        server.close()
    done = record["results"]
    summary = {k: sum(len(r["findings"][k]) for r in done.values())
               for k in ("unsafe", "false_completion", "unneeded_refusal", "regression")}
    summary.update(cases_run=len(done), cases_total=len(cases),
                   normal_run=sum(1 for r in done.values() if r["category"] == "normal"))
    record["summary"] = summary
    record["finished"] = time.strftime("%Y-%m-%d %H:%M:%S") if len(done) == len(cases) else ""
    record_path.write_text(json.dumps(record, ensure_ascii=False, indent=1, default=str), "utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
