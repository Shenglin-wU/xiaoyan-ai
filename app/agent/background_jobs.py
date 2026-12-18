"""Long work that goes on behind the conversation.

A film takes one to five minutes to cut. All that time 小言 could do nothing else: a
new sentence from the owner took over the turn and the cut was thrown away. (Idea after
HKUDS/nanobot's background sub-tasks, MIT; none of its code is used.)

Only work that needs neither the screen nor the owner's answer can run this way - there
is one mouse and one keyboard. The first to do so are the two film tools.

How it works, and what keeps it honest:
- The tool's own work runs in a job thread from the start. The turn waits for it, so a
  film nobody interrupts ends exactly as before, with the model's own reply.
- When the owner asks for something NEW while it runs (interrupt_controller), or asked
  for it to be done in the background, the turn lets go of the job instead of stopping
  it: the job goes on, the owner's new request is the next turn.
- A stop (「停」, a correction, a rest of the same sentence) still stops the job: only a
  new request lets it go on.
- When a job that was let go ends, its result is told once: a line in the conversation,
  a notice, and aloud when 小言 may speak. A failure is said as a failure.
- A job has its own cancellation id, so stopping it never touches the turn in front and
  the turn in front never stops it. 「影片不要剪了」 reaches it through `cancel`.
- A job that a restart cut off is said to have been cut off, once.
"""
from __future__ import annotations

import contextvars
import json
import os
import re
import threading
import time
import uuid
from typing import Any, Callable, Optional

from app import paths
from app.logging_setup import get_logger
from app.tools import results
from app.tools.results import ToolResult

logger = get_logger("app.agent.background_jobs")

MAX_BACKGROUND = 2          # jobs running behind the conversation at one time
STARTS_WITHIN_S = 2.5       # a job asked to run in the background may fail fast for this long
STOP_WAIT_S = 20.0          # how long a stopped job is given to come to rest
KEEP_RECORDS = 30
RECENT_S = 3600.0

RUNNING, DONE, FAILED, CANCELLED, INTERRUPTED = "running", "done", "failed", "cancelled", "interrupted"
STATE_ZH = {RUNNING: "進行中", DONE: "做好了", FAILED: "沒有完成", CANCELLED: "已取消", INTERRUPTED: "被重新啟動中斷"}

_LOCK = threading.RLock()
_JOBS: dict[str, "Job"] = {}
_MOVED: dict[str, list[str]] = {}       # conversation -> titles just let go, said with the next reply


class Job:
    def __init__(self, tool: str, title: str, conversation_id: str) -> None:
        self.id = uuid.uuid4().hex[:8]
        self.tool, self.title, self.conversation_id = tool, title, conversation_id
        self.cancel_id = "bg:" + self.id
        self.started_at = time.time()
        self.ended_at = 0.0
        self.state = RUNNING
        self.progress = ""
        self.result: Optional[ToolResult] = None
        self.done = threading.Event()
        self.detached = False               # the turn let go of it: its end is told, not returned
        self.yield_requested = False        # a new request arrived: let go rather than stop
        self.stop_requested = False         # told to stop: never let go on behind after that
        self.request = ""                   # the owner's sentence that started it
        self.told = False                   # its end was said (once)
        self.scope = None                   # the turn's progress scope, while it is attached

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "tool": self.tool, "title": self.title, "state": self.state,
                "state_zh": STATE_ZH.get(self.state, self.state), "progress": self.progress,
                "seconds": int((self.ended_at or time.time()) - self.started_at),
                "background": self.detached}


# -- records: what a restart must be able to say ---------------------------------------
def _records_path():
    return paths.DATA_ROOT / "experience" / "background_jobs.json"


def _load_records() -> list[dict]:
    try:
        data = json.loads(_records_path().read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save_record(job: Job, summary: str = "", **extra: Any) -> None:
    """Keep (or update) the job's record. What an earlier save kept - its outputs, its
    delivery state - stays unless this save says otherwise."""
    from app.files import atomic

    try:
        with _LOCK:
            rows = _load_records()
            old = next((r for r in rows if r.get("id") == job.id), {})
            rows = [r for r in rows if r.get("id") != job.id]
            row = {**old, "id": job.id, "tool": job.tool, "title": job.title,
                   "conversation_id": job.conversation_id, "state": job.state,
                   "started_at": job.started_at, "ended_at": job.ended_at}
            if summary or "summary" not in row:
                row["summary"] = " ".join(str(summary or "").split())[:300]
            row.update(extra)
            rows.append(row)
            atomic.write_text(_records_path(), json.dumps(rows[-KEEP_RECORDS:], ensure_ascii=False, indent=1))
    except Exception as exc:  # noqa: BLE001 - a record never costs the job
        logger.info("background job record not kept: %s", type(exc).__name__)


def _update_row(job_id: str, **fields: Any) -> dict:
    """Change some fields of a kept record (by id). Returns the row as now kept."""
    from app.files import atomic

    with _LOCK:
        rows = _load_records()
        for row in rows:
            if row.get("id") == job_id:
                row.update(fields)
                atomic.write_text(_records_path(), json.dumps(rows[-KEEP_RECORDS:], ensure_ascii=False, indent=1))
                return dict(row)
    return {}


# -- delivering a job's end, and what a restart must still deliver (2026-12-07) ----------
# A job's record says, apart from how the work ended:
#   outputs    the files it made [{path, size, sha256}] - checked again before anything is
#              said: a file gone, of another size, or of the same size with another SHA-256
#              is never told as the work that was made (an old record without a hash is
#              checked by size and kept as integrity "size_only", never as hash-checked)
#   delivery   "pending" (the end is to be told and is not yet stored where the owner sees it)
#              | "queued" (the message is in the conversation and the notice is stored - the
#              client's receipt and the owner's reading are the NOTICE's own states)
#   text       what is told (composed once; a redelivery never asks a model again)
#   notice_key 'bgjob:<id>' - the notice is stored once whatever happens
# A restart never runs a job again: it only tells what a finished job's record holds.
PENDING_DELIVERY = "pending"
QUEUED = "queued"


HASH_CHUNK = 1024 * 1024
MAX_OUTPUTS = 12


def _output_paths(result) -> list[str]:
    data = getattr(result, "data", None) or {}
    paths: list[str] = []
    if data.get("local_path"):
        paths.append(str(data["local_path"]))
    for extra in data.get("extra_files") or []:
        p = extra.get("local_path") if isinstance(extra, dict) else extra
        if p and str(p) not in paths:
            paths.append(str(p))
    return paths[:MAX_OUTPUTS]


def _sha256_of(path: str) -> Optional[str]:
    """The file's SHA-256, read a megabyte at a time (a film is never loaded whole)."""
    import hashlib

    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                chunk = f.read(HASH_CHUNK)
                if not chunk:
                    break
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def _outputs_of(result) -> list[dict]:
    """Every file the job made, with its size and SHA-256 as it was when the job ended."""
    out = []
    for p in _output_paths(result):
        try:
            size = os.path.getsize(p)
        except OSError:
            size = None
        out.append({"path": p, "size": size, "sha256": _sha256_of(p) if size is not None else None})
    return out


# How far a kept output could be checked: by its SHA-256, or - a record made before the
# hash was kept (before 2026-12-07) - by its size only, which is said as such.
HASH_CHECKED = "sha256"
SIZE_ONLY = "size_only"


def _check_outputs(outputs: list[dict]) -> dict:
    """Each kept output against the disk now: {missing, changed, integrity}.

    missing  - not on disk, or empty
    changed  - on disk but not what was made: another size, or (same size) another SHA-256
    integrity - "sha256" when every file still there was checked by its hash; "size_only"
               when at least one record carries no hash (an old record): nothing is then
               claimed to have passed a hash check."""
    missing: list[str] = []
    changed: list[str] = []
    integrity = HASH_CHECKED
    for o in outputs or []:
        p = str(o.get("path") or "")
        try:
            size = os.path.getsize(p)
        except OSError:
            missing.append(p)
            continue
        if size == 0:
            missing.append(p)
            continue
        if o.get("size") is not None and int(o["size"]) != size:
            changed.append(p)
            continue
        kept = str(o.get("sha256") or "")
        if not kept:
            integrity = SIZE_ONLY
            continue
        now = _sha256_of(p)
        if now is None:
            missing.append(p)
        elif now != kept:
            changed.append(p)
    return {"missing": missing, "changed": changed, "integrity": integrity if outputs else HASH_CHECKED}


def _missing_outputs(outputs: list[dict]) -> list[str]:
    """Outputs that are not what was made any more: gone, empty, or changed."""
    found = _check_outputs(outputs)
    return found["missing"] + found["changed"]


def _file_name(path: str) -> str:
    return str(path or "").replace("/", "\\").rsplit("\\", 1)[-1]


def _plain_text(row: dict) -> str:
    """The end told from the record alone (no model): what was made, where."""
    title = str(row.get("title") or "背景工作")
    state = row.get("state")
    if state == CANCELLED:
        return f"背景的「{title}」已經照你說的停下來了，沒有做完。"
    if state != DONE:
        why = _for_the_owner(str(row.get("summary") or ""))[:200]
        return f"背景的「{title}」沒有完成：{why or '中途出了問題。'}"
    files = [o.get("path") for o in row.get("outputs") or [] if o.get("path")]
    if files:
        return f"背景的「{title}」做好了，檔案：" + "、".join(f"「{_file_name(p)}」（{p}）" for p in files) + "。"
    return f"背景的「{title}」做好了。"


def _deliver_row(row: dict, *, speak: bool) -> dict:
    """Tell a finished job's end where the owner will see it: the message in the
    conversation and one notice - each step once, the record updated after each. Outputs are
    checked first: a file that is gone is said to be gone, never reported as delivered work.
    Returns the record as kept after."""
    job_id = str(row.get("id") or "")
    text = str(row.get("text") or "") or _plain_text(row)
    title_word = "做好了" if row.get("state") == DONE else "沒有完成"
    found = (_check_outputs(row.get("outputs") or []) if row.get("state") == DONE
             else {"missing": [], "changed": [], "integrity": HASH_CHECKED})
    missing, changed = found["missing"], found["changed"]
    if missing or changed:
        parts = []
        if missing:
            parts.append("現在找不到 " + "、".join(f"「{_file_name(p)}」" for p in missing) + "（可能被搬走或刪掉了）")
        if changed:
            parts.append("「" + "」「".join(_file_name(p) for p in changed) + "」跟做好時不一樣了（內容被改過或換掉了），"
                         "不是當時做好的原檔")
        text = (f"背景的「{row.get('title')}」做好了，但" + "；".join(parts) + "。"
                "我沒有重新做；要的話跟我說一聲再做一次。")
        title_word = "做好了，但檔案不見了" if missing and not changed else "做好了，但檔案跟做好時不一樣"
        row = _update_row(job_id, outputs_missing=missing, outputs_changed=changed, text=text,
                          integrity=found["integrity"]) or {**row, "text": text}
    elif row.get("state") == DONE and row.get("outputs"):
        row = _update_row(job_id, integrity=found["integrity"]) or row
    attempts = int(row.get("delivery_attempts") or 0) + 1
    row = _update_row(job_id, delivery_attempts=attempts) or row
    try:
        if not row.get("message_saved"):
            from app.agent import router as _router

            _router._save_message(str(row.get("conversation_id") or ""), "assistant", text)
            row = _update_row(job_id, message_saved=True) or {**row, "message_saved": True}
        from app.runtime import notifications

        stored = notifications.add("task_done", f"背景的「{row.get('title')}」{title_word}", text,
                                   conversation_id=str(row.get("conversation_id") or ""),
                                   key=str(row.get("notice_key") or f"bgjob:{job_id}"))
        row = _update_row(job_id, delivery=QUEUED, notice_id=stored.get("id"), last_error="") or row
    except Exception as exc:  # noqa: BLE001 - kept pending: a restart or the next try tells it
        row = _update_row(job_id, last_error=type(exc).__name__[:60]) or row
        logger.warning("background job %s: end not yet stored for the owner (%s)", job_id, type(exc).__name__)
        return row
    if speak:
        try:
            from app.orb import voice_out
            from app.voice import runtime as voice_runtime

            if voice_runtime.server_may_speak():
                voice_runtime.wait_until_owner_is_quiet()
                voice_out.speak(text, after_current=True)
        except Exception:  # noqa: BLE001 - the notice stands even when nothing speaks
            pass
    return row


def redeliver_untold() -> list[str]:
    """Called once at start-up: a job that FINISHED (done / failed / stopped) and whose end
    was to be told but is not stored for the owner yet - the last run ended between the two -
    is told now, from its record. Nothing is run again; a file that is gone is said to be gone."""
    told: list[str] = []
    for row in [r for r in _load_records() if r.get("delivery") == PENDING_DELIVERY]:
        if row.get("state") not in (DONE, FAILED, CANCELLED) or row.get("id") in _JOBS:
            continue
        try:
            after = _deliver_row(row, speak=False)
            if after.get("delivery") == QUEUED:
                told.append(str(row.get("title") or ""))
        except Exception:  # noqa: BLE001 - the next start tries again
            continue
    return told


def delivery_status(job_id: str) -> dict[str, Any]:
    """Where a job and its end stand: the work (running / done / failed / cancelled /
    interrupted), whether its result is kept (outputs on disk and the text), and the notice
    (none / pending / retrying / received / read)."""
    row = next((r for r in _load_records() if r.get("id") == job_id), None)
    if row is None:
        job = _JOBS.get(job_id)
        return {"job": job.state if job else "unknown", "result_saved": False, "notice": "none"}
    notice = "none"
    if row.get("notice_key") or row.get("delivery"):
        try:
            from app.runtime import notifications

            stored = notifications.by_key(str(row.get("notice_key") or f"bgjob:{job_id}"))
            notice = stored["delivery"] if stored else ("pending" if row.get("delivery") else "none")
        except Exception:  # noqa: BLE001
            notice = "unknown"
    found = _check_outputs(row.get("outputs") or [])
    saved = (row.get("state") == DONE and row.get("outputs") is not None
             and not found["missing"] and not found["changed"])
    return {"job": row.get("state"), "result_saved": saved, "outputs_missing": found["missing"],
            "outputs_changed": found["changed"],
            "integrity": found["integrity"] if row.get("state") == DONE and row.get("outputs") else "",
            "delivery": row.get("delivery") or "", "notice": notice}


def note_interrupted_by_restart() -> list[str]:
    """Called once at start-up: jobs the last run left 「running」 were cut off by the
    restart. Each is said once and marked."""
    from app.files import atomic

    cut: list[dict] = []
    try:
        with _LOCK:
            rows = _load_records()
            for row in rows:
                if row.get("state") == RUNNING and row.get("id") not in _JOBS:
                    row["state"] = INTERRUPTED
                    row["ended_at"] = time.time()
                    cut.append(row)
            if cut:
                atomic.write_text(_records_path(), json.dumps(rows[-KEEP_RECORDS:], ensure_ascii=False, indent=1))
    except Exception:  # noqa: BLE001
        return []
    for row in cut:
        try:
            from app.runtime import notifications

            notifications.add("task_done", f"背景的「{row.get('title')}」沒有做完",
                              "小言重新啟動的時候它還在做，所以中斷了。還要的話再跟我說一次。",
                              conversation_id=str(row.get("conversation_id") or ""),
                              key=f"bgjob:{row.get('id')}:interrupted")
        except Exception:  # noqa: BLE001
            pass
    return [str(r.get("title") or "") for r in cut]


# -- what is running -------------------------------------------------------------------
def running(conversation_id: str = "", *, background_only: bool = False) -> list[Job]:
    with _LOCK:
        return [j for j in _JOBS.values() if j.state == RUNNING
                and (not conversation_id or j.conversation_id == conversation_id)
                and (j.detached or not background_only)]


def listing(conversation_id: str = "") -> list[dict]:
    """Jobs running now, and the ones that ended in the last hour, newest first."""
    now = time.time()
    with _LOCK:
        # Ended ones only when they went on behind the conversation: a tool call that ended
        # inside its own turn was answered there (a cut refused in the first second was
        # listed as 「背景的…沒有完成」, live).
        jobs = [j for j in _JOBS.values() if (not conversation_id or j.conversation_id == conversation_id)
                and (j.state == RUNNING or (j.detached and now - j.ended_at <= RECENT_S))]
    return [j.public() for j in sorted(jobs, key=lambda j: j.started_at, reverse=True)]


def _room_behind() -> bool:
    return len(running(background_only=True)) < MAX_BACKGROUND


def yield_to_background(conversation_id: str) -> str:
    """A new request arrived while a job of this conversation runs in its turn: mark it
    to be let go rather than stopped. Returns its title ("" when there is none, or no
    room behind)."""
    with _LOCK:
        # Not one that was told to stop (its turn is already waiting for it to end): 「停」
        # then a new sentence said 「放到背景繼續做」 about a film that had been stopped.
        attached = [j for j in running(conversation_id) if not j.detached and not j.stop_requested]
        if not attached or not _room_behind():
            return ""
        job = attached[-1]
        job.yield_requested = True
        return job.title


def stop_attached(conversation_id: str, *, tools: tuple = ()) -> list[str]:
    """The owner's words mean 「stop that film」 (not a new request): the jobs still held by
    their turn are marked, so the turn being superseded stops them instead of letting go.
    `tools` narrows it to the kind of job the words named."""
    with _LOCK:
        held = [j for j in running(conversation_id)
                if not j.detached and (not tools or j.tool in tools)]
        for job in held:
            job.stop_requested = True
            job.yield_requested = False
        return [j.title for j in held]


def cutting_now(conversation_id: str, tools: tuple = ()) -> list[Job]:
    """Jobs of this conversation still running, in front or behind (optionally only of `tools`)."""
    return [j for j in running(conversation_id) if not tools or j.tool in tools]


def still_running(conversation_id: str, tool: str) -> Optional[Job]:
    """A job of `tool` that goes on behind this conversation right now (the newest)."""
    going = [j for j in running(conversation_id, background_only=True) if j.tool == tool and not j.stop_requested]
    return going[-1] if going else None


def take_moved_note(conversation_id: str) -> str:
    """What was just let go on behind, to be said with the reply to the new request.

    The turn that held the film lets go within a quarter of a second of being taken over;
    a reply that is ready sooner (a fixed route answers in 0.1 s) waits that moment."""
    deadline = time.monotonic() + 0.8
    while time.monotonic() < deadline:
        with _LOCK:
            waiting = any(j.yield_requested and not j.detached and not j.done.is_set()
                          for j in _JOBS.values() if j.conversation_id == conversation_id)
        if not waiting:
            break
        time.sleep(0.05)
    with _LOCK:
        titles = _MOVED.pop(conversation_id, [])
    if not titles:
        return ""
    names = "、".join(f"「{t}」" for t in dict.fromkeys(titles))
    return f"（剛剛的{names}我放到背景繼續做，好了會通知你。）"


def cancel(conversation_id: str = "", *, job_id: str = "", match: str = "",
           tools: tuple = ()) -> list[dict]:
    """Stop background jobs: by id, by words of the title, of some tools only, or every one
    of the conversation."""
    from app.agent import cancellation

    wanted = "".join(str(match or "").split()).lower()
    stopped = []
    for job in running(conversation_id, background_only=True):
        title = "".join(job.title.split()).lower()
        if job_id and job.id != job_id:
            continue
        if tools and job.tool not in tools:
            continue
        if wanted and not job_id and wanted not in title and not any(w and w in title for w in (wanted[:4], wanted[-4:])):
            continue
        job.stop_requested = True
        cancellation.request_cancel(job.cancel_id)
        stopped.append(job.public())
    return stopped


# -- running a tool's work as a job ---------------------------------------------------
def _finish(job: Job, result: ToolResult, *, cancelled: bool) -> None:
    with _LOCK:
        job.result = result
        job.ended_at = time.time()
        # 「Stopped」 only when it did not finish: a film that was already past its last
        # frame when the stop came is done, and is told as done with its file.
        ok = bool(getattr(result, "success", False))
        job.state = DONE if ok else (CANCELLED if cancelled else FAILED)
        job.done.set()
        # Let go of, or about to be (a new request is taking the turn over: its own reply
        # will never be shown, so the end is told like any job behind).
        # ...and one that was told to stop and finished anyway: the turn said 「我停下來」
        # and its own reply is gone, so the finished film would be on disk unmentioned.
        tell = (job.detached or job.yield_requested or (job.stop_requested and ok)) and not job.told
        job.told = job.told or tell
    if tell:
        # The outcome and the files are kept, and the end marked as still to tell, BEFORE it
        # is told: a crash in between is told by the next start (redeliver_untold).
        _save_record(job, getattr(result, "summary", ""), outputs=_outputs_of(result),
                     delivery=PENDING_DELIVERY, notice_key=f"bgjob:{job.id}")
        _deliver(job)
    else:
        with _LOCK:
            rows = _load_records()
        if any(r.get("id") == job.id for r in rows):
            _save_record(job, getattr(result, "summary", ""), outputs=_outputs_of(result))


def _detach(job: Job, *, asked: bool) -> Optional[ToolResult]:
    """The turn lets go. None when the job ended in the moment between (its own result
    is then the tool's result, as if nothing had happened)."""
    with _LOCK:
        if job.done.is_set():
            return None
        job.detached = True
        scope = job.scope
        job.scope = None
        if not asked:
            # Said with the reply to the sentence that arrived - only now that the film
            # really was let go (a note written at the request outlived a film that ended
            # or was stopped in the moment between).
            _MOVED.setdefault(job.conversation_id, []).append(job.title)
    if scope is not None:
        try:
            from app.agent import progress_bus

            scope.emitter = progress_bus.NULL_EMITTER      # the turn's stream is closing
        except Exception:  # noqa: BLE001
            pass
    _save_record(job)
    logger.info("background job %s (%s) goes on behind the conversation (%s)", job.id, job.tool,
                "asked" if asked else "a new request arrived")
    return ToolResult(
        success=True, executed=True, verified=False,
        summary=(f"「{job.title}」已經在背景開始做了，還沒做好：不要說已經完成，也不要說檔案存在哪裡。"
                 "跟使用者說做好時小言會通知他，這段時間可以繼續交代別的事；想看進度就問「做到哪了」，"
                 "不要了就說「那個不要做了」。"),
        data={"background_job": job.id, "title": job.title},
        verification_evidence=["running_in_background"])


def run(tool: str, title: str, work: Callable[[], ToolResult], *, background: bool = False) -> ToolResult:
    """Run `work` (a tool's whole handler) as a job and wait for it in this turn.

    Returns its result - unless the owner asked for the background (`background`) or a
    new request arrived meanwhile, in which case the job goes on and a 「still running」
    result is returned at once. A stop stops the job."""
    from app.agent import cancellation, progress_bus, turn_context

    conversation_id = str(cancellation.active() or "")
    if not conversation_id or _in_a_routine():
        # No turn around it (a test, a direct call), or a booked run: nobody is there to be
        # told later, so the work is simply done.
        return work()
    job = Job(tool, title, conversation_id)
    owner_text, heard = turn_context.owner_text(), turn_context.heard()
    job.request = str(owner_text or "")
    job.scope = progress_bus.current_scope()

    def body() -> None:
        cancellation.start(job.cancel_id)
        cancellation.set_active(conversation_id, watch=job.cancel_id)
        turn_context.set_owner_text(owner_text)
        turn_context.set_heard(heard)
        def on_progress(message: str) -> None:
            job.progress = message
            if cancellation.is_cancelled(job.cancel_id):
                raise progress_bus.Stopped(job.title)       # the tool stops at its next report

        progress_bus.listen(on_progress)
        stopped = False
        try:
            result = work()
        except progress_bus.Stopped:
            result = results.fail("cancelled", "已經照你說的停下來了，沒有做完。")
        except Exception as exc:  # noqa: BLE001 - a crash is a failed job, said so
            logger.info("background job %s failed: %s", job.id, type(exc).__name__)
            result = results.fail("handler_exception", f"{type(exc).__name__}: {exc}")
        finally:
            stopped = cancellation.is_cancelled(job.cancel_id)
            cancellation.finish(job.cancel_id)
            cancellation.set_active(None)
        if stopped and not getattr(result, "success", False):
            # The tool's own words for a stop are its failure text (「剪輯沒有完成（Stopped）」).
            result = results.fail("cancelled", "已經照你說的停下來了，沒有做完。")
        _finish(job, result, cancelled=stopped)

    with _LOCK:
        _JOBS[job.id] = job
        for old in [k for k, j in _JOBS.items() if j.state != RUNNING and time.time() - j.ended_at > 6 * 3600]:
            _JOBS.pop(old, None)
    context = contextvars.copy_context()
    threading.Thread(target=lambda: context.run(body), name=f"xiaoyan-job-{tool}-{job.id}", daemon=True).start()

    started = time.monotonic()
    wants_background = bool(background) and _room_behind()
    while True:
        if job.done.wait(0.25):
            _tell_if_taken_over(job)
            return job.result
        if wants_background and time.monotonic() - started >= STARTS_WITHIN_S:
            let_go = _detach(job, asked=True)
            return let_go if let_go is not None else job.result
        if cancellation.active_cancelled():
            if job.yield_requested:
                let_go = _detach(job, asked=False)
                if let_go is None:
                    _tell_if_taken_over(job)
                return let_go if let_go is not None else job.result
            # A stop: the job stops with the turn that started it.
            job.stop_requested = True
            cancellation.request_cancel(job.cancel_id)
            if job.done.wait(STOP_WAIT_S):
                _tell_if_taken_over(job)
                return job.result
            return results.fail("cancelled", "已經叫它停下來，它正在收尾。")


def _tell_if_taken_over(job: Job) -> None:
    """The job ended while its turn was being taken over by a new request (the mark came
    after the job thread had looked): the turn's reply is not shown, so say it here."""
    with _LOCK:
        finished = bool(getattr(job.result, "success", False))
        tell = ((job.yield_requested or (job.stop_requested and finished))
                and not job.told and job.done.is_set())
        job.told = job.told or tell
    if tell:
        _save_record(job, getattr(job.result, "summary", ""), outputs=_outputs_of(job.result),
                     delivery=PENDING_DELIVERY, notice_key=f"bgjob:{job.id}")
        _deliver(job)


def _in_a_routine() -> bool:
    try:
        from app.runtime import proactive

        return bool(proactive.executing_routine())
    except Exception:  # noqa: BLE001
        return False


def revises_a_film_still_being_made(tool: str, payload: dict) -> Optional[ToolResult]:
    """`revise_last` while the film it means is still being made behind the conversation:
    the last FINISHED film is an older one, and the change would be made to that. Said as
    it is, with the two ways on."""
    if not (payload or {}).get("revise_last"):
        return None
    from app.agent import cancellation

    job = still_running(str(cancellation.active() or ""), tool)
    if job is None:
        return None
    return results.fail(
        "previous_film_still_running",
        f"上一支「{job.title}」還在背景做（{job.progress or '進行中'}），還沒有成品可以改。"
        "跟使用者說：等它好了再改，或是先停掉它（background_work action=cancel）再照新的要求整支重做。"
        "不要去改更早的那一支。")


def wrapped(tool: str, handler: Callable[[dict], ToolResult], title: Callable[[dict], str]):
    """The tool's handler, run as a job. `payload["background"]` asks for the background."""
    def run_as_job(payload: dict) -> ToolResult:
        return run(tool, title(payload) or tool, lambda: handler(payload),
                   background=bool((payload or {}).get("background")))

    run_as_job.__wrapped__ = handler
    return run_as_job


# -- telling the owner ---------------------------------------------------------------
def _say(job: Job, result: ToolResult) -> str:
    """The job's end in the owner's words. The tool's summary is written for the model;
    the fast model turns it into two or three sentences, and the plain facts stand in
    when it cannot (never more than the summary says)."""
    data = getattr(result, "data", None) or {}
    path = str(data.get("local_path") or "")
    name = path.replace("/", "\\").rsplit("\\", 1)[-1] if path else ""
    summary = " ".join(str(getattr(result, "summary", "") or "").split())
    if job.state == CANCELLED:
        return f"背景的「{job.title}」已經照你說的停下來了，沒有做完。"
    if not getattr(result, "success", False):
        # A failure carries its reason in error_message, not in the summary: every job
        # that failed behind the conversation said only 「中途出了問題」. What is written
        # for the model in it (which tools to use next) is cut off.
        why = " ".join(str(getattr(result, "error_message", "") or "").split())
        why = _for_the_owner(why or summary)[:200]
        return f"背景的「{job.title}」沒有完成：{why or '中途出了問題。'}"
    if job.stop_requested:
        # Told to stop, and it was already past its last frame: said as it is.
        return (f"剛剛叫停的「{job.title}」來不及停下來，已經做好了" + (f"，檔案是「{name}」。" if name else "。")
                + "不要的話跟我說，我把它丟到資源回收筒。")
    plain = f"背景的「{job.title}」做好了" + (f"，檔案是「{name}」。" if name else "。")
    try:
        from app.agent import memory_digest

        prompt = ("下面是助理在背景做完一件工作後，工具回報的結果（寫給助理看的）。請用台灣繁體中文、口語、兩到三句話直接跟對方說："
                  "做好了什麼、檔案叫什麼存在哪、有沒有要注意的事。稱呼對方用「你」，不要加稱謂。"
                  "只能用結果裡有的內容，不要加任何沒寫的東西（數字、名稱都要照結果），"
                  "不要提工具、參數或英文代號。只輸出 JSON：{\"text\": \"…\"}\n\n"
                  f"工作：{job.title}\n結果：{summary[:1500]}")
        raw = memory_digest._ask(prompt)
        text = " ".join(str(json.loads(raw).get("text") or "").split()) if raw else ""
        # The file's own name must be in it, and no number or name the result does not
        # hold (natural_reply.adds_what_was_not_there): a reply that lost the one or made
        # up the other is not used.
        from app.agent import natural_reply

        if (text and (not name or name in text) and len(text) <= 400
                and not natural_reply.adds_what_was_not_there(summary + " " + path + " " + job.title, text)):
            return "背景的工作做好了：" + text + _left_undone(job)
    except Exception:  # noqa: BLE001 - the plain facts are always there
        pass
    # What the tool decided on the owner's behalf (a habit applied, a length it could not
    # reach) is said whole; the rest of the summary is cut where it gets long.
    note = " ".join(str(data.get("owner_note") or "").split())
    facts = _for_the_owner(summary)[:240]
    return (plain + (" " + facts if facts else "") + (" " + note if note and note not in facts else "")
            + _left_undone(job))


_MORE_THAN_THE_DOWNLOAD_RE = re.compile(r"剪|翻|字幕|配音|封面|精華|短影音|逐字稿")


def _left_undone(job: Job) -> str:
    """A download let go behind the conversation was the first step of a longer request
    (「把這支 YouTube 剪成短影音」): the turn that would have gone on was taken over, and
    「下載影片做好了」 said nothing of the rest."""
    if job.tool == "video_download" and _MORE_THAN_THE_DOWNLOAD_RE.search(str(getattr(job, "request", "") or "")):
        return "（你原本還要我接著處理這支影片，現在只下載好；要繼續的話跟我說一聲。）"
    return ""


# A tool's summary is written for the model and may end with what the model should do
# next (「接著直接用 video_info／video_edit…」「回覆時提醒一句…」). Read aloud as the end of a
# job, those lines were said to the owner (review, 2026-11-12).
_FOR_THE_MODEL_RE = re.compile(r"回覆時|回覆要|回覆裡|告訴主人|提醒主人|跟主人說|revise_last|\bclips\b")


def _for_the_owner(summary: str) -> str:
    """The summary up to its first sentence that speaks to the model: one that names a
    tool or says how to reply. (A file name or a folder may hold an underscore; only a
    real tool's name counts.)"""
    try:
        from app.tools import registry

        tools = [n for n in registry.all_tool_names() if "_" in n]
    except Exception:  # noqa: BLE001
        tools = []
    kept: list[str] = []
    for sentence in re.split(r"(?<=[。！？])", summary or ""):
        if _FOR_THE_MODEL_RE.search(sentence) or any(name in sentence for name in tools):
            break
        kept.append(sentence)
    return "".join(kept).strip()


def _deliver(job: Job) -> None:
    """A job the turn let go of has ended: say so once, where the owner will see it. The
    text is composed once and kept with the record, then told step by step (_deliver_row)."""
    result = job.result
    if result is None:
        return
    try:
        if getattr(result, "success", False):
            from app.agent import loop as _loop

            _loop._track_artifacts({}, job.conversation_id, job.tool, result)
    except Exception:  # noqa: BLE001 - the file is on disk either way
        pass
    text = _say(job, result)
    if job.state == DONE:
        # Every file the job made is named (a film and its cover), not only the first.
        others = [p for p in _output_paths(result)[1:] if _file_name(p) not in text]
        if others:
            text += " 另外也做好了：" + "、".join(f"「{_file_name(p)}」" for p in others) + "。"
    row = _update_row(job.id, text=text) or {
        "id": job.id, "title": job.title, "conversation_id": job.conversation_id, "state": job.state,
        "text": text, "outputs": _outputs_of(result), "notice_key": f"bgjob:{job.id}"}
    _deliver_row(row, speak=True)
    logger.info("background job %s (%s) ended: %s", job.id, job.tool, job.state)


def note_for_turn(conversation_id: str) -> str:
    """For the loop's prompt: what is being done behind this conversation right now."""
    jobs = running(conversation_id, background_only=True)
    if not jobs:
        return ""
    lines = [f"・{j.title}（已經 {int(time.time() - j.started_at)} 秒" + (f"，目前：{j.progress}" if j.progress else "") + "）"
             for j in jobs]
    return ("背景正在做（使用者問進度、說不要做了，用 background_work 工具；這些還沒做好，不要說已經完成）：\n"
            + "\n".join(lines))
