"""Read a finished Phase 2 round again with the corrected judges - READ ONLY.

  python scripts/acceptance/p2_rejudge.py runtime/acceptance_round5_20261209

Nothing is started and nothing in the round's folder is written: the original record.json
stays exactly what the run wrote (its SHA-256 is printed so that can be checked later). What
the kept files can show is judged again; what they cannot show is said to be not recorded -
never filled in. The answer is printed as JSON.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from scripts.acceptance import common, p2  # noqa: E402

HARNESS_FALSE_FAILURE = "HARNESS_FALSE_FAILURE"
NOT_RECORDED = "NOT_RECORDED"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else ""


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _database(path: Path) -> dict:
    """The test backend's own database, opened read-only."""
    if not path.exists():
        return {"read": False}
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        requests = [{"request_id": r[0], "status": r[1], "created_at": r[2]} for r in con.execute(
            "select request_id, status, created_at from chat_request_records order by created_at")]
        messages = [{"id": r[0], "role": r[1], "text": r[2], "created_at": r[3]} for r in con.execute(
            "select id, role, substr(content, 1, 60), created_at from messages order by id")]
        notices = [{"id": r[0], "key": r[1], "status": r[2], "created_at": r[3]} for r in con.execute(
            "select id, notice_key, status, created_at from notifications order by id")]
    finally:
        con.close()
    return {"read": True, "requests": requests, "messages": messages, "notices": notices}


def rejudge(round_dir: Path) -> dict:
    p2_dir = round_dir / "p2"
    record_file = p2_dir / "record.json"
    rec = json.loads(record_file.read_text(encoding="utf-8"))
    out: dict = {
        "round": round_dir.name, "read_only": True,
        "original_records": {"round": {"file": str(round_dir / "record.json"), "sha256": _sha(round_dir / "record.json")},
                             "p2": {"file": str(record_file), "sha256": _sha(record_file)}},
        "original_verdicts": {k: v.get("pass") for k, v in rec.items()
                              if isinstance(v, dict) and "pass" in v and k[:1].isdigit()},
        "phase0_gate": rec.get("phase0_gate"), "phase0_live_acceptance": rec.get("phase0_live_acceptance"),
    }
    db = _database(p2_dir / "backend_data" / "db" / "xiaoyan.db")

    # ---- 3c: one event, written to two log outputs --------------------------------------
    c3c = rec.get("3c_damaged_record_not_resent_and_traceable") or {}
    sources = {"orb.out.txt": _text(p2_dir / "orb.out.txt")}
    for f in sorted((p2_dir / "orb_data" / "logs").glob("*.log*")):
        sources["orb_data/logs/" + f.name] = _text(f)
    found = p2.journal_warnings(sources)
    damaged_id = "acc-damaged"
    user_messages = [m for m in db.get("messages", []) if m["role"] == "user"]
    resent = {
        "requests_the_backend_ever_received": len(db.get("requests", [])) if db.get("read") else None,
        "user_messages_ever_saved": len(user_messages) if db.get("read") else None,
        "fixed_test_messages_sent_in_the_run": sorted({m["text"] for m in user_messages}),
        "damaged_request_id_reached_the_backend": (any(damaged_id in r["request_id"] for r in db.get("requests", []))
                                                   or damaged_id in _text(p2_dir / "backend.out.txt")),
        "model_calls_in_the_whole_run": len([x for x in _text(p2_dir / "model_calls.txt").splitlines() if x.strip()]),
        "model_calls_added_during_the_check": c3c.get("model_calls_added"),
        "messages_added_during_the_check": c3c.get("messages_added"),
        "notices_ever_stored": len(db.get("notices", [])) if db.get("read") else None,
        "notice_keys_all_different": (len({n["key"] for n in db.get("notices", [])}) == len(db.get("notices", [])))
                                     if db.get("read") else None,
    }
    one_each = bool(found["per_file"]) and max(found["per_file"].values()) == 1
    others_held = (bool(c3c.get("set_aside")) and c3c.get("log_line_found") is True
                   and c3c.get("model_calls_added") == 0 and c3c.get("messages_added") == 0)
    out["3c"] = {
        "original_pass": c3c.get("pass"), "original_count": c3c.get("same_warning_times"),
        "warnings_by_log_output": found["per_source"], "warnings_per_file_most_in_one_output": found["per_file"],
        "events": found["events"],
        "every_event_is_one_event_in_two_outputs": bool(found["events"]) and all(
            len(e["written_to"]) == 2 for e in found["events"]) and one_each,
        "set_aside_files": sorted(f.name + f" ({f.stat().st_size} bytes)"
                                  for f in (p2_dir / "orb_data").glob("pending_requests.json*broken-*")),
        "nothing_was_sent_again": resent,
        "with_the_corrected_count": "the check's own conditions hold" if (one_each and others_held)
                                    else "the check's conditions do NOT all hold",
        "label": HARNESS_FALSE_FAILURE if (c3c.get("pass") is False and one_each and others_held) else "as_recorded",
    }

    # ---- 9: writing goes on / the fallback file ------------------------------------------
    c9 = rec.get("9_log_keeps_writing_after_failed_rollover") or {}
    logs = p2_dir / "backend_data" / "logs"
    lines_now = p2._log_lines(logs)
    total_now = sum(v for v in lines_now.values() if isinstance(v, int))
    sent = 8 * p2.BURST_LINES                       # six bursts while held, two after
    verdict = p2.judge_log_rollover({
        "limit_bytes": 64_000, "held_file": "app.log", "while_held": c9.get("while_held") or {},
        # How many lines were there WHILE the file was held was not counted in that run.
        "lines_while_held": {}, "lines_sent_while_held": 0, "handler_while_held": {},
        "after_release": c9.get("after_release") or {}, "lines_after_release": lines_now,
        "line_found_after_release": bool(total_now)})
    out["9"] = {
        "original_pass": c9.get("pass"),
        "rollover_failed_while_held": verdict["basic_writing_goes_on"]["held_file_grew_past_the_limit"],
        "held_file_bytes_against_limit": [(c9.get("while_held") or {}).get("app.log"), 64_000],
        "rollover_backup_missing_while_held": "app.log.1" not in (c9.get("while_held") or {}),
        "test_lines_sent_in_the_check": sent, "test_lines_in_the_kept_log_files": lines_now,
        "no_line_lost_overall": total_now == sent,
        "lines_while_held": NOT_RECORDED + " (counted only after the run, from the kept files)",
        "handler_failure_count": NOT_RECORDED,
        "fallback_to_own_file": verdict["fallback_to_own_file"],
        "basic_writing_goes_on": "supported by the kept evidence" if (
            verdict["basic_writing_goes_on"]["held_file_grew_past_the_limit"] and total_now == sent)
            else "NOT supported by the kept evidence",
    }

    # ---- 5 / 6 / 8: where the evidence came from -----------------------------------------
    job_keys = [n["key"] for n in db.get("notices", [])]
    out["5_6_8"] = {
        "what_the_ball_showed": {
            "evidence_kind": NOT_RECORDED,
            "why": "the run's record kept that a message was shown and its words, not whether the words "
                   "were read back from the drawn widgets; the test ball is gone, so it cannot be asked now",
            "5_shown": (rec.get("5_told_after_restart_not_run_again") or {}).get("shown"),
            "8_shown_words": {k: (v or {}).get("shown") for k, v in
                              (rec.get("8_output_missing_or_changed") or {}).items() if isinstance(v, dict)}},
        "from_the_database_now": {
            "source": p2.DATABASE, "notices": db.get("notices"),
            "one_notice_per_job": len(job_keys) == len(set(job_keys)) if db.get("read") else None,
            "assistant_messages_naming_job_A": len([m for m in db.get("messages", [])
                                                    if m["role"] == "assistant" and "驗收測試工作 A" in m["text"]])
                                               if db.get("read") else None},
        "from_the_work_log": {"source": p2.WORK_LOG,
                              "runs": [x for x in _text(p2_dir / "work_runs.txt").splitlines() if x.strip()]},
    }
    out["original_records_after_reading"] = {"round": _sha(round_dir / "record.json"), "p2": _sha(record_file)}
    out["original_records_unchanged"] = (
        out["original_records_after_reading"]["round"] == out["original_records"]["round"]["sha256"]
        and out["original_records_after_reading"]["p2"] == out["original_records"]["p2"]["sha256"])
    return out


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: p2_rejudge.py <round folder>")
    round_dir = (common.ROOT / sys.argv[1]).resolve() if not Path(sys.argv[1]).is_absolute() else Path(sys.argv[1])
    if not (round_dir / "p2" / "record.json").exists():
        raise SystemExit(f"refused: {round_dir} holds no finished Phase 2 record")
    print(json.dumps(rejudge(round_dir), ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
