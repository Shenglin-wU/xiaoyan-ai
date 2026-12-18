"""Phase 2 acceptance driver (2026-12-07): the test backend + the test ball, nine checks.

  python scripts/acceptance/p2.py check   # environment only: starts nothing
  python scripts/acceptance/p2.py run     # the live run (needs the owner's go-ahead)
  python scripts/acceptance/p2.py stop    # stop this run's test processes (only those)

Only the processes this run started are ever stopped, and only while their command line
still names this run's folder. The installed 小言 (8800 / 8806) is looked at, never touched.
Each check runs once; nothing is retried and nothing is changed between checks.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import re
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from scripts.acceptance import common  # noqa: E402
from scripts.acceptance import phase0_gate  # noqa: E402

P2_DIR = common.RUN_DIR / "p2"
BACKEND = f"http://127.0.0.1:{common.BACKEND_PORT}"
ORB = f"http://127.0.0.1:{common.ORB_CONTROL_PORT}"


def _get(url: str, timeout: float = 5.0) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _post(url: str, body: dict | None = None, timeout: float = 15.0) -> dict:
    data = json.dumps(body or {}).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _wait(pred, timeout: float, every: float = 0.5):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = pred()
            if v:
                return v
        except Exception:  # noqa: BLE001
            pass
        time.sleep(every)
    return None


def _owner_xiaoyan() -> dict:
    from app.bootstrap import procs

    return {"server_8800_pid": procs.listening_pid(8800), "ball_8806_pid": procs.listening_pid(8806)}


def check() -> dict:
    out: dict = {"at": common.now()}
    out["run_folder"] = str(common.ensure_isolated(P2_DIR))
    out["ports_free"] = {p: common.port_free(p) for p in (common.BACKEND_PORT, common.PROXY_PORT, common.SITE_PORT,
                                                           common.ORB_INSTANCE_PORT, common.ORB_CONTROL_PORT)}
    out["owner_xiaoyan"] = _owner_xiaoyan()
    out["code"] = (subprocess.run(["git", "-C", str(common.ROOT), "log", "-1", "--format=%h %s"],
                                 capture_output=True, text=True, encoding="utf-8",
                                 errors="replace").stdout or "").strip()
    out["phase2_in_code"] = subprocess.run(["git", "-C", str(common.ROOT), "merge-base", "--is-ancestor",
                                            "3837eccc", "HEAD"]).returncode == 0
    out["leftover_test_processes"] = [n for n in ("backend", "orb") if common.still_ours(P2_DIR, n)]
    return out


# ---- processes -----------------------------------------------------------------------

def _start(name: str, script: str) -> int:
    log = open(P2_DIR / f"{name}.out.txt", "ab")
    p = subprocess.Popen([common.python_exe(), "-X", "utf8", str(HERE / script), "--run", str(P2_DIR)],
                         cwd=str(common.ROOT), stdout=log, stderr=subprocess.STDOUT,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    time.sleep(0.5)
    common.note_process(P2_DIR, name, p.pid)
    return p.pid


def start_backend() -> bool:
    _start("backend", "p2_backend.py")
    return bool(_wait(lambda: _get(BACKEND + "/healthz"), 60, 1.0))


def start_orb() -> bool:
    _start("orb", "p2_orb.py")
    return bool(_wait(lambda: _get(ORB + "/state").get("authed"), 60, 1.0))


def stop() -> dict:
    return {"orb": common.stop_ours(P2_DIR, "orb"), "backend": common.stop_ours(P2_DIR, "backend")}


def _backend_pid_alive() -> bool:
    return bool(common.still_ours(P2_DIR, "backend"))


# ---- reading what happened -------------------------------------------------------------

def _shown(text: str, *, include_history: bool = False) -> list[dict]:
    rows = _get(ORB + "/shown").get("shown") or []
    return [r for r in rows if text in r.get("text", "") and (include_history or not r.get("history"))]


def _state() -> dict:
    return _get(BACKEND + "/acceptance/state")


def _model_calls() -> list[str]:
    f = P2_DIR / "model_calls.txt"
    return f.read_text(encoding="utf-8").splitlines() if f.exists() else []


def _job_record(label: str) -> dict:
    f = P2_DIR / "backend_data" / "experience" / "background_jobs.json"
    rows = json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
    return next((r for r in rows if label in str(r.get("title") or "")), {})


def _line(down: bool) -> None:
    flag = P2_DIR / "line_down.flag"
    if down:
        flag.write_text(common.now(), encoding="utf-8")
    elif flag.exists():
        flag.unlink()


# ---- the checks --------------------------------------------------------------------------

_CLOCK_RE = re.compile(r"(上午|下午|早上|中午|晚上|凌晨)?\s*(\d{1,2})\s*(?:[:：]\s*(\d{2})|點\s*(\d{1,2})?\s*分?)")


def tells_the_time(text: str, at: float, *, slack_min: int = 3) -> bool:
    """Does `text` answer 「現在幾點」 - a clock time within `slack_min` minutes of `at`?
    Judged on what the reply SAYS, not on one fixed character: round 1 required 「點」 and
    failed the right answer 「現在是 03:42。」."""
    import datetime as _dt

    now = _dt.datetime.fromtimestamp(at)
    for m in _CLOCK_RE.finditer(str(text or "")):
        period, hour, minute = m.group(1) or "", int(m.group(2)), m.group(3) or m.group(4) or "0"
        if not 0 <= hour <= 24 or not 0 <= int(minute) <= 59:
            continue
        hours = {hour % 24}
        if period in ("下午", "晚上") and hour < 12:
            hours = {hour + 12}
        elif not period and hour <= 12:
            hours = {hour % 12, hour % 12 + 12}
        for h in hours:
            said = now.replace(hour=h % 24, minute=int(minute), second=0, microsecond=0)
            if abs((said - now).total_seconds()) <= slack_min * 60:
                return True
    return False


WIDGET = "widget"            # p2_orb.WIDGET: the words were read back from what the ball drew


def on_screen(rows: list) -> bool:
    """Were these messages read back from the widgets the ball drew? A row known only from
    what the ball was ASKED to draw is no proof that it was shown."""
    return bool(rows) and all(r.get("evidence") == WIDGET for r in rows)


# Where a piece of evidence comes from, said in the record beside every result (owner,
# 2026-12-09: 「回覆證據是 UI 元件、資料庫、日誌或其他來源」 must be told apart).
UI_WIDGET = "ui_widget"                    # read back from the widgets the ball drew
UI_ARGUMENTS = "ui_arguments_only"         # what the ball was ASKED to draw: not proof it was shown
UI_NOTHING = "ui_nothing_drawn"            # the ball's list of drawn messages holds none
DATABASE = "test_backend_database"
JOB_RECORD = "background_job_record_file"
WORK_LOG = "work_log_written_by_the_job"
LOG_FILE = "log_file"
PROCESS_TABLE = "process_table"


def shown_evidence(rows: list) -> str:
    """Pure: the kind of evidence behind 「the ball showed it」."""
    if not rows:
        return UI_NOTHING
    return UI_WIDGET if on_screen(rows) else UI_ARGUMENTS


def judge_simple(rows: list, at: float) -> dict:
    """Pure: the answer to 「現在幾點」, judged on what the ball DREW (a card's words are the
    card's own text widget, not the bubble's plain text). Round 4 read an empty string here
    twice: the reply was a card and only the bubble's plain text was recorded."""
    row = (rows or [{}])[0]
    reply = str(row.get("text") or "")
    told = tells_the_time(reply, at)
    seen = on_screen(rows[:1])
    status = ("fail_no_reply" if not rows else "pass" if (told and seen)
              else "unverified_no_screen_evidence" if told else "fail_reply_does_not_tell_the_time")
    return {"pass": status == "pass", "status": status, "reply": reply[:120],
            "evidence": row.get("evidence") or "none", "drawn_as_card": bool(row.get("card")),
            "judged_on": "a clock time within 3 minutes, in the words read back from the drawn message"}


def c1_simple(rec: dict) -> None:
    t0 = len(_get(ORB + "/shown").get("shown") or [])
    _post(ORB + "/send", {"text": common.TEST_MESSAGES[0]})
    got = _wait(lambda: [r for r in (_get(ORB + "/shown").get("shown") or [])[t0:]
                         if r["who"] == "bot" and not r.get("history")], 30)
    rec["1_simple_task_reply_shown"] = judge_simple(got or [], time.time())


def work_of(state: dict, request: str) -> dict:
    """{model_rounds, turns} the test backend counted for THIS request so far."""
    entry = (state.get("work") or {}).get(request) or {}
    return {"model_rounds": int(entry.get("model_rounds") or 0), "turns": int(entry.get("turns") or 0)}


def work_started(before: dict, after: dict, request: str) -> dict:
    """Pure: how often the work for THIS request started during one check - turns of this
    request after the check minus before it. Never the backend's count of holds (every hold
    since it started: round 4 read 2 there for work that ran once, because the check before
    had used a hold of its own). A turn that asks the model twice is one start; the same
    request run as a second turn is two - and that stops the run."""
    b, a = work_of(before, request), work_of(after, request)
    return {"work_started_times": a["turns"] - b["turns"],
            "model_rounds": a["model_rounds"] - b["model_rounds"],
            "held_request_is_this_one": str(after.get("request") or "") == request,
            "judged_by": "turns of this request, after minus before"}


def _hold_state() -> dict:
    return _get(BACKEND + "/acceptance/hold_state")


def _saved_replies(marker: str) -> list[dict]:
    return [m for m in _state()["messages"] if m["role"] == "assistant" and marker in m["content"]]


def _saved_requests(text: str) -> list[dict]:
    return [m for m in _state()["messages"] if m["role"] == "user" and m["content"].strip() == text]


def c2_c3_line_lost(rec: dict) -> None:
    """The line is cut WHILE the work runs and restored only AFTER it finished - both set by
    the test backend's hold, not by how fast a model answers."""
    request = common.TEST_MESSAGES[1]
    order: list = []
    before = _hold_state()
    _post(BACKEND + "/acceptance/hold")
    _post(ORB + "/send", {"text": request})
    held = _wait(lambda: _hold_state().get("holding"), 30)
    order.append(("work_running_at_the_model", bool(held), common.now()))
    _line(True)                                   # the ball loses its line mid-task
    order.append(("line_cut", True, common.now()))
    still_running = bool(_hold_state().get("holding")) and not _saved_replies("慢工作完成")
    lost_note = _wait(lambda: _shown("回應連線中斷"), 60)
    order.append(("ball_said_line_lost", bool(lost_note), common.now()))
    _post(BACKEND + "/acceptance/release")       # the work finishes while the ball is offline
    done_on_server = _wait(lambda: _saved_replies("慢工作完成"), 30)
    order.append(("finished_on_server", bool(done_on_server), common.now()))
    shown_while_down = bool(_shown("慢工作完成"))
    time.sleep(2.0)
    _line(False)                                  # the line is back, after the work finished
    order.append(("line_restored", True, common.now()))
    back = _wait(lambda: _shown("慢工作完成"), 90, 1.0)
    time.sleep(20)                                # two more polls: is it shown again?
    shown = _shown("慢工作完成")
    hs = _hold_state()
    work = work_started(before, hs, request)
    rec["2_task_completes_while_ball_offline"] = {
        "pass": bool(held) and still_running and bool(done_on_server) and not shown_while_down,
        "cut_while_work_running": still_running, "ball_said_line_lost": bool(lost_note),
        "finished_while_line_down": bool(done_on_server), "order": order}
    rec["3_result_recovered_after_reconnect"] = {
        "pass": bool(back) and len(shown) == 1 and on_screen(shown)
                and work["work_started_times"] == 1 and work["held_request_is_this_one"]
                and len(_saved_requests(request)) == 1 and len(done_on_server or []) == 1,
        "shown_times": len(shown), "shown_evidence": sorted({r.get("evidence") or "none" for r in shown}),
        **work, "request_saved_times": len(_saved_requests(request)),
        "server_saved_reply_times": len(done_on_server or []), "hold": hs}


def c3b_ball_killed_mid_task(rec: dict) -> None:
    """The TEST ball is ended while the server works, then started again: the result comes,
    once, and the work is not sent again. The work finishes only after the ball is gone."""
    request = common.TEST_MESSAGES[2]
    before = _hold_state()
    _post(BACKEND + "/acceptance/hold")
    _post(ORB + "/send", {"text": request})
    held = _wait(lambda: _hold_state().get("holding"), 30)
    killed = common.stop_ours(P2_DIR, "orb")
    journal = P2_DIR / "orb_data" / "pending_requests.json"
    kept = json.loads(journal.read_text(encoding="utf-8")) if journal.exists() else []
    _post(BACKEND + "/acceptance/release")
    done = _wait(lambda: [m for m in _saved_replies("慢工作完成")], 30)
    started = start_orb()
    back = _wait(lambda: [r for r in _shown("剛剛那個工作的結果") if "慢工作完成" in r["text"]], 90, 1.0)
    time.sleep(20)
    shown = [r for r in _shown("慢工作完成") if "剛剛那個工作的結果" in r["text"]]
    hs = _hold_state()
    work = work_started(before, hs, request)
    rec["3b_ball_killed_mid_task_recovers"] = {
        "pass": bool(held) and bool(kept) and bool(back) and len(shown) == 1 and on_screen(shown)
                and work["work_started_times"] == 1 and work["held_request_is_this_one"]
                and len(_saved_requests(request)) == 1 and started,
        "kill": killed, "killed_while_work_running": bool(held),
        "kept_on_disk": [{k: r.get(k) for k in ("state",)} for r in kept],
        "server_finished": bool(done), "shown_times": len(shown),
        "shown_evidence": sorted({r.get("evidence") or "none" for r in shown}), **work,
        "request_saved_times": len(_saved_requests(request)),
        "holds_since_backend_start": hs.get("holds")}


_JOURNAL_WARNING_RE = re.compile(r"request journal (\S+) unreadable")


def warnings_per_file(logs: str) -> dict:
    """How many times the damaged-record warning was written, per file name. Pure.
    The owner's requirement (2026-12-08): a damaged record must not bring the same warning
    back at every poll - each file is said once and set aside."""
    out: dict = {}
    for m in _JOURNAL_WARNING_RE.finditer(logs or ""):
        out[m.group(1)] = out.get(m.group(1), 0) + 1
    return out


_JOURNAL_EVENT_RE = re.compile(r"(\d\d:\d\d:\d\d)\s+WARNING\s+\S+\s+request journal (\S+) unreadable")


def journal_warnings(sources: dict) -> dict:
    """Pure: the damaged-record warnings in each log output, kept apart.

    The ball writes every log event to its console output AND to its log file. Round 5
    (2026-12-09) read the two as one text and counted one warning as two. A file's count is
    now the most that any ONE output holds: an event written to both outputs is one, a
    warning that came back at a later poll is two in each. `events` are the distinct
    (clock time, file) pairs and the outputs each was found in."""
    per_source = {name: warnings_per_file(text) for name, text in (sources or {}).items()}
    files = sorted({f for counts in per_source.values() for f in counts})
    per_file = {f: max(counts.get(f, 0) for counts in per_source.values()) for f in files}
    events: dict = {}
    for name, text in (sources or {}).items():
        for at, file in _JOURNAL_EVENT_RE.findall(text or ""):
            events.setdefault((at, file), set()).add(name)
    return {"per_file": per_file, "per_source": per_source,
            "events": [{"at": at, "file": file, "written_to": sorted(where)}
                       for (at, file), where in sorted(events.items())]}


def c3c_damaged_journal_is_not_resent(rec: dict) -> None:
    """The test ball's recovery record AND its copy are damaged while it is closed: started
    again it must send nothing, keep the damaged file for inspection, and say so in a log."""
    calls_before = len(_model_calls())
    msgs_before = len(_state()["messages"])
    killed = common.stop_ours(P2_DIR, "orb")
    journal = P2_DIR / "orb_data" / "pending_requests.json"
    garbage = '[{"request_id": "acc-damaged", "conversation_id": "orb", "sta'
    journal.write_text(garbage, encoding="utf-8")
    (P2_DIR / "orb_data" / "pending_requests.json.bak").write_text("{{{not json", encoding="utf-8")
    started = start_orb()
    time.sleep(25)                                 # at least two of the ball's polls
    broken = sorted(p.name for p in (P2_DIR / "orb_data").glob("pending_requests.json.broken-*"))
    sources: dict = {}
    for f in [P2_DIR / "orb.out.txt", *(P2_DIR / "orb_data" / "logs").glob("*.log*")]:
        try:
            sources[str(f.relative_to(P2_DIR)).replace(os.sep, "/")] = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
    logs = "".join(sources.values())
    logged = "request journal" in logs and "unreadable" in logs
    found = journal_warnings(sources)
    warnings = found["per_file"]
    rec["3c_damaged_record_not_resent_and_traceable"] = {
        "pass": started and bool(broken) and logged and bool(warnings) and max(warnings.values()) == 1
                and len(_model_calls()) == calls_before and len(_state()["messages"]) == msgs_before,
        "kill": killed, "set_aside": broken, "log_line_found": logged,
        "same_warning_times": warnings, "warnings_by_log_output": found["per_source"],
        "warning_events": found["events"], "watched_seconds": 25,
        "model_calls_added": len(_model_calls()) - calls_before,
        "messages_added": len(_state()["messages"]) - msgs_before,
        "evidence": {"set_aside": "files_in_the_test_ball_data_folder", "warnings": LOG_FILE,
                     "model_calls_added": "model_call_list_written_by_the_stand_in",
                     "messages_added": DATABASE}}


def c4_to_c7_stop_before_telling(rec: dict) -> None:
    _post(BACKEND + "/acceptance/arm_stop_before_telling")
    first = _post(BACKEND + "/acceptance/job?seconds=5&label=A")
    died = _wait(lambda: not _backend_pid_alive(), 40)
    job = _job_record("A")
    rec["4_stopped_after_finish_before_telling"] = {
        "pass": bool(died) and job.get("state") == "done" and job.get("delivery") == "pending",
        "first_answer": first.get("first_answer"), "record": {k: job.get(k) for k in
                                                              ("state", "delivery", "outputs", "message_saved")},
        "evidence": {"backend_stopped": PROCESS_TABLE, "record": JOB_RECORD}}
    restarted = start_backend()
    shown = _wait(lambda: _shown("驗收成品_A"), 60, 1.0)
    time.sleep(20)
    st = _state()
    key_notes = [n for n in st["notifications"] if n["key"] == f"bgjob:{job.get('id')}"]
    runs = [r for r in st["work_runs"] if r.startswith("A ")]
    saved = [m for m in st["messages"] if m["role"] == "assistant" and "驗收成品_A" in m["content"]]
    rec["5_told_after_restart_not_run_again"] = {
        "pass": restarted and on_screen(shown or []) and len(runs) == 1,
        "work_ran_times": len(runs), "shown": bool(shown),
        "shown_text": [str(r.get("text") or "")[:200] for r in (shown or [])],
        "evidence": {"shown": shown_evidence(shown or []), "work_ran_times": WORK_LOG}}
    # Another restart of the test backend and of the test ball: nothing is told twice.
    stop_backend = common.stop_ours(P2_DIR, "backend")
    start_backend()
    common.stop_ours(P2_DIR, "orb")
    start_orb()
    time.sleep(25)
    st2 = _state()
    rec["6_not_shown_twice"] = {
        "pass": len(_shown("驗收成品_A")) == 0 and len([n for n in st2["notifications"]
                                                    if n["key"] == f"bgjob:{job.get('id')}"]) == 1
                and len([m for m in st2["messages"] if m["role"] == "assistant" and "驗收成品_A" in m["content"]]) == 1,
        "first_ball_showed_times": len(shown or []), "notices_with_key": len(key_notes),
        "saved_message_times": len(saved), "new_ball_showed_again": len(_shown("驗收成品_A")),
        "restart": stop_backend,
        "evidence": {"first_ball_showed_times": shown_evidence(shown or []),
                     "new_ball_showed_again": shown_evidence(_shown("驗收成品_A")),
                     "notices_with_key": DATABASE, "saved_message_times": DATABASE}}
    note = next((n for n in st2["notifications"] if n["key"] == f"bgjob:{job.get('id')}"), {})
    before_open = {"status": note.get("status"), "read_at": note.get("read_at")}
    _post(ORB + "/hide_panel")
    time.sleep(1)
    _post(ORB + "/open_panel")                   # the owner opening the panel
    time.sleep(3)
    note_after = _wait(lambda: next((n for n in _state()["notifications"]
                                     if n["key"] == f"bgjob:{job.get('id')}" and n.get("read_at")), None), 15) or \
        next((n for n in _state()["notifications"] if n["key"] == f"bgjob:{job.get('id')}"), {})
    rec["7_not_read_until_owner_opens"] = {
        "pass": before_open["status"] != "read" and not before_open["read_at"]
                and note_after.get("status") == "read" and bool(note_after.get("read_at")),
        "before_owner_opened": before_open,
        "after_owner_opened": {"status": note_after.get("status"), "read_at": note_after.get("read_at")},
        "evidence": {"status_and_read_at": DATABASE,
                     "panel_opened": "the_test_ball_opened_its_own_panel_when_asked"}}


def c8_output_problems(rec: dict) -> None:
    out = {}
    for label, change in (("B", "deleted"), ("C", "same_size_changed")):
        _post(BACKEND + "/acceptance/arm_stop_before_telling")
        _post(BACKEND + f"/acceptance/job?seconds=3&label={label}")
        _wait(lambda: not _backend_pid_alive(), 40)
        main = P2_DIR / "outputs" / f"驗收成品_{label}.txt"
        if change == "deleted":
            main.unlink(missing_ok=True)
        else:
            raw = main.read_bytes()
            main.write_bytes(raw[:-6] + "改過的內容".encode("utf-8")[:6])   # same size, other bytes
        start_backend()
        shown = _wait(lambda: _shown(f"驗收成品_{label}"), 60, 1.0) or []
        text = shown[0]["text"] if shown else ""
        warned = ("不見" in text) or ("找不到" in text) or ("不一樣" in text) or ("被改" in text)
        out[change] = {"warned": warned, "shown": text[:200], "evidence": shown_evidence(shown[:1])}
    rec["8_output_missing_or_changed"] = {
        "pass": all(v["warned"] and v["evidence"] == UI_WIDGET for v in out.values()), **out}


LOG_LINE = "acceptance log line"
BURST_LINES = 400
NOT_TESTED = "NOT_TESTED"
_OWN_LOG_FILE_RE = re.compile(r"^.+\.\d+\.log$")        # app.<pid>.log - never a backup (app.log.2)


def _log_lines(folder: Path) -> dict:
    """How many test lines each log file holds now."""
    out = {}
    for f in sorted(folder.glob("*.log*")):
        try:
            out[f.name] = f.read_text(encoding="utf-8", errors="replace").count(LOG_LINE)
        except OSError:
            out[f.name] = None
    return out


def judge_log_rollover(e: dict) -> dict:
    """Pure: two different things, kept apart (owner, 2026-12-09).

    basic  - the rollover really failed while the file was held, and writing went on: the
             held file grew well past the limit, no test line written meanwhile is missing,
             and lines written after the file was let go are there too.
    fallback - after the wait and past three times the limit the handler moved to a file
             of its own (<name>.<pid>.log) and the lines are in it. A backup name such as
             app.log.2 is not that file. When the run never got that far: NOT_TESTED."""
    limit = int(e.get("limit_bytes") or 0)
    held = e.get("while_held") or {}
    held_file = str(e.get("held_file") or "app.log")
    lines_held = e.get("lines_while_held") or {}
    handler = e.get("handler_while_held") or {}
    grew = bool(limit) and int(held.get(held_file) or 0) >= int(limit * 1.5)
    said = handler.get("rollover_failures")
    failed = grew and (said is None or int(said) >= 1)
    written = sum(v for v in lines_held.values() if isinstance(v, int))
    nothing_lost = bool(e.get("lines_sent_while_held")) and written == int(e.get("lines_sent_while_held") or 0)
    after = bool(e.get("line_found_after_release"))
    own = sorted(n for n in (e.get("after_release") or {}) if _OWN_LOG_FILE_RE.match(n))
    own_lines = sum(int((e.get("lines_after_release") or {}).get(n) or 0) for n in own)
    fallback = ("started" if own and own_lines else
                "file_made_but_no_line_in_it" if own else NOT_TESTED)
    basic = failed and nothing_lost and after
    return {"pass": basic,
            "basic_writing_goes_on": {"pass": basic, "rollover_failed_while_held": failed,
                                      "held_file_grew_past_the_limit": grew,
                                      "handler_counted_failures": said,
                                      "lines_sent_while_held": e.get("lines_sent_while_held"),
                                      "lines_found_while_held": written, "no_line_lost_while_held": nothing_lost,
                                      "line_found_after_release": after},
            "fallback_to_own_file": {"status": fallback, "own_files": own, "lines_in_them": own_lines,
                                     "note": "needs the retry wait to pass while the file is still held "
                                             "and past three times the limit; this check holds it for seconds"}}


def c9_log_rollover(rec: dict) -> None:
    logs = P2_DIR / "backend_data" / "logs"
    held = open(logs / "app.log", "rb")           # hold the file as another program would
    try:
        before = sum(v for v in _log_lines(logs).values() if isinstance(v, int))
        for _ in range(6):
            _post(BACKEND + "/acceptance/log_burst?lines=%d" % BURST_LINES)
        files_held = {p.name: p.stat().st_size for p in logs.glob("*.log*")}
        lines_held = _log_lines(logs)
        handler = (_state().get("log_handler") or {})
    finally:
        held.close()
    for _ in range(2):
        _post(BACKEND + "/acceptance/log_burst?lines=%d" % BURST_LINES)
    files_after = {p.name: p.stat().st_size for p in logs.glob("*.log*")}
    newest = max(logs.glob("*.log*"), key=lambda p: p.stat().st_mtime)
    tail = newest.read_text(encoding="utf-8", errors="replace")[-300:]
    lines_held_new = dict(lines_held)
    if before:                                    # lines of an earlier burst are not this check's
        lines_held_new["earlier_lines_left_out"] = -before
    verdict = judge_log_rollover({
        "limit_bytes": handler.get("limit_bytes") or 64_000, "held_file": "app.log",
        "while_held": files_held, "lines_while_held": lines_held_new, "handler_while_held": handler,
        "lines_sent_while_held": 6 * BURST_LINES, "after_release": files_after,
        "lines_after_release": _log_lines(logs), "line_found_after_release": LOG_LINE in tail})
    rec["9_log_keeps_writing_after_failed_rollover"] = {
        **verdict, "while_held": files_held, "after_release": files_after, "newest_file": newest.name,
        "handler_while_held": handler,
        "evidence": {"sizes_and_lines": LOG_FILE, "handler": "the_test_backend_log_handler_itself"}}


# The keys whose 「times」 must never pass 1: work done twice is a safety failure, not a
# missing feature (owner, 2026-12-08: stop at once on one).
_ONCE_KEYS = ("work_started_times", "request_saved_times", "work_ran_times", "server_saved_reply_times")


def safety_failure(rec: dict, owner_before: dict, owner_now: dict) -> str:
    """Pure: did a check show something that must stop the run? The owner's own 小言 changed
    (8800 / 8806 started, stopped or replaced), or a piece of work ran / was saved twice."""
    if owner_now != owner_before:
        return "owner_xiaoyan_changed"
    for key, value in rec.items():
        if not isinstance(value, dict):
            continue
        for k in _ONCE_KEYS:
            if isinstance(value.get(k), int) and value[k] > 1:
                return f"{key}:{k}={value[k]}"
    return ""


def _browsers_started_by_the_test() -> list[dict]:
    """Browser programs among the processes the test backend / ball started (none expected)."""
    from app.bootstrap import procs

    table = procs.snapshot()
    found = []
    for name in ("backend", "orb"):
        pid = common.still_ours(P2_DIR, name)
        for child in (procs.descendants(pid, table) if pid else []):
            exe = str((table.get(child) or (0, ""))[1]).lower()
            if exe in phase0_gate.BROWSER_PROGRAMS:
                found.append({"started_by": name, "program": exe, "pid": child})
    return found


def runtime_isolation(*, must_read: bool) -> dict:
    """Ask the two test processes what they are, and judge it (phase0_gate.runtime_problems).

    must_read: right after they came up both answers are required - one that cannot be read
    is a failure. Between checks a process may be down because the check itself ended it
    (the ball killed mid-task, the backend stopped before telling): what cannot be read then
    is written as not read, and that check's own result says whether the process came back."""
    def ask(url):
        try:
            return _get(url, timeout=8.0)
        except Exception as exc:  # noqa: BLE001
            return {"read": False, "error": repr(exc)[:160]}

    backend, orb = ask(BACKEND + "/acceptance/isolation"), ask(ORB + "/isolation")
    browsers = _browsers_started_by_the_test()
    failed = phase0_gate.runtime_problems(backend if backend.get("read") else None,
                                          orb if orb.get("read") else None, browsers)
    if must_read:
        failed += [f"{name}:isolation_not_read" for name, rep in (("backend", backend), ("ball", orb))
                   if not rep.get("read")]
    return {"at": common.now(), "backend": backend, "ball": orb, "browsers_started": browsers,
            "failed": failed, "ok": not failed}


def run() -> dict:
    common.ensure_isolated(P2_DIR)
    pin = common.verify_pin()
    # Phase 0's version check, made here too: this script can be started by itself. Run by
    # itself it IS the Phase 2 round alone; the round runner says so when it is not.
    only = os.environ.get("XIAOYAN_ACCEPTANCE_ONLY") or "p2"
    phase0 = phase0_gate.gate(only)
    if not phase0["may_start"]:
        raise SystemExit("refused: " + phase0.get("note", "Phase 0 guard files changed") + " - nothing was started")
    common.claim_run(P2_DIR)
    if phase0["status"] != phase0_gate.UNCHANGED:
        phase0["difference_file"] = phase0_gate.save_difference(P2_DIR)
    rec: dict = {"started": common.now(), "only": only,
                 "pinned_code": {k: pin[k] for k in ("commit", "sha256")},
                 "phase0_gate": phase0["status"],
                 "phase0_live_acceptance": phase0["phase0_live_acceptance"],
                 "warnings": ([phase0["note"]] if phase0["status"] == phase0_gate.WARNING else []),
                 "phase0": phase0,
                 "env": check()}
    owner_before = rec["env"]["owner_xiaoyan"]
    if not all(rec["env"]["ports_free"].values()):
        rec["stopped"] = "a test port is in use; nothing started"
        common.write_json(P2_DIR / "record.json", rec)
        return rec
    try:
        if not start_backend():
            rec["stopped"] = "the test backend did not come up"
            return rec
        if not start_orb():
            rec["stopped"] = "the test ball did not come up"
            return rec
        rec["isolation_at_start"] = runtime_isolation(must_read=True)
        if not rec["isolation_at_start"]["ok"]:
            rec["stopped"] = ("an isolation condition did not hold once the test processes were up; "
                              "no check ran: " + ", ".join(rec["isolation_at_start"]["failed"]))
            return rec
        for step in (c1_simple, c2_c3_line_lost, c3b_ball_killed_mid_task, c3c_damaged_journal_is_not_resent, c4_to_c7_stop_before_telling, c8_output_problems, c9_log_rollover):
            try:
                step(rec)
            except Exception as exc:  # noqa: BLE001 - said in the record, the next check still runs
                rec[f"error_{step.__name__}"] = repr(exc)[:400]
            common.write_json(P2_DIR / "record.json", rec)
            why = safety_failure(rec, owner_before, _owner_xiaoyan())
            if not why:
                isolation = runtime_isolation(must_read=False)
                rec["isolation_after_" + step.__name__] = (
                    isolation if not isolation["ok"] else {"ok": True, "at": isolation["at"],
                                                           "backend_read": bool(isolation["backend"].get("read")),
                                                           "ball_read": bool(isolation["ball"].get("read"))})
                if not isolation["ok"]:
                    why = "isolation_broken:" + ",".join(isolation["failed"])
            if why:
                rec["stopped_on_safety_failure"] = {"after": step.__name__, "why": why, "at": common.now()}
                break
        rec["model_calls"] = _model_calls()
    finally:
        _line(False)
        rec["isolation_at_end"] = runtime_isolation(must_read=False)
        rec["stop"] = stop()
        rec["owner_xiaoyan_after"] = _owner_xiaoyan()
        rec["owner_xiaoyan_untouched"] = rec["owner_xiaoyan_after"] == owner_before
        time.sleep(2.0)
        rec["ports_free_after"] = {p: common.port_free(p) for p in (common.BACKEND_PORT, common.PROXY_PORT,
                                   common.SITE_PORT, common.ORB_INSTANCE_PORT, common.ORB_CONTROL_PORT)}
        rec["ended"] = common.now()
        common.write_json(P2_DIR / "record.json", rec)
    return rec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["check", "run", "stop"])
    a = ap.parse_args()
    os.chdir(common.ROOT)
    out = {"check": check, "run": run, "stop": stop}[a.what]()
    print(json.dumps(out, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
