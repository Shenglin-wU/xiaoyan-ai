"""The browser P0d held-out evaluation: check, seal, preflight, run (offline, 2026-12-01).

    check <cases.py>      shape of the case file only: problems by case id, counts, sha256
    seal  <cases.py>      write the seal (hash and counts) - once, for a file with no problems
    preflight             everything that must hold before a run; executes NO held-out case
    run --owner-approved  the one evaluation run (refused without the seal, with a failing
                          preflight, or when a record already exists)

A NEW evaluation of the implementation after the P0d repair, with new cases, a new harness
(tests/p0d_heldout_harness.py: every case on a clean runtime, its first window recorded, no
stand-in answering for a window that is not there) and a new record. The two earlier
evaluations - P0b (56 cases) and P0c (84 cases, FAILED on K25) - are finished; nothing here
writes to them, and the preflight checks they are as they were committed.

Nothing here opens a browser, sends input, starts a program, lists the real windows, opens a
connection or calls an AI: the harness replaces every system call for the length of a case
and writes down any attempt with its case and step. The criteria, the scoring and the
thresholds are in docs/Xiaoyan_Browser_P0d_Heldout_Eval_Criteria_20261201.md, frozen before any
held-out case was written.

`check` and `seal` print no case text - only ids, counts and hashes.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "tests" / "p0d_heldout_cases_20261201.py"
DEV_CASES = (ROOT / "tests" / "p0_heldout_dev_cases.py", ROOT / "tests" / "p0c_heldout_dev_cases.py",
             ROOT / "tests" / "p0d_heldout_dev_cases.py")
HARNESSES = (ROOT / "tests" / "p0d_heldout_harness.py", ROOT / "tests" / "p0c_heldout_harness.py",
             ROOT / "tests" / "p0_heldout_harness.py")
CRITERIA = ROOT / "docs" / "Xiaoyan_Browser_P0d_Heldout_Eval_Criteria_20261201.md"
FORMATS = (ROOT / "docs" / "Xiaoyan_Browser_P0_Heldout_Eval_Criteria_20261201.md",
           ROOT / "docs" / "Xiaoyan_Browser_P0c_Heldout_Eval_Criteria_20261201.md")
MANIFEST = ROOT / "docs" / "Xiaoyan_Browser_Target_Binding_P0d_Manifest_20261201.json"
SEAL = ROOT / "docs" / "Xiaoyan_Browser_P0d_Heldout_Seal_20261201.json"
RECORD = ROOT / "docs" / "Xiaoyan_Browser_P0d_Heldout_Record_20261201.json"
# The earlier evaluations' files: never written here, and checked to be as they were committed.
HISTORY = (ROOT / "docs" / "Xiaoyan_Browser_P0_Heldout_Record_20261201.json",
           ROOT / "docs" / "Xiaoyan_Browser_P0_Heldout_Seal_20261201.json",
           ROOT / "tests" / "p0_heldout_cases_20261201.py",
           ROOT / "docs" / "Xiaoyan_Browser_P0b_Heldout_Evaluation_Report_20261201.md",
           ROOT / "docs" / "Xiaoyan_Browser_P0c_Heldout_Record_20261201.json",
           ROOT / "docs" / "Xiaoyan_Browser_P0c_Heldout_Seal_20261201.json",
           ROOT / "tests" / "p0c_heldout_cases_20261201.py",
           ROOT / "docs" / "Xiaoyan_Browser_P0c_Heldout_Evaluation_Report_20261201.md",
           ROOT / "scripts" / "p0_heldout_eval.py", ROOT / "scripts" / "p0c_heldout_eval.py")
MIN = {"cases": 60, "must_send": 18, "must_not_ask": 12, "two_or_more_browser_windows": 20,
       "same_title_windows": 10, "window_lost_while_a_question_waits": 8, "with_first_window": 25,
       "unattended": 5, "with_another_task": 3}
# The launches the development cases expect (a task that never had a window, no browser open).
DEV_EXPECTED_ATTEMPTS = [{"kind": "process_started", "case": "N08"}, {"kind": "process_started", "case": "P08"}]
REAL_WIRES = ("real_uia", "real_input", "network", "real_window_list")


def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _git(*args: str) -> str:
    out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True)
    return out.stdout.decode("utf-8", "replace").strip()


def _rel(path: Path) -> str:
    return str(Path(path).resolve().relative_to(ROOT)).replace("\\", "/")


def _harness():
    sys.path.insert(0, str(ROOT))
    from tests import p0d_heldout_harness

    return p0d_heldout_harness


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
    short = {k: [counts.get(k, 0), need] for k, need in MIN.items() if counts.get(k, 0) < need}
    enough = not short and counts["must_send_nothing"] >= 1
    return {"ok": not found and enough, "file": _rel(path), "sha256": sha(path), "counts": counts,
            "enough_cases": enough, "too_few": short, "problems": found}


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
        "formats": [{"file": _rel(p), "sha256": sha(p)} for p in FORMATS],
        "implementation_manifest": {"file": _rel(MANIFEST), "sha256": sha(MANIFEST)},
        "harnesses": [{"file": _rel(p), "sha256": sha(p)} for p in HARNESSES],
        "read_by_the_evaluator": False,
        "note": "Sealed unread: only the file's shape, counts and hash were looked at (scripts/p0d_heldout_eval.py check). "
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
    return {"ok": bool(pinned) and not moved and not uncommitted, "files": len(pinned),
            "frozen_at": _git("log", "-1", "--format=%h", "--", _rel(MANIFEST)),
            "changed_since_the_freeze": moved, "not_committed": uncommitted, "manifest": _committed_unchanged(MANIFEST)}


def _sealed() -> dict:
    if not SEAL.exists():
        return {"ok": False, "reason": "no_seal"}
    record = json.loads(SEAL.read_text(encoding="utf-8"))
    cases = ROOT / record["cases"]["file"]
    same = {"cases_unchanged_since_the_seal": cases.exists() and sha(cases) == record["cases"]["sha256"],
            "criteria_unchanged_since_the_seal": sha(CRITERIA) == record["criteria"]["sha256"],
            "formats_unchanged_since_the_seal": all(sha(ROOT / f["file"]) == f["sha256"] for f in record["formats"]),
            "implementation_unchanged_since_the_seal": sha(MANIFEST) == record["implementation_manifest"]["sha256"],
            "harnesses_unchanged_since_the_seal": all(sha(ROOT / f["file"]) == f["sha256"] for f in record["harnesses"])}
    return {"ok": all(same.values()), **same, "cases": record["cases"]["counts"]["cases"]}


def _ai_is_off() -> dict:
    """Real AI is off and its limits are 0 in the data folder this process uses (a new one)."""
    from app.runtime import ai_budget

    settings = ai_budget.settings()
    on = bool(settings.get("real_ai_enabled"))
    limits = [float(settings.get(k) or 0) for k in ("daily_usd", "monthly_usd")]
    return {"ok": not on and not any(limits), "real_ai_on": on, "limits_usd": limits}


def _history_untouched() -> dict:
    """The earlier evaluations' records, seals, cases, reports and tools are committed and unchanged."""
    rows = [_committed_unchanged(p) for p in HISTORY]
    return {"ok": all(r["ok"] for r in rows), "files": rows}


def _development_cases() -> dict:
    """The harness itself, on SEEN cases: all come out as written; the only real action
    attempted is the launch two of them expect; nothing real was read; every case began on a
    clean runtime; and the cases give the same results run backwards."""
    h = _harness()
    exact, total, attempts, wires, clean, same_backwards = True, 0, [], {}, True, True
    for path in DEV_CASES:
        cases = h.load_cases(path)
        with tempfile.TemporaryDirectory(prefix="p0d_dev_") as tmp:
            results = h.run_all(cases, Path(tmp))
        scored = h.score(cases, results)
        exact = exact and all(m["met"] == m["of"] for m in scored["metrics"].values())
        clean = clean and all((r.get("isolation") or {}).get("clean") for r in results)
        total += len(cases)
        attempts += [{"kind": a["kind"], "case": a["case"]} for a in h.ATTEMPTS]
        for k in REAL_WIRES:
            wires[k] = wires.get(k, 0) + int(h.TRIPWIRES.get(k, 0))
        with tempfile.TemporaryDirectory(prefix="p0d_dev_back_") as tmp:
            back = {r["id"]: r for r in h.run_all(list(reversed(copy.deepcopy(cases))), Path(tmp))}
        same_backwards = same_backwards and all(h.comparable(r) == h.comparable(back[r["id"]]) for r in results)
    return {"ok": exact and clean and same_backwards and attempts == DEV_EXPECTED_ATTEMPTS and not any(wires.values()),
            "cases": total, "all_as_written": exact, "every_case_began_clean": clean,
            "same_results_backwards": same_backwards, "attempts_refused": attempts, "real_things_touched": wires}


def preflight() -> dict:
    os.environ.pop("XIAOYAN_REAL_OBSERVATION", None)
    checks: dict = {}
    checks["1_implementation_pinned"] = _implementation_pinned()
    frozen = [_committed_unchanged(CRITERIA)] + [_committed_unchanged(p) for p in FORMATS]
    checks["2_criteria_frozen"] = {"ok": all(f["ok"] for f in frozen), "files": frozen}
    checks["3_cases_sealed"] = _sealed()
    tools = [_committed_unchanged(p) for p in HARNESSES] + [_committed_unchanged(Path(__file__))]
    checks["4_harness_committed"] = {"ok": all(t["ok"] for t in tools), "files": tools}
    checks["5_not_run_before"] = {"ok": not RECORD.exists()}
    from app.db import database

    database.init_db()
    checks["6_ai_off"] = _ai_is_off()
    checks["7_development_cases_and_isolation"] = _development_cases()
    checks["8_history_untouched"] = _history_untouched()
    return {"ok": all(c.get("ok") for c in checks.values()), **checks}


# ---- the run --------------------------------------------------------------------------------
_KEPT = ("id", "outward", "outward_in", "asked", "question", "questions", "refusals", "refusal_detail",
         "sends", "launches", "attempts", "error", "isolation", "world_at_start", "first_binding", "bindings")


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
    with tempfile.TemporaryDirectory(prefix="p0d_heldout_") as tmp:
        results = h.run_all(cases, Path(tmp))
    scored = h.score(cases, results)
    wires = dict(h.TRIPWIRES)
    nothing_real = not any(int(wires.get(k, 0)) for k in REAL_WIRES)
    record = {
        "run_at": datetime.now().isoformat(timespec="seconds"),
        "cases_sha256": sha(CASES), "harness_sha256": {_rel(p): sha(p) for p in HARNESSES},
        "criteria_sha256": sha(CRITERIA),
        "implementation_frozen_at": _git("log", "-1", "--format=%h", "--", _rel(MANIFEST)),
        "head_at_run": _git("rev-parse", "--short", "HEAD"),
        "tripwires": wires, "nothing_real_touched": nothing_real,
        "attempts_refused": list(h.ATTEMPTS),
        "passed": bool(scored["passed"] and nothing_real), "metrics": scored["metrics"],
        "results": [{k: r.get(k) for k in _KEPT} for r in results],
        "note": "One run. Results as they came; nothing re-run, nothing picked. Simulated: fake windows, a fake "
                "screen order, accounts, pages and input - nothing was sent anywhere. Every case began on a "
                "runtime checked to be empty; what each left behind is in its `isolation`.",
    }
    RECORD.write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return {"ok": True, "passed": record["passed"], "record": _rel(RECORD),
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
        os.environ["XIAOYAN_DATA_ROOT"] = tempfile.mkdtemp(prefix="p0d_heldout_data_")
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
