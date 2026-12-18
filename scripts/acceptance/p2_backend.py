"""Phase 2 acceptance: an ISOLATED test backend (2026-12-07).

It is the real 小言 server (app.main, the real router, loop, background jobs, notices,
chat results and log handler), started on its own port with its own data folder, with:

- no AI: every model request is answered by a local stand-in (fixed words, no network);
- a HOLD the harness controls (/acceptance/hold, /acceptance/release): the next model
  request waits until it is released, so the test decides when the work finishes - the line
  is cut while the work is still running and restored only after it finished. Round 1 let
  the stand-in reply slowly to messages holding 「慢」; the loop's own completion checks then
  asked again with a different last message, the reply came back at once, and the line was
  never cut while anything ran;
- no network: every connection that is not to this computer is refused;
- nothing in the background that would act on this computer (no scheduler, no Defender
  look, no keep-alive, no TTS, no provider probe), and no voice;
- a small log size (64 KB) so the log can be made to roll over in seconds;
- harness routes under /acceptance/* (only on this test server): start a short background
  job, arm a stop of THIS process right after a job finished and before it was told, and
  report what the database holds.

Usage (started by p2.py, not by hand):
  python scripts/acceptance/p2_backend.py --run <run folder>
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from scripts.acceptance import common  # noqa: E402

LOG_MAX_BYTES = 64_000
HOLD_MAX_S = 180.0           # a hold nobody releases ends by itself (the reply is then 「未放行」)
SLOW_REPLY = "慢工作完成了（驗收測試的本機回覆，沒有呼叫任何 AI）。"

# The harness's hold on the next model request. Only this process's state; the harness
# reads it through /acceptance/hold_state.
HOLD: dict = {"armed": False, "holding": False, "released": False, "request": "", "held_at": "",
              "released_at": "", "finished_at": "", "holds": 0, "same_request_calls": 0}
_HOLD_LOCK = threading.Lock()

# How often the model was asked, per REQUEST and per TURN. `holds` above counts every hold
# this backend ever took, across checks: round 4 read it as 「how many times THIS work
# started」, saw 2 (the check before had used one hold) and stopped the run on work that had
# run once. A request that really runs twice shows here as two turns of one request.
WORK: dict = {}                  # request text -> {"model_rounds": n, "turns": [turn ids]}
_UNKNOWN = [0]


def turn_id() -> str:
    """Which turn is asking: the conversation and its generation (a new one per turn).
    "" when it cannot be told."""
    try:
        from app.agent import cancellation

        task = cancellation.active() or ""
        return f"{task}:{cancellation.generation(task)}" if task else ""
    except Exception:  # noqa: BLE001 - not known: counted as a turn of its own (note_model_call)
        return ""


def note_model_call(request: str, turn: str) -> dict:
    """Count one model request. A call whose turn is not known is counted as a turn of its
    own: not knowing never hides a second run."""
    with _HOLD_LOCK:
        entry = WORK.setdefault(request, {"model_rounds": 0, "turns": []})
        entry["model_rounds"] += 1
        if not turn:
            _UNKNOWN[0] += 1
            turn = f"unknown:{_UNKNOWN[0]}"
        if turn not in entry["turns"]:
            entry["turns"].append(turn)
        return {"model_rounds": entry["model_rounds"], "turns": len(entry["turns"])}


def work_counts() -> dict:
    with _HOLD_LOCK:
        return {request: {"model_rounds": e["model_rounds"], "turns": len(e["turns"])}
                for request, e in WORK.items()}


STAND_IN_KEY = "AIza" + "AcceptanceStandInKeyNotReal000000000"   # split so secret scanners do not flag it
ISOLATION: dict = {"run": None, "refused_hosts": [], "screen_calls": [], "launches": []}


def refuse_screen_channels(log: list) -> None:
    """This test backend operates no browser and no window (Phase 2 moves no mouse and
    presses no key). The real server reads the window in front and the browser's tabs for
    every turn's context, and a browser tool here would act in the OWNER's own Chrome - so
    the two channels and the job window answer 「no」 and each call is written down (the
    action's name only)."""
    from app.browser import job_window, runtime_router
    from app.desktop import service as desktop_service

    def refusal(channel: str, answer):
        def _refuse(action="", *a, **kw):
            log.append({"channel": channel, "action": str(action)[:60], "at": common.now()})
            return answer() if callable(answer) else answer
        _refuse._acceptance_refusal = True
        return _refuse

    def no():
        return {"success": False, "executed": False, "error": "acceptance_isolated_run",
                "error_type": "acceptance_isolated_run",
                "error_message": "驗收測試：這次隔離驗收不操作瀏覽器或視窗。"}

    runtime_router.execute = refusal("browser", no)
    desktop_service.execute = refusal("desktop", no)
    job_window.open_window = refusal("browser_window", None)


def isolation_report() -> dict:
    """What this test backend is, said by itself: where its data is, that it cannot reach
    outside, that no model and no account is behind it, and that it sent no input."""
    from app.browser import job_window, runtime_router
    from app.desktop import service as desktop_service
    from app.runtime import input_gate
    from app.security import keystore

    run = ISOLATION["run"]
    out: dict = {"read": True, "pid": os.getpid(), "at": common.now()}
    data_root = os.environ.get("XIAOYAN_DATA_ROOT", "")
    out["data_root_inside_run"] = bool(run) and common.inside(data_root, run)
    out["key_store_is_its_own_file"] = os.environ.get("XIAOYAN_FORCE_FERNET") == "1"
    out["outbound_block"] = common.outbound_block_self_test()
    out["outbound_refused_hosts"] = sorted({h for h in ISOLATION["refused_hosts"] if h != common.SELF_TEST_HOST})
    try:
        from app.agent.providers import select as provider_select

        out["model_is_a_stand_in"] = getattr(provider_select._build("gemini", "x"), "model", "") == "acceptance-stand-in"
    except Exception as exc:  # noqa: BLE001 - not known is not 「a stand-in」
        out["model_is_a_stand_in"] = False
        out["model_error"] = repr(exc)[:120]
    try:
        out["api_key_is_the_stand_in"] = keystore.get_api_key("gemini") == STAND_IN_KEY
    except Exception as exc:  # noqa: BLE001
        out["api_key_is_the_stand_in"] = False
        out["key_error"] = repr(exc)[:120]
    try:
        from app.db import database
        from app.safety import action_authorization

        database.get_setting("confirmed_accounts", None)          # a store that cannot be read is not 「none」
        out["confirmed_accounts"] = len(action_authorization.listed_for_owner())
    except Exception as exc:  # noqa: BLE001
        out["confirmed_accounts"] = None
        out["accounts_error"] = repr(exc)[:120]
    out["screen_channels_refused"] = all(getattr(fn, "_acceptance_refusal", False) for fn in (
        runtime_router.execute, desktop_service.execute, job_window.open_window))
    calls = list(ISOLATION["screen_calls"])
    out["screen_calls_refused"] = {"count": len(calls),
                                   "actions": sorted({f"{c['channel']}:{c['action']}" for c in calls})[:30]}
    out["browser_launches_refused"] = len(ISOLATION["launches"])
    out["inputs_sent"] = input_gate.counts()
    return out


def _prepare_env(run: Path) -> Path:
    data = common.ensure_isolated(run / "backend_data")
    os.environ["XIAOYAN_DATA_ROOT"] = str(data)
    os.environ["XIAOYAN_FORCE_FERNET"] = "1"
    os.environ["XIAOYAN_BROWSER_RUNTIME"] = "existing_uia"
    return data


def _stand_in_provider(run: Path):
    from app.agent.providers.base import ProviderResponse
    from app.agent.providers.scripted import ScriptedProvider

    class AcceptanceProvider(ScriptedProvider):
        name = "gemini"
        model = "acceptance-stand-in"

        def __init__(self) -> None:
            super().__init__([])

        def generate(self, messages, tools, on_delta=None, on_activity=None):
            # The owner's request this turn: the last user message that is one of the fixed
            # test messages (the loop adds notes of its own as later user messages).
            request = ""
            for m in reversed(messages):
                if m.get("role") == "user" and isinstance(m.get("content"), str):
                    if m["content"].strip() in common.TEST_MESSAGES:
                        request = m["content"].strip()
                        break
                    request = request or m["content"]
            with open(run / "model_calls.txt", "a", encoding="utf-8") as f:
                f.write(f"{common.now()} {request[-40:]!r}\n")
            note_model_call(request, turn_id())
            with _HOLD_LOCK:
                held = HOLD["armed"]
                if held:
                    HOLD.update(armed=False, holding=True, released=False, request=request,
                                held_at=common.now(), holds=HOLD["holds"] + 1)
                elif HOLD["request"] and request == HOLD["request"]:
                    HOLD["same_request_calls"] += 1
            if held:
                end = time.time() + HOLD_MAX_S
                while time.time() < end and not HOLD["released"]:
                    if self.request_cancelled():
                        with _HOLD_LOCK:
                            HOLD.update(holding=False, finished_at=common.now())
                        return ProviderResponse(text="")
                    if on_activity:
                        try:
                            on_activity()
                        except Exception:  # noqa: BLE001
                            pass
                    time.sleep(0.25)
                with _HOLD_LOCK:
                    HOLD.update(holding=False, finished_at=common.now())
                return ProviderResponse(text=SLOW_REPLY if HOLD["released"] else "驗收測試：等待逾時，未放行。")
            if HOLD["request"] and request == HOLD["request"]:
                return ProviderResponse(text=SLOW_REPLY)    # the same turn asked again: the same answer
            return ProviderResponse(text="好的，這是驗收測試的本機回覆（沒有呼叫任何 AI）。")

    return AcceptanceProvider


def _job_work(run: Path, seconds: float, label: str):
    """A short job through the REAL background-job path; its outputs are two small files."""
    from app.agent import progress_bus
    from app.tools import results

    def work():
        with open(run / "work_runs.txt", "a", encoding="utf-8") as f:
            f.write(f"{label} {common.now()}\n")
        end = time.time() + seconds
        n = 0
        while time.time() < end:
            n += 1
            progress_bus.report(f"驗收測試工作 {n}")
            time.sleep(0.5)
        out = run / "outputs"
        out.mkdir(exist_ok=True)
        main = out / f"驗收成品_{label}.txt"
        main.write_text(f"驗收測試成品 {label}\n" + "內容" * 200, encoding="utf-8")
        extra = out / f"驗收封面_{label}.txt"
        extra.write_text(f"驗收測試封面 {label}\n", encoding="utf-8")
        return results.ok(f"做好了「{main.name}」。", {"local_path": str(main),
                                                   "extra_files": [{"local_path": str(extra)}]},
                          executed=True, verified=True, verification_evidence=["file_written"])

    return work


def _log_handler_state() -> dict:
    """What the server's own log handler says: how often a rollover failed, which file it
    writes now (its own <name>.<pid>.log once it gave up on a held file)."""
    import logging

    from app.logging_setup import SafeRotatingFileHandler

    for h in logging.getLogger().handlers:
        if isinstance(h, SafeRotatingFileHandler):
            return {"found": True, "rollover_failures": int(getattr(h, "rollover_failures", 0)),
                    "writes_to": os.path.basename(str(h.baseFilename)), "limit_bytes": int(h.maxBytes or 0),
                    "retry_after_s": float(h.RETRY_S), "give_up_factor": int(h.GIVE_UP_FACTOR)}
    return {"found": False}


def _mount_harness(app, run: Path) -> None:
    from fastapi import APIRouter

    r = APIRouter(prefix="/acceptance")

    @r.post("/job")
    def start_job(seconds: float = 6.0, label: str = "", conversation_id: str = "orb") -> dict:
        from app.agent import background_jobs, cancellation

        label = label or time.strftime("%H%M%S")
        holder: dict = {}

        def turn():
            with cancellation.task_scope(conversation_id):
                res = background_jobs.run("video_edit", f"驗收測試工作 {label}", _job_work(run, seconds, label),
                                          background=True)
                holder["first"] = {"success": res.success, "summary": res.summary}

        t = threading.Thread(target=turn, daemon=True)
        t.start()
        t.join(10)
        return {"ok": True, "label": label, "first_answer": holder.get("first")}

    @r.get("/isolation")
    def isolation() -> dict:
        return isolation_report()

    @r.post("/hold")
    def hold() -> dict:
        with _HOLD_LOCK:
            HOLD.update(armed=True, holding=False, released=False, request="", held_at="",
                        released_at="", finished_at="", same_request_calls=0)
        return {"ok": True}

    @r.post("/release")
    def release() -> dict:
        with _HOLD_LOCK:
            HOLD.update(released=True, released_at=common.now())
        return {"ok": True}

    @r.get("/hold_state")
    def hold_state() -> dict:
        with _HOLD_LOCK:
            state = dict(HOLD)
        # `holds` is every hold since this backend started - never 「this work's」 count.
        return {**state, "holds_since_backend_start": state["holds"], "work": work_counts()}

    @r.post("/arm_stop_before_telling")
    def arm() -> dict:
        (run / "stop_before_telling.flag").write_text(common.now(), encoding="utf-8")
        return {"ok": True}

    @r.post("/log_burst")
    def log_burst(lines: int = 400) -> dict:
        import logging

        lg = logging.getLogger("acceptance")
        for i in range(lines):
            lg.info("acceptance log line %05d %s", i, "x" * 120)
        return {"ok": True}

    @r.get("/pending")
    def pending(conversation_id: str = "orb") -> dict:
        """Is a confirmation question waiting in this conversation? (The harness then sends
        nothing: the owner answers in person.)"""
        from sqlmodel import Session, select

        from app.db import database
        from app.db.models import PendingConfirmation

        with Session(database.get_engine()) as s:
            rows = s.exec(select(PendingConfirmation).where(
                PendingConfirmation.conversation_id == conversation_id,
                PendingConfirmation.status == "pending")).all()
        return {"pending": len(rows)}

    @r.get("/state")
    def state() -> dict:
        from sqlmodel import Session, select

        from app.agent import background_jobs
        from app.db import database
        from app.db.models import Message, Notification

        with Session(database.get_engine()) as s:
            notes = [{"id": n.id, "kind": n.kind, "title": n.title, "status": n.status,
                      "key": n.notice_key, "attempts": n.delivery_attempts,
                      "received_at": n.received_at, "read_at": n.read_at, "body": (n.body or "")[:200]}
                     for n in s.exec(select(Notification)).all()]
            msgs = [{"id": m.id, "role": m.role, "content": (m.content or "")[:200],
                 "created_at": str(getattr(m, "created_at", "") or "")}
                    for m in s.exec(select(Message)).all()]
        runs = (run / "work_runs.txt").read_text(encoding="utf-8").splitlines() if (run / "work_runs.txt").exists() else []
        logs = sorted((p.name, p.stat().st_size) for p in (Path(os.environ["XIAOYAN_DATA_ROOT"]) / "logs").glob("*.log*"))
        return {"pid": os.getpid(), "notifications": notes, "messages": msgs, "work_runs": runs,
                "jobs": background_jobs._load_records(), "logs": logs, "log_handler": _log_handler_state()}

    app.include_router(r)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--port", type=int, default=common.BACKEND_PORT)
    a = ap.parse_args()
    run = common.ensure_isolated(Path(a.run))
    _prepare_env(run)
    refused: list = ISOLATION["refused_hosts"]
    ISOLATION["run"] = run
    common.block_outbound_network(refused)
    common.refuse_browser_launch(ISOLATION["launches"])

    from app.db import database

    database.init_db()
    database.set_setting("proactive_enabled", False)
    from app.security import keystore

    if not keystore.has_api_key("gemini"):
        # A stand-in key in this test folder's own key file - never used: no model is asked.
        keystore.save_api_key("gemini", STAND_IN_KEY)

    import app.main as server
    from app.agent.background_jobs import _deliver as real_deliver
    from app.agent import background_jobs
    from app.agent.providers import select as provider_select

    provider_cls = _stand_in_provider(run)
    provider_select._build = lambda name, key, model=None: provider_cls()
    refuse_screen_channels(ISOLATION["screen_calls"])
    server._start_provider_health_probe = lambda: None
    try:
        from app.providers import provider_health

        provider_health.cached = lambda: None
    except Exception:  # noqa: BLE001
        pass
    from app.runtime import keepalive

    keepalive.start_background = lambda *a, **k: {"skipped": "acceptance"}
    try:
        from app.runtime import security_watch

        security_watch.run = lambda *a, **k: None
    except Exception:  # noqa: BLE001
        pass
    from app.voice import runtime as voice_runtime

    voice_runtime.configure(voice_reply=False)

    def deliver_unless_armed(job):
        flag = run / "stop_before_telling.flag"
        if flag.exists():
            flag.unlink()
            with open(run / "stops.txt", "a", encoding="utf-8") as f:
                f.write(f"stopped before telling job {job.id} at {common.now()}\n")
            os._exit(3)           # THIS test process ends: the job is finished, not yet told
        return real_deliver(job)

    background_jobs._deliver = deliver_unless_armed

    import logging

    from app.logging_setup import SafeRotatingFileHandler

    for h in logging.getLogger().handlers:
        if isinstance(h, SafeRotatingFileHandler):
            h.maxBytes = LOG_MAX_BYTES

    _mount_harness(server.app, run)
    import uvicorn

    uvicorn.run(server.app, host="127.0.0.1", port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
