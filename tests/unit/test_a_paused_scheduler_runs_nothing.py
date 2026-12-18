"""暫停接收新任務 must actually pause the scheduler, and a tick reports what happened.

Pause set a flag that neither the scheduler nor chat read, and the tray's pause
changed state inside the SUPERVISOR process — a different process from the server
that runs the routines — so it could never take effect. Two ticks at once ran the
same routine twice, and /api/routines/run-due called a routine whose handler raised
「executed」.
"""
from __future__ import annotations

import http.client
import io
import json
import threading

import pytest

from app.routines import runner
from app.runtime import lifecycle, proactive, supervisor, tray


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    # Never speak a result out loud from a test.
    monkeypatch.setattr(proactive, "_speak_result", lambda result: None)
    lifecycle.resume()
    yield
    lifecycle.resume()


def _one_due(monkeypatch, rid=7):
    moved = []
    monkeypatch.setattr(proactive.store, "due_routines",
                        lambda **_kw: [{"id": rid, "instruction": "唸晨報", "title": "晨報"}])
    monkeypatch.setattr(proactive.store, "advance_next_run",
                        lambda r, **_kw: moved.append(("advance", r)))
    monkeypatch.setattr(proactive.store, "mark_completed",
                        lambda r, **_kw: moved.append(("completed", r)))
    monkeypatch.setattr(runner.store, "due_routines",
                        lambda **_kw: [{"id": rid, "instruction": "唸晨報", "title": "晨報"}])
    monkeypatch.setattr(runner.store, "get_routine", lambda r: {"id": r})
    return moved


def test_a_paused_tick_runs_nothing_and_leaves_the_routine_due(monkeypatch):
    moved = _one_due(monkeypatch)
    calls = []
    lifecycle.pause()
    res = proactive.tick(lambda m, c: calls.append(m) or {"status": "done"})
    assert calls == [], "a paused 小言 starts no routine"
    assert moved == [], "and does not advance it either: it runs once the owner resumes"
    assert res["ran"] == [] and res.get("paused") is True

    lifecycle.resume()
    proactive.tick(lambda m, c: calls.append(m) or {"status": "done"})
    assert calls == ["唸晨報"]


def test_two_ticks_at_once_run_a_routine_once(monkeypatch):
    _one_due(monkeypatch)
    calls, entered, release = [], threading.Event(), threading.Event()

    def handler(message, conversation_id):
        calls.append(message)
        if len(calls) == 1:
            entered.set()
            release.wait(5)
        return {"status": "done"}

    first = threading.Thread(target=proactive.tick, args=(handler,), daemon=True)
    first.start()
    assert entered.wait(5)
    second_result = {}
    second = threading.Thread(
        target=lambda: second_result.update(proactive.tick(handler)), daemon=True)
    second.start()
    second.join(3)
    release.set()
    first.join(5)
    assert len(calls) == 1, "the overlapping tick must not run the same routine again"
    assert second_result.get("busy") is True


def test_run_due_reports_a_raising_routine_as_failed(monkeypatch):
    _one_due(monkeypatch)

    def handler(message, conversation_id):
        raise RuntimeError("boom")

    result = runner.run_due(handler)
    assert result["results"][0]["status"] == "failed"
    assert result["results"][0]["completed"] is False


def test_run_due_reports_what_actually_happened(monkeypatch):
    _one_due(monkeypatch)
    done = runner.run_due(lambda m, c: {"status": "done"})
    assert done["results"][0]["status"] == "completed"
    lifecycle.pause()
    paused = runner.run_due(lambda m, c: {"status": "done"})
    assert paused["results"][0]["status"] == "skipped"
    assert paused["results"][0]["reason"] == "paused"


class _Reply(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_the_tray_pauses_the_server_not_its_own_process(monkeypatch):
    seen = []

    def fake_urlopen(req, timeout=None):
        seen.append((req.get_method(), req.full_url))
        state = "paused" if req.full_url.endswith("/pause") else "ready"
        return _Reply(json.dumps({"ok": True, "state": state,
                                  "accepting_new_tasks": state != "paused"}).encode())

    monkeypatch.setattr(tray.urllib.request, "urlopen", fake_urlopen)
    res = tray.handle_action(tray.PAUSE)
    assert seen == [("POST", tray.SERVER_URL + "/api/runtime/pause")]
    assert res["ok"] is True and res["state"] == "paused"
    assert lifecycle.is_paused() is False, "the supervisor's own copy of the state is irrelevant"
    tray.handle_action(tray.RESUME)
    assert seen[-1] == ("POST", tray.SERVER_URL + "/api/runtime/resume")


def test_the_tray_says_so_when_the_server_cannot_be_reached(monkeypatch):
    def refuse(req, timeout=None):
        raise ConnectionRefusedError("no server")

    monkeypatch.setattr(tray.urllib.request, "urlopen", refuse)
    res = tray.handle_action(tray.PAUSE)
    assert res["ok"] is False and "state" not in res


@pytest.mark.parametrize("body_or_error", [
    b"not json at all",
    b"[1, 2, 3]",
    http.client.IncompleteRead(b"{\"ok\": tr"),
])
def test_a_garbled_health_reply_is_unhealthy_not_a_crash(monkeypatch, body_or_error):
    def fake_urlopen(url, timeout=None):
        if isinstance(body_or_error, Exception):
            raise body_or_error
        return _Reply(body_or_error)

    monkeypatch.setattr(supervisor.urllib.request, "urlopen", fake_urlopen)
    healthy, detail = supervisor._health_probe()
    assert healthy is False and detail
