"""2026-12-07: a finished job's files are checked by their SHA-256 before they are told, and a
request the ball sent is kept on disk before it leaves - so a ball that crashes, is closed or
loses the line asks for that one result again and never sends the work twice.

Isolated: the test database, records and journal files of the test's own, a local stand-in
server. Child processes are started and ended by the test itself. No model, no voice, no
window, no network beyond this computer."""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import subprocess
import sys
import threading
import time
import types
import uuid
from pathlib import Path

import pytest

from app.agent import background_jobs as bj
from app.runtime import notifications
from app.tools import results

ROOT = Path(__file__).resolve().parents[2]


# ======================================================================================
# Part 1 - outputs checked by SHA-256
# ======================================================================================

@pytest.fixture
def world(monkeypatch, tmp_path):
    saved: list[tuple[str, str, str]] = []
    monkeypatch.setattr(bj, "_records_path", lambda: tmp_path / "background_jobs.json")
    from app.agent import loop as _loop
    from app.agent import router as _router

    monkeypatch.setattr(_router, "_save_message", lambda conv, role, text: saved.append((conv, role, text)))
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
    mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + os.urandom(6000))
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + os.urandom(900))
    return mp4, png


def _finished_not_told(world, monkeypatch):
    """A film and its cover finished; the process ended before telling (as in a crash)."""
    mp4, png = _film(world.tmp)
    job = bj.Job("video_edit", "剪尾牙精華", "conv-" + uuid.uuid4().hex[:6])
    job.detached = True
    monkeypatch.setattr(bj, "_deliver", lambda job: None)          # the crash: nothing told
    bj._finish(job, results.ok("影片剪好了。", {"local_path": str(mp4),
                                              "extra_files": [{"local_path": str(png)}]}), cancelled=False)
    bj._JOBS.pop(job.id, None)
    return job, mp4, png


def _same_size_other_bytes(path: Path) -> None:
    raw = path.read_bytes()
    path.write_bytes(raw[:-4] + bytes(b ^ 0xFF for b in raw[-4:]))
    assert len(path.read_bytes()) == len(raw)


def test_each_output_is_kept_with_its_path_size_and_sha256(world, monkeypatch):
    job, mp4, png = _finished_not_told(world, monkeypatch)
    row = next(r for r in bj._load_records() if r["id"] == job.id)
    for o, f in zip(row["outputs"], (mp4, png)):
        assert o["path"] == str(f) and o["size"] == f.stat().st_size
        assert o["sha256"] == hashlib.sha256(f.read_bytes()).hexdigest()


def test_a_film_changed_but_the_same_size_is_not_told_as_the_original(world, monkeypatch):
    job, mp4, png = _finished_not_told(world, monkeypatch)
    _same_size_other_bytes(mp4)
    bj.redeliver_untold()
    text = world.saved[-1][2]
    assert "尾牙精華30秒.mp4" in text and "不一樣" in text and "沒有重新做" in text
    assert "尾牙精華30秒_封面.png" not in text.split("但")[1]          # the cover is fine
    note = notifications.by_key(f"bgjob:{job.id}")
    assert "不一樣" in note["title"]
    status = bj.delivery_status(job.id)
    assert status["result_saved"] is False and status["outputs_changed"] == [str(mp4)]
    assert status["outputs_missing"] == [] and status["integrity"] == "sha256"


def test_of_several_outputs_only_the_changed_one_is_named(world, monkeypatch):
    job, mp4, png = _finished_not_told(world, monkeypatch)
    _same_size_other_bytes(png)
    bj.redeliver_untold()
    text = world.saved[-1][2]
    problem = text.split("但", 1)[1]
    assert "尾牙精華30秒_封面.png" in problem and "尾牙精華30秒.mp4" not in problem
    assert bj.delivery_status(job.id)["outputs_changed"] == [str(png)]


def test_a_missing_and_a_changed_output_are_both_said(world, monkeypatch):
    job, mp4, png = _finished_not_told(world, monkeypatch)
    mp4.unlink()
    _same_size_other_bytes(png)
    bj.redeliver_untold()
    text = world.saved[-1][2]
    assert "找不到 「尾牙精華30秒.mp4」" in text and "尾牙精華30秒_封面.png" in text and "不一樣" in text


def test_an_old_record_without_a_hash_is_told_but_never_called_hash_checked(world):
    mp4, png = _film(world.tmp)
    rows = [{"id": "old1", "tool": "video_edit", "title": "舊的剪輯", "conversation_id": "c-old",
             "state": bj.DONE, "delivery": bj.PENDING_DELIVERY, "notice_key": "bgjob:old1",
             "outputs": [{"path": str(mp4), "size": mp4.stat().st_size},
                         {"path": str(png), "size": png.stat().st_size}]}]
    (world.tmp / "background_jobs.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    assert bj.redeliver_untold() == ["舊的剪輯"]
    row = next(r for r in bj._load_records() if r["id"] == "old1")
    assert row["integrity"] == "size_only" and row["delivery"] == bj.QUEUED
    status = bj.delivery_status("old1")
    assert status["integrity"] == "size_only" and status["result_saved"] is True
    # A same-size change in such an old record cannot be seen - and is not claimed to be.
    assert bj._check_outputs(row["outputs"])["integrity"] == "size_only"


def test_a_large_file_is_hashed_a_piece_at_a_time(tmp_path, monkeypatch):
    big = tmp_path / "big.mp4"
    big.write_bytes(os.urandom(300_000))
    sizes: list[int] = []
    real_open = open

    class Spy:
        def __init__(self, f):
            self.f = f

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.f.close()

        def read(self, n=-1):
            sizes.append(n)
            return self.f.read(n)

    monkeypatch.setattr(bj, "HASH_CHUNK", 64_000)
    import builtins

    monkeypatch.setattr(builtins, "open", lambda p, mode="r", *a, **k:
                        Spy(real_open(p, mode, *a, **k)) if str(p) == str(big) else real_open(p, mode, *a, **k))
    digest = bj._sha256_of(str(big))
    monkeypatch.undo()
    assert digest == hashlib.sha256(big.read_bytes()).hexdigest()
    assert sizes and all(n == 64_000 for n in sizes) and len(sizes) >= 5   # never read(-1)


def test_a_failed_notice_is_retried_without_running_the_film_again(world, monkeypatch):
    job, mp4, png = _finished_not_told(world, monkeypatch)
    real_add = notifications.add
    monkeypatch.setattr(notifications, "add", lambda *a, **k: (_ for _ in ()).throw(OSError("db locked")))
    bj.redeliver_untold()
    row = next(r for r in bj._load_records() if r["id"] == job.id)
    assert row["delivery"] == bj.PENDING_DELIVERY and row["last_error"]
    monkeypatch.setattr(notifications, "add", real_add)
    bj.redeliver_untold()
    row = next(r for r in bj._load_records() if r["id"] == job.id)
    assert row["delivery"] == bj.QUEUED            # registry.dispatch would have raised: never re-run


# ======================================================================================
# Part 2 - the ball's request journal
# ======================================================================================

@pytest.fixture
def ball(monkeypatch, tmp_path):
    from app.orb import app as orb
    from app.orb import request_journal

    monkeypatch.setattr(orb, "_LOST_FILE", str(tmp_path / "pending_requests.json"))
    monkeypatch.setattr(orb, "_OLD_LOST_FILE", str(tmp_path / "lost_replies.json"))
    request_journal._LIVE.clear()
    yield orb
    request_journal._LIVE.clear()


def _restart_ball():
    """A new ball process: nobody is waiting on anything any more."""
    from app.orb import request_journal

    request_journal._LIVE.clear()


def test_the_request_id_is_on_disk_before_the_request_leaves(ball, monkeypatch):
    seen_on_disk = {}

    def send_once(message, conv_id, *, request_id="", **kw):
        seen_on_disk["rows"] = json.loads(Path(ball._LOST_FILE).read_text(encoding="utf-8"))
        return {"display": "好", "request_id": request_id}

    monkeypatch.setattr(ball, "_post_chat_stream_once", send_once)
    reply = ball._post_chat_stream("我的密碼是 abc12345，幫我記帳", "orb", request_id="rq-1")
    rows = seen_on_disk["rows"]
    assert [r["request_id"] for r in rows] == ["rq-1"] and rows[0]["state"] == "sending"
    # Nothing but the id, the conversation, when and how far: never the message, never a token.
    assert set(rows[0]) == {"request_id", "conversation_id", "state", "since"}
    assert "abc12345" not in Path(ball._LOST_FILE).read_text(encoding="utf-8")
    assert reply["request_id"] == "rq-1"


def test_crash_before_the_server_got_it_is_said_and_never_resent(ball):
    ball.note_request_sent("rq-before", "orb")                     # ... and the ball died
    _restart_ball()
    asked = []
    got = ball.fetch_lost_replies(ask=lambda rid, conv: asked.append(rid) or {"status": "not_found"})
    assert asked == ["rq-before"] and got[0]["lost"]
    assert "主程式沒有收到" in got[0]["text"] and "沒有重新送出" in got[0]["text"]


def test_crash_while_the_server_works_is_followed_until_it_is_done(ball):
    ball.note_request_sent("rq-mid", "orb")
    ball.note_request_accepted("rq-mid")                           # ... and the ball died
    _restart_ball()
    state = {"status": "pending", "result": None}
    assert ball.fetch_lost_replies(ask=lambda rid, conv: state) == []
    assert [r["request_id"] for r in ball._lost_load()] == ["rq-mid"]   # still followed
    state.update(status="completed", result={"display_text": "週報做好了。"})
    got = ball.fetch_lost_replies(ask=lambda rid, conv: state)
    assert [g["text"] for g in got] == ["週報做好了。"]


def test_crash_after_the_server_finished_shows_the_answer_once(ball):
    ball.note_request_sent("rq-after", "orb")
    ball.note_request_accepted("rq-after")
    _restart_ball()
    done = {"status": "completed", "result": {"display_text": "已經整理好 12 張發票。"}}
    first = ball.fetch_lost_replies(ask=lambda rid, conv: done)
    assert len(first) == 1
    assert ball.fetch_lost_replies(ask=lambda rid, conv: done) == []      # being shown: not twice
    ball.finish_lost_replies([first[0]["request_id"]])
    _restart_ball()
    assert ball.fetch_lost_replies(ask=lambda rid, conv: done) == []      # shown: gone for good
    assert ball._lost_load() == []


def test_a_crash_while_showing_it_shows_it_again_after_the_restart(ball):
    ball.note_request_sent("rq-show", "orb")
    _restart_ball()
    done = {"status": "completed", "result": {"display_text": "好了。"}}
    assert len(ball.fetch_lost_replies(ask=lambda rid, conv: done)) == 1
    _restart_ball()                                  # died before it was on screen
    assert len(ball.fetch_lost_replies(ask=lambda rid, conv: done)) == 1


def test_an_expired_or_interrupted_result_is_said_honestly(ball):
    ball.note_request_sent("rq-old", "orb")
    ball.note_request_accepted("rq-old")
    ball.note_request_sent("rq-cut", "orb")
    ball.note_request_accepted("rq-cut")
    _restart_ball()
    answers = {"rq-old": {"status": "not_found"}, "rq-cut": {"status": "interrupted"}}
    got = {g["request_id"]: g for g in ball.fetch_lost_replies(ask=lambda rid, conv: answers[rid])}
    assert got["rq-old"]["lost"] and "過期" in got["rq-old"]["text"] and "沒有重新執行" in got["rq-old"]["text"]
    assert got["rq-cut"]["lost"] and "中斷" in got["rq-cut"]["text"] and "沒有重新執行" in got["rq-cut"]["text"]


def test_recovering_many_times_never_sends_the_work_again(ball, monkeypatch):
    sent = []
    monkeypatch.setattr(ball, "_post_chat_stream_once", lambda *a, **k: sent.append(a) or {})
    monkeypatch.setattr(ball, "_post_chat", lambda *a, **k: sent.append(a) or {})
    ball.note_request_sent("rq-many", "orb")
    for _ in range(5):
        _restart_ball()
        ball.fetch_lost_replies(ask=lambda rid, conv: {"status": "pending"})
    assert sent == []


def test_the_answer_shown_live_is_not_shown_again_by_the_poller(ball, monkeypatch):
    monkeypatch.setattr(ball, "_post_chat_stream_once",
                        lambda m, c, *, request_id="", **k: {"display": "好", "request_id": request_id})
    reply = ball._post_chat_stream("嗨", "orb", request_id="rq-live")
    # While the thread that sent it is showing it, the poller leaves it alone...
    assert ball.fetch_lost_replies(ask=lambda rid, conv: {"status": "completed",
                                                          "result": {"display_text": "好"}}) == []
    ball.note_request_handled(reply)                 # ...and once shown, the row is gone.
    _restart_ball()
    assert ball._lost_load() == []


def test_a_reply_that_only_says_the_line_dropped_keeps_its_row(ball):
    ball.remember_lost_reply("rq-drop", "orb")
    ball.note_request_handled({"request_id": "rq-drop", "awaiting_recovery": True, "display": "連線中斷"})
    assert [r["request_id"] for r in ball._lost_load()] == ["rq-drop"]


def test_the_panel_forgets_the_row_only_after_showing_it(ball, monkeypatch):
    shown = []
    ball.note_request_sent("rq-panel", "orb")
    monkeypatch.setattr(ball.ChatPanel, "_reply_now", lambda self, reply, seq=None: shown.append(reply))
    ball.ChatPanel._reply(object(), {"request_id": "rq-panel", "display": "好"})
    assert shown and ball._lost_load() == []

    ball.note_request_sent("rq-broken", "orb")

    def broken(self, reply, seq=None):
        raise RuntimeError("draw failed")

    monkeypatch.setattr(ball.ChatPanel, "_reply_now", broken)
    with pytest.raises(RuntimeError):
        ball.ChatPanel._reply(object(), {"request_id": "rq-broken", "display": "好"})
    # Not shown: the row stays, and the poller (not the dead thread) shows it.
    done = {"status": "completed", "result": {"display_text": "好"}}
    assert [g["request_id"] for g in ball.fetch_lost_replies(ask=lambda r, c: done)] == ["rq-broken"]


def test_the_first_versions_list_is_taken_over(ball):
    Path(ball._OLD_LOST_FILE).write_text(json.dumps([{"request_id": "rq-v1", "conversation_id": "orb",
                                                      "since": time.time()}]), encoding="utf-8")
    got = ball.fetch_lost_replies(ask=lambda rid, conv: {"status": "completed",
                                                         "result": {"display_text": "舊的結果"}})
    assert [g["text"] for g in got] == ["舊的結果"] and not Path(ball._OLD_LOST_FILE).exists()


# ---- a write cut off half way ----
def test_a_write_cut_off_half_way_leaves_the_old_list_readable(tmp_path, monkeypatch):
    from app.orb import request_journal as rj

    j = rj.Journal(tmp_path / "p.json")
    j.begin("a", "orb")
    rj._LIVE.clear()
    # A temporary file left by a write that never finished is ignored.
    (tmp_path / "p.json.tmp-dead").write_text('[{"request_id": "b", "sta', encoding="utf-8")
    assert [r["request_id"] for r in j.rows()] == ["a"]
    # The swap itself failing: the old list stays whole.
    monkeypatch.setattr(rj.os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("power cut")))
    assert j.begin("c", "orb") is False
    monkeypatch.undo()
    assert [r["request_id"] for r in j.rows()] == ["a"]
    rj._LIVE.clear()


def test_a_damaged_list_is_read_from_its_copy_or_set_aside(tmp_path):
    from app.orb import request_journal as rj

    j = rj.Journal(tmp_path / "p.json")
    j.begin("a", "orb")
    (tmp_path / "p.json").write_text('[{"request_id": "a", "st', encoding="utf-8")     # damaged
    assert [r["request_id"] for r in j.rows()] == ["a"]                              # from the copy
    (tmp_path / "p.json.bak").write_text("{{{", encoding="utf-8")
    assert j.rows() == []                                                            # neither: empty
    assert list(tmp_path.glob("p.json.broken-*"))                                    # kept, not deleted
    rj._LIVE.clear()


# ---- the server: pending, done, interrupted ----
def test_the_server_tells_a_request_cut_off_by_a_restart_from_one_still_running():
    from app.api import chat_idempotency as ci

    ci.reset_for_tests(clear_persistent=True)
    mode, _e = ci.claim("srv-1", "orb\x1f做週報\x1flocal\x1ffast")
    assert mode == "owner"
    assert ci.lookup("srv-1")["status"] == "pending"
    ci.abandon("srv-1", preserve=True)                   # the client went away; the work goes on
    assert ci.lookup("srv-1")["status"] == "pending"
    ci.complete("srv-1", {"display_text": "做好了"})
    assert ci.lookup("srv-1")["status"] == "completed"
    ci.claim("srv-2", "orb\x1f做月報\x1flocal\x1ffast")
    ci.reset_for_tests()                                 # the server process restarted
    assert ci.lookup("srv-2")["status"] == "interrupted"
    ci.reset_for_tests(clear_persistent=True)


# ======================================================================================
# Part 3 - real ball processes ended before, during and after sending
# ======================================================================================

class _Server:
    """A local stand-in for the 小言 server: counts every request it is SENT, and answers
    /api/chat/result from what it holds."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.results: dict[str, dict] = {}
        self.release = threading.Event()
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                rid = body.get("request_id", "")
                outer.sent.append(rid)
                outer.results[rid] = {"status": "pending", "result": None}
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b'data: {"event": "accepted"}\n\n')
                self.wfile.flush()
                outer.release.wait(20)                     # the work takes a while
                outer.results[rid] = {"status": "completed", "result": {"display_text": "工作完成：" + rid}}
                try:
                    self.wfile.write(b'data: {"event": "result", "result": {"display_text": "done"}}\n\n')
                except OSError:
                    pass

            def do_GET(self):  # noqa: N802
                from urllib.parse import parse_qs, urlparse

                rid = (parse_qs(urlparse(self.path).query).get("request_id") or [""])[0]
                raw = json.dumps(outer.results.get(rid, {"status": "not_found", "result": None})).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *a):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def ask(self, rid, conv):
        return self.results.get(rid, {"status": "not_found", "result": None})


_CHILD = r"""
import os, sys, threading, time
sys.path.insert(0, {root!r})
from app.orb import app as orb
orb._LOST_FILE = {journal!r}
orb.BACKEND = {backend!r}
when, rid = {when!r}, {rid!r}
if when == "before":
    orb.note_request_sent(rid, "orb")       # written ... and the ball is killed before sending
    os._exit(9)
threading.Thread(target=lambda: orb._post_chat_stream("幫我做週報", "orb", request_id=rid), daemon=True).start()
deadline = time.time() + 15
while time.time() < deadline:
    rows = orb._lost_load()
    if rows and rows[0].get("state") == "accepted":
        break
    time.sleep(0.05)
os._exit(9)                                  # killed while the server works
"""


def _run_ball(tmp_path: Path, server: _Server, when: str, rid: str) -> int:
    code = _CHILD.format(root=str(ROOT), journal=str(tmp_path / "pending_requests.json"),
                         backend=server.url, when=when, rid=rid)
    env = {**os.environ, "XIAOYAN_DATA_ROOT": str(tmp_path / "child_data")}
    p = subprocess.run([sys.executable, "-X", "utf8", "-c", code], env=env, timeout=60,
                       capture_output=True, text=True)
    return p.returncode


@pytest.mark.parametrize("when", ["before", "during", "after"])
def test_a_ball_killed_before_during_or_after_sending_recovers_without_resending(ball, tmp_path, when):
    server = _Server()
    rid = f"proc-{when}"
    if when == "after":
        server.release.set()                     # the server finishes quickly
    rc = _run_ball(tmp_path, server, when, rid)
    assert rc == 9                               # the ball process really was killed
    rows = json.loads((tmp_path / "pending_requests.json").read_text(encoding="utf-8"))
    assert [r["request_id"] for r in rows] == [rid]
    _restart_ball()                              # this process plays the ball started again
    if when == "before":
        assert server.sent == []
        got = ball.fetch_lost_replies(ask=server.ask)
        assert got and got[0]["lost"] and "沒有重新送出" in got[0]["text"]
        ball.finish_lost_replies([rid])
    else:
        assert rows[0]["state"] == "accepted"
        if when == "during":
            assert ball.fetch_lost_replies(ask=server.ask) == []          # still running: followed
            server.release.set()
            time.sleep(0.5)
            _restart_ball()
        deadline = time.time() + 10
        got = []
        while not got and time.time() < deadline:
            got = ball.fetch_lost_replies(ask=server.ask)
            time.sleep(0.2)
        assert [g["text"] for g in got] == [f"工作完成：{rid}"]
        ball.finish_lost_replies([rid])
    assert server.sent.count(rid) == (0 if when == "before" else 1)       # never sent twice
    _restart_ball()
    assert ball.fetch_lost_replies(ask=server.ask) == []                   # told once
    server.srv.shutdown()


def test_a_damaged_list_and_copy_are_set_aside_once_not_warned_about_at_every_poll(tmp_path, caplog):
    """Integrated acceptance, 2026-12-08: the damaged copy stayed in place and the ball wrote the
    same warning every 16 s for as long as it ran. Each damaged file is set aside once (renamed,
    its bytes kept), and the next write puts a good list and copy back."""
    import logging

    from app.orb import request_journal as rj

    j = rj.Journal(tmp_path / "p.json")
    (tmp_path / "p.json").write_text('[{"request_id": "a", "st', encoding="utf-8")
    (tmp_path / "p.json.bak").write_text("{{{not json", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="app.orb.request_journal"):
        for _ in range(5):                                       # five polls
            assert j.rows() == []
    warned = [r for r in caplog.records if "unreadable" in r.getMessage()]
    assert len(warned) == 2                                      # once per damaged file
    aside = sorted(p.name for p in tmp_path.glob("*.broken-*"))
    assert len(aside) == 2 and any(n.startswith("p.json.bak.broken-") for n in aside)
    kept = {p.read_text(encoding="utf-8") for p in tmp_path.glob("*.broken-*")}
    assert kept == {'[{"request_id": "a", "st', "{{{not json"}  # the evidence, byte for byte
    j.begin("b", "orb")
    assert [r["request_id"] for r in j.rows()] == ["b"] and (tmp_path / "p.json.bak").exists()
    rj._LIVE.clear()
