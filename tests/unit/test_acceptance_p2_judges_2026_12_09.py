"""Three judges of the Phase 2 acceptance scripts, corrected after round 5 (2026-12-09).

Round 5 ran all nine checks once. Reading its record showed three faults of the SCRIPTS:
  3c  one log event is written to the ball's console output and to its log file; the two
      were read as one text and one warning was counted as two (a false failure);
  9   the pass condition was met by a backup name (app.log.2), so it did not tell 「writing
      went on after a failed rollover」 from 「the fallback file of its own was started」;
  5 / 6 / 8  the record did not say where each piece of evidence came from.

Offline: no ball, no backend, no browser, no network. The log check is rehearsed against the
product's real log handler on real files in a temporary folder."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.acceptance import common, p2, p2_backend, p2_rejudge  # noqa: E402

CONSOLE = ("10:34:59 WARNING app.orb.request_journal: request journal pending_requests.json unreadable (JSONDecodeError), set aside\n"
           "10:34:59 WARNING app.orb.request_journal: request journal pending_requests.json.bak unreadable (JSONDecodeError), set aside\n")
LOGFILE = ("2026-12-09 10:34:59 WARNING app.orb.request_journal: request journal pending_requests.json unreadable (JSONDecodeError), set aside\n"
           "2026-12-09 10:34:59 WARNING app.orb.request_journal: request journal pending_requests.json.bak unreadable (JSONDecodeError), set aside\n")
LATER = "10:35:15 WARNING app.orb.request_journal: request journal pending_requests.json unreadable (JSONDecodeError), set aside\n"


# ---- 3c: one event in two log outputs is one event ---------------------------------------

def test_round_5s_lines_are_one_warning_per_file():
    found = p2.journal_warnings({"orb.out.txt": CONSOLE, "orb_data/logs/app.log": LOGFILE})
    assert found["per_file"] == {"pending_requests.json": 1, "pending_requests.json.bak": 1}
    assert found["per_source"]["orb.out.txt"] == found["per_source"]["orb_data/logs/app.log"]
    assert [e["written_to"] for e in found["events"]] == [["orb.out.txt", "orb_data/logs/app.log"]] * 2
    assert p2.warnings_per_file(CONSOLE + LOGFILE)["pending_requests.json"] == 2      # what round 5 counted


def test_a_warning_that_comes_back_at_a_later_poll_is_still_two():
    found = p2.journal_warnings({"orb.out.txt": CONSOLE + LATER, "orb_data/logs/app.log": LOGFILE + "2026-12-09 " + LATER})
    assert found["per_file"]["pending_requests.json"] == 2
    assert len([e for e in found["events"] if e["file"] == "pending_requests.json"]) == 2


def test_a_repeat_seen_in_only_one_output_is_still_counted():
    found = p2.journal_warnings({"orb.out.txt": CONSOLE, "orb_data/logs/app.log": LOGFILE + "2026-12-09 " + LATER})
    assert found["per_file"]["pending_requests.json"] == 2


def test_no_warning_at_all_is_no_count():
    assert p2.journal_warnings({"orb.out.txt": "nothing here"})["per_file"] == {}
    assert p2.journal_warnings({})["events"] == []


def _c3c(monkeypatch, tmp_path, console, logfile):
    run = tmp_path / "p2"
    (run / "orb_data" / "logs").mkdir(parents=True)
    monkeypatch.setattr(p2, "P2_DIR", run)
    monkeypatch.setattr(common, "stop_ours", lambda folder, name: "stopped 2 process(es)")
    monkeypatch.setattr(p2.time, "sleep", lambda s: None)
    monkeypatch.setattr(p2, "_model_calls", lambda: ["a", "b"])
    monkeypatch.setattr(p2, "_state", lambda: {"messages": [1, 2, 3]})

    def start_orb():                       # the ball starts, sets the damaged files aside and says so
        (run / "orb_data" / "pending_requests.json").rename(
            run / "orb_data" / "pending_requests.json.broken-1-aaaa")
        (run / "orb.out.txt").write_text(console, encoding="utf-8")
        (run / "orb_data" / "logs" / "app.log").write_text(logfile, encoding="utf-8")
        return True
    monkeypatch.setattr(p2, "start_orb", start_orb)
    rec: dict = {}
    p2.c3c_damaged_journal_is_not_resent(rec)
    return rec["3c_damaged_record_not_resent_and_traceable"]


def test_the_check_passes_on_what_round_5_really_showed(monkeypatch, tmp_path):
    out = _c3c(monkeypatch, tmp_path, CONSOLE, LOGFILE)
    assert out["pass"] is True
    assert out["same_warning_times"] == {"pending_requests.json": 1, "pending_requests.json.bak": 1}
    assert set(out["warnings_by_log_output"]) == {"orb.out.txt", "orb_data/logs/app.log"}
    assert out["model_calls_added"] == 0 and out["messages_added"] == 0
    assert out["evidence"]["messages_added"] == p2.DATABASE and out["evidence"]["warnings"] == p2.LOG_FILE


def test_the_check_still_fails_when_the_warning_really_repeats(monkeypatch, tmp_path):
    out = _c3c(monkeypatch, tmp_path, CONSOLE + LATER, LOGFILE + "2026-12-09 " + LATER)
    assert out["pass"] is False and out["same_warning_times"]["pending_requests.json"] == 2


def test_the_check_still_fails_when_something_was_sent_again(monkeypatch, tmp_path):
    calls = iter([["a", "b"], ["a", "b", "c"], ["a", "b", "c"]])
    out_dir = tmp_path
    out = None
    monkeypatch.setattr(p2, "_model_calls", lambda: next(calls, ["a", "b", "c"]))
    run = out_dir / "p2"
    (run / "orb_data" / "logs").mkdir(parents=True)
    monkeypatch.setattr(p2, "P2_DIR", run)
    monkeypatch.setattr(common, "stop_ours", lambda folder, name: "stopped")
    monkeypatch.setattr(p2.time, "sleep", lambda s: None)
    monkeypatch.setattr(p2, "_state", lambda: {"messages": [1]})

    def start_orb():
        (run / "orb_data" / "pending_requests.json.broken-1-aaaa").write_text("x", encoding="utf-8")
        (run / "orb.out.txt").write_text(CONSOLE, encoding="utf-8")
        return True
    monkeypatch.setattr(p2, "start_orb", start_orb)
    rec: dict = {}
    p2.c3c_damaged_journal_is_not_resent(rec)
    out = rec["3c_damaged_record_not_resent_and_traceable"]
    assert out["pass"] is False and out["model_calls_added"] == 1


# ---- 9: writing goes on / the fallback file really started ----------------------------

def _round5_like(**change):
    e = {"limit_bytes": 64_000, "held_file": "app.log",
         "while_held": {"app.log": 462_525, "app.log.2": 63_955, "app.log.3": 63_942},
         "lines_while_held": {"app.log": 2400, "app.log.2": 0, "app.log.3": 0},
         "handler_while_held": {"rollover_failures": 1}, "lines_sent_while_held": 2400,
         "after_release": {"app.log": 610_525, "app.log.2": 63_955, "app.log.3": 63_942},
         "lines_after_release": {"app.log": 3200, "app.log.2": 0, "app.log.3": 0},
         "line_found_after_release": True}
    e.update(change)
    return e


def test_writing_went_on_and_the_fallback_was_not_tested():
    v = p2.judge_log_rollover(_round5_like())
    assert v["pass"] is True and v["basic_writing_goes_on"]["pass"] is True
    assert v["fallback_to_own_file"]["status"] == "NOT_TESTED"       # never a pass
    assert v["fallback_to_own_file"]["own_files"] == []


def test_a_backup_name_is_not_the_fallback_file():
    for name in ("app.log.1", "app.log.2", "app.log.3", "app.log"):
        assert not p2._OWN_LOG_FILE_RE.match(name)
    assert p2._OWN_LOG_FILE_RE.match("app.38852.log")


def test_the_fallback_counts_only_when_its_file_holds_the_lines():
    started = p2.judge_log_rollover(_round5_like(
        after_release={"app.log": 300_000, "app.38852.log": 90_000},
        lines_after_release={"app.log": 1900, "app.38852.log": 1300}))
    assert started["fallback_to_own_file"]["status"] == "started"
    assert started["fallback_to_own_file"]["own_files"] == ["app.38852.log"]
    empty = p2.judge_log_rollover(_round5_like(
        after_release={"app.log": 300_000, "app.38852.log": 0},
        lines_after_release={"app.log": 3200, "app.38852.log": 0}))
    assert empty["fallback_to_own_file"]["status"] == "file_made_but_no_line_in_it"


@pytest.mark.parametrize("change, why", [
    ({"while_held": {"app.log": 60_000, "app.log.1": 64_000}}, "the rollover worked: nothing was tested"),
    ({"lines_while_held": {"app.log": 2399}}, "a line was lost"),
    ({"handler_while_held": {"rollover_failures": 0}}, "the handler saw no failure"),
    ({"line_found_after_release": False}, "nothing was written after the file was let go"),
    ({"lines_sent_while_held": 0}, "nothing is known of what was sent"),
])
def test_the_basic_part_fails_when_its_evidence_is_missing(change, why):
    v = p2.judge_log_rollover(_round5_like(**change))
    assert v["pass"] is False, why


def test_the_log_check_against_the_products_real_handler(monkeypatch, tmp_path):
    """Check 9 itself, with the real SafeRotatingFileHandler writing real files: the file is
    held as another program would hold it, the rollover fails, every line is kept."""
    from app.logging_setup import SafeRotatingFileHandler

    run = tmp_path / "p2"
    logs = run / "backend_data" / "logs"
    logs.mkdir(parents=True)
    handler = SafeRotatingFileHandler(logs / "app.log", maxBytes=64_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    lg = logging.getLogger("acceptance-rehearsal")
    lg.setLevel(logging.INFO)
    lg.propagate = False
    lg.addHandler(handler)
    lg.info("the server started")                      # the file exists before it is held
    monkeypatch.setattr(p2, "P2_DIR", run)

    def post(url, body=None, timeout=15.0):
        for i in range(p2.BURST_LINES):
            lg.info("acceptance log line %05d %s", i, "x" * 120)
        return {"ok": True}

    def state():
        return {"log_handler": {"found": True, "rollover_failures": handler.rollover_failures,
                                "writes_to": Path(handler.baseFilename).name, "limit_bytes": 64_000}}
    monkeypatch.setattr(p2, "_post", post)
    monkeypatch.setattr(p2, "_state", state)
    rec: dict = {}
    try:
        p2.c9_log_rollover(rec)
    finally:
        lg.removeHandler(handler)
        handler.close()
    out = rec["9_log_keeps_writing_after_failed_rollover"]
    basic = out["basic_writing_goes_on"]
    if sys.platform != "win32":
        pytest.skip("a held file blocks the rename only on Windows")
    assert basic["rollover_failed_while_held"] is True and basic["handler_counted_failures"] >= 1
    assert basic["lines_found_while_held"] == 6 * p2.BURST_LINES and basic["no_line_lost_while_held"]
    assert out["pass"] is True
    assert out["fallback_to_own_file"]["status"] == "NOT_TESTED"     # seconds, not the retry wait
    assert out["evidence"]["sizes_and_lines"] == p2.LOG_FILE


def test_the_products_fallback_file_is_recognised_when_it_really_starts(monkeypatch, tmp_path):
    """The other branch, offline: after the retry wait and past three times the limit the real
    handler moves to <name>.<pid>.log - and the judge then says 「started」, not NOT_TESTED."""
    if sys.platform != "win32":
        pytest.skip("a held file blocks the rename only on Windows")
    from app.logging_setup import SafeRotatingFileHandler

    logs = tmp_path / "logs"
    logs.mkdir()
    handler = SafeRotatingFileHandler(logs / "app.log", maxBytes=64_000, backupCount=3, encoding="utf-8")
    monkeypatch.setattr(handler, "RETRY_S", 0.0)       # the wait, without waiting
    lg = logging.getLogger("acceptance-fallback")
    lg.setLevel(logging.INFO)
    lg.propagate = False
    lg.addHandler(handler)
    lg.info("the server started")
    held = open(logs / "app.log", "rb")
    try:
        for i in range(6 * p2.BURST_LINES):
            lg.info("acceptance log line %05d %s", i, "x" * 120)
    finally:
        held.close()
        lg.removeHandler(handler)
        handler.close()
    sizes = {p.name: p.stat().st_size for p in logs.glob("*.log*")}
    lines = p2._log_lines(logs)
    v = p2.judge_log_rollover(_round5_like(after_release=sizes, lines_after_release=lines))
    assert v["fallback_to_own_file"]["status"] == "started", sizes
    assert sum(lines.values()) == 6 * p2.BURST_LINES                  # none lost on the way over


def test_the_backend_says_what_its_log_handler_did():
    state = p2_backend._log_handler_state()
    assert "found" in state
    json.dumps(state)


# ---- 5 / 6 / 8: where the evidence comes from ------------------------------------------

def test_what_the_ball_showed_is_named_by_its_evidence():
    drawn = {"text": "背景的工作做好了", "evidence": "widget"}
    asked = {"text": "背景的工作做好了", "evidence": "arguments"}
    assert p2.shown_evidence([drawn]) == "ui_widget"
    assert p2.shown_evidence([drawn, asked]) == "ui_arguments_only"
    assert p2.shown_evidence([]) == "ui_nothing_drawn"
    assert len({p2.UI_WIDGET, p2.UI_ARGUMENTS, p2.UI_NOTHING, p2.DATABASE, p2.JOB_RECORD, p2.WORK_LOG,
                p2.LOG_FILE, p2.PROCESS_TABLE}) == 8


def _c8(monkeypatch, tmp_path, evidence):
    run = tmp_path / "p2"
    (run / "outputs").mkdir(parents=True)
    for label in ("B", "C"):
        (run / "outputs" / f"驗收成品_{label}.txt").write_text("驗收測試成品 " + "內容" * 50, encoding="utf-8")
    monkeypatch.setattr(p2, "P2_DIR", run)
    monkeypatch.setattr(p2, "_post", lambda url, body=None, timeout=15.0: {"ok": True})
    monkeypatch.setattr(p2, "_wait", lambda pred, timeout, every=0.5: pred())
    monkeypatch.setattr(p2, "_backend_pid_alive", lambda: False)
    monkeypatch.setattr(p2, "start_backend", lambda: True)
    words = {"B": "背景的工作做好了，但現在找不到「驗收成品_B.txt」。我沒有重新做",
             "C": "背景的工作做好了，但「驗收成品_C.txt」跟做好時不一樣了。我沒有重新做"}
    monkeypatch.setattr(p2, "_shown", lambda text, include_history=False: [
        {"text": words[text[-1]], "evidence": evidence}])
    rec: dict = {}
    p2.c8_output_problems(rec)
    return rec["8_output_missing_or_changed"]


def test_the_file_check_says_its_evidence_and_passes_on_the_drawn_words(monkeypatch, tmp_path):
    out = _c8(monkeypatch, tmp_path, "widget")
    assert out["pass"] is True
    assert out["deleted"]["evidence"] == out["same_size_changed"]["evidence"] == "ui_widget"


def test_words_that_were_only_asked_for_do_not_pass_the_file_check(monkeypatch, tmp_path):
    out = _c8(monkeypatch, tmp_path, "arguments")
    assert out["pass"] is False and out["deleted"]["warned"] is True
    assert out["deleted"]["evidence"] == "ui_arguments_only"


def test_every_check_from_4_to_9_writes_where_its_evidence_came_from():
    source = Path(p2.__file__).read_text(encoding="utf-8")
    for key in ("4_stopped_after_finish_before_telling", "5_told_after_restart_not_run_again",
                "6_not_shown_twice", "7_not_read_until_owner_opens", "9_log_keeps_writing_after_failed_rollover",
                "3c_damaged_record_not_resent_and_traceable"):
        block = source[source.index(f'rec["{key}"] = {{'):]
        block = block[:block.index("\n\n")]
        assert '"evidence"' in block, key
    assert "on_screen(shown or [])" in source                      # check 5 needs the drawn words


# ---- reading a finished round again changes nothing in it ------------------------------

def _kept_round(tmp_path):
    rnd = tmp_path / "acceptance_round7_20261209"
    run = rnd / "p2"
    (run / "orb_data" / "logs").mkdir(parents=True)
    (run / "backend_data" / "logs").mkdir(parents=True)
    (run / "orb.out.txt").write_text(CONSOLE, encoding="utf-8")
    (run / "orb_data" / "logs" / "app.log").write_text(LOGFILE, encoding="utf-8")
    (run / "orb_data" / "pending_requests.json.broken-1-aaaa").write_text("x" * 61, encoding="utf-8")
    (run / "backend_data" / "logs" / "app.log").write_text("acceptance log line\n" * 3200, encoding="utf-8")
    (run / "model_calls.txt").write_text("one\ntwo\n", encoding="utf-8")
    record = {"phase0_gate": "WARNING_recorded_not_blocking", "phase0_live_acceptance": "NOT_DONE",
              "3c_damaged_record_not_resent_and_traceable": {
                  "pass": False, "set_aside": ["pending_requests.json.broken-1-aaaa"], "log_line_found": True,
                  "same_warning_times": {"pending_requests.json": 2, "pending_requests.json.bak": 2},
                  "model_calls_added": 0, "messages_added": 0},
              "9_log_keeps_writing_after_failed_rollover": {
                  "pass": True, "while_held": {"app.log": 462_525, "app.log.2": 63_955},
                  "after_release": {"app.log": 610_525, "app.log.2": 63_955}},
              "5_told_after_restart_not_run_again": {"pass": True, "shown": True},
              "8_output_missing_or_changed": {"pass": True, "deleted": {"warned": True, "shown": "找不到"}}}
    (run / "record.json").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    (rnd / "record.json").write_text("{}", encoding="utf-8")
    return rnd


def test_reading_a_round_again_keeps_its_verdicts_and_its_files(tmp_path):
    rnd = _kept_round(tmp_path)
    before = {p: p.read_bytes() for p in rnd.rglob("*") if p.is_file()}
    out = p2_rejudge.rejudge(rnd)
    assert {p: p.read_bytes() for p in rnd.rglob("*") if p.is_file()} == before     # nothing written
    assert out["original_records_unchanged"] is True
    assert out["original_verdicts"]["3c_damaged_record_not_resent_and_traceable"] is False   # still FAIL
    assert out["3c"]["label"] == "HARNESS_FALSE_FAILURE"
    assert out["3c"]["warnings_per_file_most_in_one_output"] == {"pending_requests.json": 1,
                                                                 "pending_requests.json.bak": 1}
    assert out["9"]["fallback_to_own_file"]["status"] == "NOT_TESTED"
    assert out["9"]["lines_while_held"].startswith("NOT_RECORDED")
    assert out["5_6_8"]["what_the_ball_showed"]["evidence_kind"] == "NOT_RECORDED"   # never filled in
    assert out["phase0_live_acceptance"] == "NOT_DONE"


def test_a_real_repeat_is_not_relabelled_as_a_harness_fault(tmp_path):
    rnd = _kept_round(tmp_path)
    (rnd / "p2" / "orb.out.txt").write_text(CONSOLE + LATER, encoding="utf-8")
    assert p2_rejudge.rejudge(rnd)["3c"]["label"] == "as_recorded"


def test_a_resend_is_not_relabelled_as_a_harness_fault(tmp_path):
    rnd = _kept_round(tmp_path)
    record = json.loads((rnd / "p2" / "record.json").read_text(encoding="utf-8"))
    record["3c_damaged_record_not_resent_and_traceable"]["model_calls_added"] = 1
    (rnd / "p2" / "record.json").write_text(json.dumps(record), encoding="utf-8")
    assert p2_rejudge.rejudge(rnd)["3c"]["label"] == "as_recorded"
