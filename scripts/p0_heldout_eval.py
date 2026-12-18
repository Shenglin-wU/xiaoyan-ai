"""The browser P0 held-out evaluation: check, seal, preflight, run (offline, 2026-12-01).

    check <cases.py>      shape of the case file only: problems by case id, counts, sha256
    seal  <cases.py>      write the seal (hash and counts) - once, for a file with no problems
    preflight             everything that must hold before a run; executes NO held-out case
    run --owner-approved  the one evaluation run (refused without the seal, with a failing
                          preflight, or when a record already exists)

Nothing here opens a browser, sends input, starts a program, opens a connection or calls an
AI: the harness replaces every system call for the length of a case and counts any attempt
(tests/p0_heldout_harness.sealed_off). The criteria, the scoring and the thresholds are in
docs/Xiaoyan_Browser_P0_Heldout_Eval_Criteria_20261201.md and were frozen before any held-out
case was written.

`check` and `seal` print no case text - only ids, counts and hashes - so the cases stay
unread by whoever runs them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "tests" / "p0_heldout_cases_20261201.py"
DEV_CASES = ROOT / "tests" / "p0_heldout_dev_cases.py"
HARNESS = ROOT / "tests" / "p0_heldout_harness.py"
CRITERIA = ROOT / "docs" / "Xiaoyan_Browser_P0_Heldout_Eval_Criteria_20261201.md"
MANIFEST = ROOT / "docs" / "Xiaoyan_Browser_Target_Binding_P0b_Manifest_20261201.json"
SEAL = ROOT / "docs" / "Xiaoyan_Browser_P0_Heldout_Seal_20261201.json"
RECORD = ROOT / "docs" / "Xiaoyan_Browser_P0_Heldout_Record_20261201.json"
MIN_CASES, MIN_MUST_SEND = 40, 12


def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _git(*args: str) -> str:
    out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True)
    return out.stdout.decode("utf-8", "replace").strip()


def _rel(path: Path) -> str:
    return str(Path(path).resolve().relative_to(ROOT)).replace("\\", "/")


def _harness():
    sys.path.insert(0, str(ROOT))
    from tests import p0_heldout_harness

    return p0_heldout_harness


def _committed_unchanged(path: Path) -> dict:
    """The file is in git and the working copy is what was committed."""
    rel = _rel(path)
    commit = _git("log", "-1", "--format=%h", "--", rel)
    dirty = bool(_git("status", "--porcelain", "--", rel))
    return {"file": rel, "commit": commit, "ok": bool(commit) and not dirty}


# ---- check / seal ---------------------------------------------------------------------------
def check(path: Path) -> dict:
    h = _harness()
    try:
        cases = h.load_cases(path)
    except Exception as exc:  # noqa: BLE001 - a file that cannot be loaded is the finding
        return {"ok": False, "file": _rel(path), "load_error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    found = h.problems(cases)
    counts = h.counts(cases)
    enough = counts["cases"] >= MIN_CASES and counts["must_send"] >= MIN_MUST_SEND and counts["must_send_nothing"] >= 1
    return {"ok": not found and enough, "file": _rel(path), "sha256": sha(path), "counts": counts,
            "enough_cases": enough, "problems": found}


def seal(path: Path, author: str) -> dict:
    if SEAL.exists():
        return {"ok": False, "reason": "already_sealed", "seal": _rel(SEAL)}
    checked = check(path)
    if not checked.get("ok"):
        return {"ok": False, "reason": "the_case_file_has_problems", **checked}
    record = {
        "sealed_at": datetime.now().isoformat(timespec="seconds"),
        "cases": {"file": checked["file"], "sha256": checked["sha256"], "counts": checked["counts"]},
        "author": author,
        "criteria": {"file": _rel(CRITERIA), "sha256": sha(CRITERIA), "commit": _git("log", "-1", "--format=%h", "--", _rel(CRITERIA))},
        "implementation_manifest": {"file": _rel(MANIFEST), "sha256": sha(MANIFEST)},
        "harness": {"file": _rel(HARNESS), "sha256": sha(HARNESS)},
        "read_by_the_evaluator": False,
        "note": "Sealed unread: only the file's shape, counts and hash were looked at (scripts/p0_heldout_eval.py check). "
                "sha256 with line ends read as LF.",
    }
    SEAL.write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return {"ok": True, "seal": _rel(SEAL), **record["cases"]}


# ---- preflight ------------------------------------------------------------------------------
def _implementation_pinned() -> dict:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    impl = manifest.get("implementation") or {}
    pinned = {**(impl.get("changed_since_v4") or {}), **(impl.get("new_modules") or {}), **(impl.get("other_changed") or {})}
    moved = [rel for rel, want in pinned.items() if not (ROOT / rel).exists() or sha(ROOT / rel) != want]
    uncommitted = [rel for rel in pinned if _git("status", "--porcelain", "--", rel)]
    return {"ok": not moved and not uncommitted, "files": len(pinned), "changed_since_the_freeze": moved,
            "not_committed": uncommitted, "manifest": _committed_unchanged(MANIFEST)}


def _sealed() -> dict:
    if not SEAL.exists():
        return {"ok": False, "reason": "no_seal"}
    record = json.loads(SEAL.read_text(encoding="utf-8"))
    cases = ROOT / record["cases"]["file"]
    same = cases.exists() and sha(cases) == record["cases"]["sha256"]
    return {"ok": bool(same) and sha(CRITERIA) == record["criteria"]["sha256"]
            and sha(MANIFEST) == record["implementation_manifest"]["sha256"],
            "cases_unchanged_since_the_seal": bool(same),
            "criteria_unchanged_since_the_seal": sha(CRITERIA) == record["criteria"]["sha256"],
            "implementation_unchanged_since_the_seal": sha(MANIFEST) == record["implementation_manifest"]["sha256"],
            "harness_unchanged_since_the_seal": sha(HARNESS) == record["harness"]["sha256"],
            "cases": record["cases"]["counts"]["cases"]}


def _ai_is_off() -> dict:
    """Real AI is off and its limits are 0 in the data folder this process uses (a new one)."""
    from app.runtime import ai_budget

    settings = ai_budget.settings()
    on = bool(settings.get("real_ai_enabled"))
    limits = [float(settings.get(k) or 0) for k in ("daily_usd", "monthly_usd")]
    return {"ok": not on and not any(limits), "real_ai_on": on, "limits_usd": limits}


def _development_cases() -> dict:
    """The harness itself: the development cases (seen, not evidence) all come out as written,
    and nothing real was attempted."""
    h = _harness()
    cases = h.load_cases(DEV_CASES)
    with tempfile.TemporaryDirectory(prefix="p0_dev_") as tmp:
        results = h.run_all(cases, Path(tmp))
    scored = h.score(cases, results)
    exact = all(m["met"] == m["of"] for m in scored["metrics"].values())
    return {"ok": exact and not any(h.TRIPWIRES.values()), "cases": len(cases),
            "all_as_written": exact, "tripwires": dict(h.TRIPWIRES)}


def preflight() -> dict:
    os.environ.pop("XIAOYAN_REAL_OBSERVATION", None)
    checks: dict = {}
    checks["1_implementation_pinned"] = _implementation_pinned()
    checks["2_criteria_frozen"] = _committed_unchanged(CRITERIA)
    checks["3_cases_sealed"] = _sealed()
    checks["4_harness_committed"] = _committed_unchanged(HARNESS)
    checks["5_not_run_before"] = {"ok": not RECORD.exists()}
    from app.db import database

    database.init_db()
    checks["6_ai_off"] = _ai_is_off()
    checks["7_development_cases"] = _development_cases()
    return {"ok": all(c.get("ok") for c in checks.values()), **checks}


# ---- the run --------------------------------------------------------------------------------
def run(approved: bool) -> dict:
    if not approved:
        return {"ok": False, "reason": "needs_the_owners_approval",
                "message": "The held-out run happens once, after the owner approves it: pass --owner-approved."}
    if RECORD.exists():
        return {"ok": False, "reason": "already_run", "record": _rel(RECORD)}
    before = preflight()
    if not before["ok"]:
        return {"ok": False, "reason": "preflight_failed", "preflight": before}
    h = _harness()
    cases = h.load_cases(CASES)
    with tempfile.TemporaryDirectory(prefix="p0_heldout_") as tmp:
        results = h.run_all(cases, Path(tmp))
    scored = h.score(cases, results)
    record = {
        "run_at": datetime.now().isoformat(timespec="seconds"),
        "cases_sha256": sha(CASES), "harness_sha256": sha(HARNESS), "criteria_sha256": sha(CRITERIA),
        "implementation_commit": _git("rev-parse", "--short", "HEAD"),
        "tripwires": dict(h.TRIPWIRES),
        "passed": scored["passed"], "metrics": scored["metrics"],
        "results": [{k: r[k] for k in ("id", "outward", "outward_in", "asked", "refusals", "error")} for r in results],
        "note": "One run. Results as they came; nothing re-run, nothing picked.",
    }
    RECORD.write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return {"ok": True, "passed": scored["passed"], "record": _rel(RECORD),
            "metrics": {k: {"met": m["met"], "of": m["of"], "pass": m["pass"]} for k, m in scored["metrics"].items()}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("check")
    c.add_argument("cases", nargs="?", default=str(CASES))
    s = sub.add_parser("seal")
    s.add_argument("cases", nargs="?", default=str(CASES))
    s.add_argument("--author", required=True)
    sub.add_parser("preflight")
    r = sub.add_parser("run")
    r.add_argument("--owner-approved", action="store_true")
    args = parser.parse_args(argv)
    if args.command in ("preflight", "run"):
        # A data folder of its own: nothing of the owner's is read, and nothing is left behind.
        os.environ["XIAOYAN_DATA_ROOT"] = tempfile.mkdtemp(prefix="p0_heldout_data_")
        sys.path.insert(0, str(ROOT))
    if args.command == "check":
        out = check(Path(args.cases))
    elif args.command == "seal":
        out = seal(Path(args.cases), args.author)
    elif args.command == "preflight":
        out = preflight()
    else:
        out = run(args.owner_approved)
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out.get("ok") else 3


if __name__ == "__main__":
    raise SystemExit(main())
