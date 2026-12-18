"""Phase 2 (2026-12-07): a finished task is told, and only told - never done again.

Isolated: the test database, a records file of the test's own, a stand-in conversation and a
simulated orb client. No model, no voice, no browser, no window."""

from __future__ import annotations

import logging
import types
import uuid
from pathlib import Path

import pytest

from app.agent import background_jobs as bj
from app.runtime import notifications
from app.tools import results


@pytest.fixture
def world(monkeypatch, tmp_path):
    saved: list[tuple[str, str, str]] = []
    monkeypatch.setattr(bj, "_records_path", lambda: tmp_path / "background_jobs.json")
    from app.agent import loop as _loop
    from app.agent import memory_digest
    from app.agent import router as _router

    monkeypatch.setattr(_router, "_save_message", lambda conv, role, text: saved.append((conv, role, text)))
    monkeypatch.setattr(memory_digest, "_ask", lambda prompt: None)          # no model
    monkeypatch.setattr(_loop, "_track_artifacts", lambda *a, **k: None)
    from app.voice import runtime as voice_runtime

    monkeypatch.setattr(voice_runtime, "server_may_speak", lambda: False)
    from app.tools import registry

    def never(*a, **k):
        raise AssertionError("a finished job was run again")

    monkeypatch.setattr(registry, "dispatch", never)
    return types.SimpleNamespace(saved=saved, tmp=tmp_path)


def _film(tmp: Path) -> tuple[Path, Path]:
    mp4, png = tmp / "尾牙精華30秒.mp4", tmp / "尾牙精華30秒_封面.png"
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"x" * 4000)
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"y" * 800)
    return mp4, png


def _job(title="剪尾牙精華") -> bj.Job:
    job = bj.Job("video_edit", title, "conv-" + uuid.uuid4().hex[:6])
    job.detached = True                      # let go of: its end is told, not returned
    return job


def _result(mp4, png):
    return results.ok("影片剪好了，30 秒，存在桌面。", {"local_path": str(mp4), "extra_files": [{"local_path": str(png)}]})


def _row(job_id: str) -> dict:
    return next(r for r in bj._load_records() if r.get("id") == job_id)


# ---- the video case: kept, checked, told clearly, once ----
def test_a_finished_film_and_its_cover_are_kept_checked_and_told(world):
    mp4, png = _film(world.tmp)
    job = _job()
    bj._finish(job, _result(mp4, png), cancelled=False)
    row = _row(job.id)
    assert row["state"] == bj.DONE and row["delivery"] == bj.QUEUED
    assert [o["path"] for o in row["outputs"]] == [str(mp4), str(png)]
    assert all(o["size"] > 0 for o in row["outputs"])
    (conv, role, text), = world.saved
    assert role == "assistant" and "尾牙精華30秒.mp4" in text and "尾牙精華30秒_封面.png" in text
    stored = notifications.by_key(f"bgjob:{job.id}")
    assert stored and stored["delivery"] == "pending" and "做好了" in stored["title"]
    assert all(len(o["sha256"]) == 64 for o in row["outputs"])
    assert bj.delivery_status(job.id) == {"job": "done", "result_saved": True, "outputs_missing": [],
                                          "outputs_changed": [], "integrity": "sha256",
                                          "delivery": "queued", "notice": "pending"}


# ---- the notice's own states: stored is not delivered, delivered is not read ----
def test_stored_offered_received_and_read_are_four_different_things(world):
    mp4, png = _film(world.tmp)
    job = _job()
    bj._finish(job, _result(mp4, png), cancelled=False)
    nid = notifications.by_key(f"bgjob:{job.id}")["id"]
    offered = [n for n in notifications.list_notifications(status="unread", offer=True, limit=200) if n["id"] == nid]
    assert offered and notifications.by_key(f"bgjob:{job.id}")["delivery"] == "retrying"   # handed out, no receipt
    assert notifications.by_key(f"bgjob:{job.id}")["delivery_attempts"] == 1
    assert notifications.acknowledge(nid) and bj.delivery_status(job.id)["notice"] == "received"
    assert notifications.mark_read(nid) and bj.delivery_status(job.id)["notice"] == "read"
    assert notifications.acknowledge(nid) and bj.delivery_status(job.id)["notice"] == "read"   # never back down


# ---- a crash between finishing and telling: the next start tells it, once, and runs nothing ----
def test_a_job_finished_before_a_crash_is_told_after_the_restart(world, monkeypatch):
    mp4, png = _film(world.tmp)
    job = _job()
    monkeypatch.setattr(bj, "_deliver", lambda job: None)        # the process died right here
    bj._finish(job, _result(mp4, png), cancelled=False)
    assert _row(job.id)["delivery"] == bj.PENDING_DELIVERY and not world.saved
    assert notifications.by_key(f"bgjob:{job.id}") is None
    bj._JOBS.pop(job.id, None)                                   # a new process knows no job
    assert bj.redeliver_untold() == ["剪尾牙精華"]
    assert len(world.saved) == 1 and "尾牙精華30秒.mp4" in world.saved[0][2]
    assert _row(job.id)["delivery"] == bj.QUEUED
    assert bj.redeliver_untold() == [] and len(world.saved) == 1  # a second start: nothing again


# ---- a delivery cut off half way is finished later without doing the work again ----
def test_a_delivery_that_failed_is_tried_again_without_redoing_the_work(world, monkeypatch):
    mp4, png = _film(world.tmp)
    job = _job()
    real_add = notifications.add
    monkeypatch.setattr(notifications, "add", lambda *a, **k: (_ for _ in ()).throw(OSError("db locked")))
    bj._finish(job, _result(mp4, png), cancelled=False)
    row = _row(job.id)
    assert row["delivery"] == bj.PENDING_DELIVERY and row["last_error"] == "OSError" and row["message_saved"]
    monkeypatch.setattr(notifications, "add", real_add)
    bj._JOBS.pop(job.id, None)
    assert bj.redeliver_untold() == ["剪尾牙精華"]
    assert len(world.saved) == 1                                 # the message was not saved twice
    assert _row(job.id)["delivery"] == bj.QUEUED and _row(job.id)["delivery_attempts"] == 2


# ---- the same notice is stored once, and a client shows it once ----
def test_one_key_is_one_notice():
    key = "bgjob:" + uuid.uuid4().hex
    a = notifications.add("task_done", "做好了", "x", key=key)
    b = notifications.add("task_done", "做好了", "x", key=key)
    assert a["id"] == b["id"] and b.get("existing") is True


def test_the_orb_shows_a_notice_once_however_often_it_is_handed_over(monkeypatch):
    import time as _time

    from app.orb import app as orb
    from app.orb.app import Orb

    added, acked = [], []
    monkeypatch.setattr(orb, "_ack_notification", lambda nid: acked.append(nid) or True)
    fake = types.SimpleNamespace(
        panel=types.SimpleNamespace(_add=lambda who, text: added.append((who, text))),
        _seen_notifications=set(), _shown_unread_notifications=set(),
        _trim_seen_notifications=lambda: None, _save_state=lambda: None, _call_the_owner=lambda: None)
    notice = {"id": 9001, "kind": "task_done", "title": "背景的「剪片」做好了", "body": "檔案是「a.mp4」。"}
    Orb._show_notifications(fake, [notice])
    Orb._show_notifications(fake, [notice, dict(notice)])
    for _ in range(50):
        if acked:
            break
        _time.sleep(0.02)
    assert len(added) == 1 and acked == [9001] and fake._shown_unread_notifications == {9001}


def test_a_receipt_that_did_not_get_through_is_sent_again(monkeypatch):
    import time as _time

    from app.orb import app as orb

    queued = []
    host = types.SimpleNamespace(_unacked_notifications=set(), after=lambda ms, fn: queued.append(fn))
    monkeypatch.setattr(orb, "_ack_notification", lambda nid: False)
    orb._ack_in_background(host, 77)
    for _ in range(50):
        if queued:
            break
        _time.sleep(0.02)
    queued[0]()
    assert host._unacked_notifications == {77}


# ---- the orb asks again for a reply the connection lost, until it comes ----
def test_a_lost_reply_is_fetched_when_it_is_ready_and_only_then(monkeypatch, tmp_path):
    from app.orb import app as orb

    monkeypatch.setattr(orb, "_LOST_FILE", str(tmp_path / "lost.json"))
    orb.remember_lost_reply("req-1", "orb")
    answers = {"req-1": {"status": "pending", "result": None}}
    ask = lambda rid, conv: answers[rid]                         # noqa: E731
    assert orb.fetch_lost_replies(ask=ask) == []                 # still running: kept
    answers["req-1"] = {"status": "completed", "result": {"display_text": "影片剪好了，檔案是「a.mp4」。"}}
    got = orb.fetch_lost_replies(ask=ask)
    assert [g["text"] for g in got] == ["影片剪好了，檔案是「a.mp4」。"]
    assert orb.fetch_lost_replies(ask=ask) == []                 # told once


def test_a_lost_reply_the_server_no_longer_knows_is_said_honestly(monkeypatch, tmp_path):
    from app.orb import app as orb

    monkeypatch.setattr(orb, "_LOST_FILE", str(tmp_path / "lost.json"))
    orb.remember_lost_reply("req-2", "orb")
    got = orb.fetch_lost_replies(ask=lambda rid, conv: {"status": "not_found", "result": None})
    assert got and got[0]["lost"] and "找不到" in got[0]["text"]


def test_an_unreachable_server_keeps_the_lost_reply(monkeypatch, tmp_path):
    from app.orb import app as orb

    monkeypatch.setattr(orb, "_LOST_FILE", str(tmp_path / "lost.json"))
    orb.remember_lost_reply("req-3", "orb")

    def down(rid, conv):
        raise OSError("refused")

    assert orb.fetch_lost_replies(ask=down) == []
    assert [r["request_id"] for r in orb._lost_load()] == ["req-3"]


# ---- an output that is gone is never reported as delivered work ----
def test_a_film_deleted_before_it_was_told_is_said_to_be_gone(world, monkeypatch):
    mp4, png = _film(world.tmp)
    job = _job()
    monkeypatch.setattr(bj, "_deliver", lambda job: None)
    bj._finish(job, _result(mp4, png), cancelled=False)
    mp4.unlink()
    bj._JOBS.pop(job.id, None)
    bj.redeliver_untold()
    text = world.saved[-1][2]
    assert "找不到" in text and "尾牙精華30秒.mp4" in text and "沒有重新做" in text
    assert "不見了" in notifications.by_key(f"bgjob:{job.id}")["title"]
    status = bj.delivery_status(job.id)
    assert status["result_saved"] is False and status["outputs_missing"] == [str(mp4)]


def test_a_failed_job_is_told_as_failed():
    row = {"id": "x1", "title": "剪片", "state": bj.FAILED, "summary": "找不到素材資料夾。"}
    assert bj._plain_text(row).startswith("背景的「剪片」沒有完成")


# ---- the log goes on when a rollover cannot rename the file ----
def test_a_held_log_file_loses_no_record(tmp_path, monkeypatch):
    from app.logging_setup import SafeRotatingFileHandler

    path = tmp_path / "app.log"
    h = SafeRotatingFileHandler(path, maxBytes=300, backupCount=2, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(message)s"))

    def held(source, dest):
        raise PermissionError(32, "being used by another process")

    h.rotate = held
    h.RETRY_S = 0.0                      # every record tries again (in use: once a minute)
    log = logging.getLogger("test.held." + uuid.uuid4().hex)
    log.propagate = False
    log.addHandler(h)
    for i in range(120):
        log.warning("record %03d %s", i, "x" * 20)
    h.close()
    written = "".join(p.read_text(encoding="utf-8") for p in tmp_path.glob("app*.log"))
    assert all(f"record {i:03d}" in written for i in range(120))
    assert h.rollover_failures >= 1
    assert any(".log" in p.name and p.name != "app.log" for p in tmp_path.glob("app*.log"))  # moved on


def test_a_free_log_file_still_rotates(tmp_path):
    from app.logging_setup import SafeRotatingFileHandler

    path = tmp_path / "app.log"
    h = SafeRotatingFileHandler(path, maxBytes=200, backupCount=2, encoding="utf-8")
    log = logging.getLogger("test.free." + uuid.uuid4().hex)
    log.propagate = False
    log.addHandler(h)
    for i in range(40):
        log.warning("line %d %s", i, "y" * 20)
    h.close()
    assert (tmp_path / "app.log.1").exists() and h.rollover_failures == 0


def _a_ball(tmp_path, monkeypatch, *, read_ok=True):
    """The parts of the ball that show a notice, keep its state and mark it read - with the
    real state file in a temporary folder."""
    from app.orb import app as orb
    from app.orb.app import Orb

    monkeypatch.setattr(orb, "_DATA", str(tmp_path))
    monkeypatch.setattr(orb, "_STATE_FILE", str(tmp_path / "orb_state.json"))
    monkeypatch.setattr(orb, "_monitor_rect", lambda *a, **k: (0, 0, 1920, 1080))
    monkeypatch.setattr(orb, "_ack_notification", lambda nid: True)
    read: list = []
    monkeypatch.setattr(orb, "_read_notification", lambda nid: read.append(nid) or read_ok)
    queued: list = []

    def make():
        ball = types.SimpleNamespace(
            _x=10, _y=10, _mode="normal", name="小言", voice=False, _voice_standby=False, _remote_control=False,
            panel=types.SimpleNamespace(_add=lambda who, text: None), _call_the_owner=lambda: None,
            _unacked_notifications=set(), winfo_screenwidth=lambda: 1920, winfo_screenheight=lambda: 1080,
            after=lambda ms, fn: queued.append(fn))
        ball._save_state = lambda: Orb._save_state(ball)
        ball._trim_seen_notifications = lambda: None
        st = Orb._load_state(ball)
        ball._seen_notifications = set(st.get("seen_notifications") or [])
        ball._shown_unread_notifications = set(st.get("shown_unread_notifications") or [])
        return ball

    return make, read, queued


def _settle(read, n):
    import time as _time

    for _ in range(100):
        if len(read) >= n:
            return
        _time.sleep(0.02)


def test_a_notice_shown_before_the_ball_restarted_is_read_when_the_owner_opens_the_panel(tmp_path, monkeypatch):
    """Integrated acceptance, 2026-12-08 (item 7): the first ball showed the notice and was
    restarted; the owner opened the new ball's panel and the notice stayed unread - the new ball
    had nothing to mark. Shown-and-unread is kept in the ball's state file."""
    from app.orb.app import Orb

    make, read, _ = _a_ball(tmp_path, monkeypatch)
    first = make()
    Orb._show_notifications(first, [{"id": 41, "kind": "task_done", "title": "做好了", "body": "a.mp4"}])
    second = make()                                       # the ball restarted
    assert second._shown_unread_notifications == {41} and read == []   # not read before the owner opens it
    Orb._show_notifications(second, [{"id": 41, "kind": "task_done", "title": "做好了", "body": "a.mp4"}])
    assert read == []                                     # not shown twice, not marked by showing
    Orb._mark_notices_read(second)                        # the owner opens the panel
    _settle(read, 1)
    assert read == [41]
    assert make()._shown_unread_notifications == set()    # and it stays read after another restart


def test_a_read_mark_the_server_did_not_take_is_kept_for_the_next_opening(tmp_path, monkeypatch):
    from app.orb.app import Orb

    make, read, queued = _a_ball(tmp_path, monkeypatch, read_ok=False)
    ball = make()
    Orb._show_notifications(ball, [{"id": 7, "kind": "task_done", "title": "做好了", "body": ""}])
    Orb._mark_notices_read(ball)
    _settle(read, 1)
    for _ in range(100):
        if queued:
            break
        __import__("time").sleep(0.02)
    queued[0]()
    assert ball._shown_unread_notifications == {7} and make()._shown_unread_notifications == {7}
