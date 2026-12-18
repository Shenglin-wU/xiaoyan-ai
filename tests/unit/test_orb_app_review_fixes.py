"""Confirmed orb bugs from the review (2026-09-24): updater, voice ids, the Tk thread,
voiceprint liveness, interrupts, closed windows, the phone relay.

Every orb here is a stand-in carrying only what the method under test reads: no Tk
window is opened, no network is called, nothing is spoken.
"""
from __future__ import annotations

import threading
import time
from types import MethodType, SimpleNamespace

import pytest

import app.orb.app as orb_app
from app.orb import problem_report_dialog as prd
from app.orb import relay_client as R
from app.orb import updater
from app.orb.app import Orb


def _wait_for(pred, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


# ── 7. the updater always answers ───────────────────────────────────────────────

def test_a_download_that_cannot_be_saved_is_reported_not_raised(tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "_trusted_update_info", lambda info: (info, {"ok": True}))
    blocked = tmp_path / "file-not-folder"
    blocked.write_text("x", encoding="utf-8")        # mkdir under a file fails
    out = updater.download_installer(
        {"download_url": "https://example.invalid/setup.exe"}, blocked / "sub")
    assert out["ok"] is False and out["reason"].startswith("save_failed")
    assert "磁碟" in updater.friendly_update_error(out["reason"])


class _UpdateOrb:
    _start_update_download = Orb._start_update_download
    _handle_update_download_result = Orb._handle_update_download_result
    _call_the_owner = Orb._call_the_owner

    def __init__(self):
        self._update_download_active = False
        self.events = []
        self.panel = SimpleNamespace(lines=[], shown=0, where="withdrawn")
        self.panel._add = lambda tag, text: self.panel.lines.append(text)
        self.panel.state = lambda: self.panel.where

        def _show():
            self.panel.shown += 1
            self.panel.where = "normal"

        self.panel.show_without_focus = _show

    def _post_update_event(self, kind, **payload):
        self.events.append((kind, payload))


def test_a_crashing_download_posts_a_result_and_frees_the_next_try(monkeypatch):
    monkeypatch.setattr(orb_app.updater, "download_and_launch",
                        lambda *a, **k: (_ for _ in ()).throw(PermissionError("locked")))
    monkeypatch.setattr(orb_app.threading, "Thread",
                        lambda target, daemon=True: SimpleNamespace(start=target))
    o = _UpdateOrb()
    o._start_update_download({"version": "9.9.9"}, "9.9.9")
    done = [p for k, p in o.events if k == "download_done"]
    assert done and done[0]["result"]["ok"] is False
    o._handle_update_download_result(done[0]["result"])
    assert o._update_download_active is False
    assert "更新沒有完成" in o.panel.lines[-1]
    o._start_update_download({"version": "9.9.9"}, "9.9.9")      # a second try starts
    assert "請稍等" not in o.panel.lines[-1]
    assert len([k for k, _p in o.events if k == "download_done"]) == 2


def test_an_update_opens_the_panel_its_progress_is_written_in(monkeypatch):
    """With the panel closed 「立即更新」 seemed to do nothing, and a user pressed it again
    and again (2026-10-27): the panel opens, without taking the keyboard."""
    monkeypatch.setattr(orb_app.updater, "download_and_launch",
                        lambda *a, **k: {"ok": True, "launched": True})
    monkeypatch.setattr(orb_app.threading, "Thread",
                        lambda target, daemon=True: SimpleNamespace(start=target))
    o = _UpdateOrb()
    o._start_update_download({"version": "9.9.9"}, "9.9.9")
    assert o.panel.shown == 1 and "正在下載" in o.panel.lines[0]
    o._update_download_active = True
    o._start_update_download({"version": "9.9.9"}, "9.9.9")      # pressed again: no second open
    assert o.panel.shown == 1 and "請稍等" in o.panel.lines[-1]


# ── 8. every spoken utterance keeps its id; two 「停」 are two stops ─────────────

def test_two_spoken_stops_both_reach_the_interrupt_channel(tmp_path, monkeypatch):
    from app.orb import voice_native as V

    RealVoice = V.NativeVoice
    created = {}

    class _NV:
        @staticmethod
        def available():
            return True

        def __init__(self, **kw):
            created.update(kw)

        def start(self, **kw):
            pass

    monkeypatch.setattr(orb_app.voice_native, "NativeVoice", _NV)
    host = SimpleNamespace(_authed=True, _native_voice=None, name="小言",
                           _out_level=SimpleNamespace(external_sound_recent=lambda: False))
    host.after = lambda ms, fn: fn()
    got = []
    host._on_voice_text = lambda text, uid="": got.append((text, uid))
    Orb._start_native_voice(host)

    real = RealVoice(str(tmp_path), "", created["on_text"], lambda: "小言", lambda s: None)
    monkeypatch.setattr(V.voice_out, "is_recent_echo", lambda text: False)
    real._dispatch_text("停", "fast_interrupt", utterance_id="a1")
    real._dispatch_text("停", "fast_interrupt", utterance_id="a2")
    assert got == [("停", "a1"), ("停", "a2")]

    interrupts = []
    monkeypatch.setattr(orb_app.voice_out, "stop", lambda **k: None)
    monkeypatch.setattr(orb_app._TTS_SCHEDULER, "cancel_for_new_input", lambda: None)
    busy = SimpleNamespace(panel=SimpleNamespace(clear_thinking=lambda: None,
                                                 _add=lambda *a: None),
                           _busy=True, _voice_turn_seq=3, _native_voice=None,
                           _continues_last_voice_command=lambda text: False,
                           interrupt_task=lambda text, m: interrupts.append(text))
    Orb._on_voice_text(busy, "停", "a1")
    Orb._on_voice_text(busy, "停", "a2")
    assert interrupts == ["停", "停"]


# ── 12. the Tk thread never waits on the network ────────────────────────────────

def test_the_problem_report_check_asks_the_site_off_the_tk_thread(monkeypatch):
    main = threading.get_ident()
    asked = []
    monkeypatch.setattr(orb_app.problem_reporting, "pending_reports",
                        lambda: [{"report_id": "r1"}])
    monkeypatch.setattr(orb_app.auth, "stored_token", lambda: "t")
    monkeypatch.setattr(orb_app.problem_reporting, "site_reachable",
                        lambda: asked.append(threading.get_ident()) or False)
    queued = []
    host = SimpleNamespace(_problem_prompted=set(), _check_pending_problem_reports=lambda: None)
    host.after = lambda ms, fn: queued.append((ms, fn))
    host._on_tk_thread = MethodType(Orb._on_tk_thread, host)
    host._offer_pending_problem_report = MethodType(Orb._offer_pending_problem_report, host)
    Orb._check_pending_problem_reports(host)
    assert _wait_for(lambda: asked and queued)
    assert asked[0] != main
    ms, fn = queued.pop(0)
    fn()                                   # back on the "Tk thread": nothing to offer
    assert queued and queued[-1][0] == 60000, "it checks again in a minute"


def test_a_diagnostic_bundle_is_built_off_the_tk_thread(monkeypatch):
    main = threading.get_ident()
    built, shown = [], []
    monkeypatch.setattr(orb_app, "_speak_with_latency", lambda *a, **k: None)
    monkeypatch.setattr(orb_app._TTS_SCHEDULER, "cancel_for_new_input", lambda: None)
    host = SimpleNamespace(panel=SimpleNamespace(clear_thinking=lambda: None,
                                                 _add=lambda tag, text: shown.append(text)))
    host.after = lambda ms, fn: fn()
    host._on_tk_thread = MethodType(Orb._on_tk_thread, host)
    host._answer_off_tk_thread = MethodType(Orb._answer_off_tk_thread, host)
    host.voice_diagnostic_bundle_text = lambda: built.append(threading.get_ident()) or "好了"
    Orb._on_voice_text(host, "幫我產生語音診斷包", "u1")
    assert _wait_for(lambda: "好了" in shown)
    assert built[0] != main


def test_an_empty_notification_is_acknowledged_off_the_tk_thread(monkeypatch):
    main = threading.get_ident()
    acked = []
    monkeypatch.setattr(orb_app, "_ack_notification",
                        lambda nid: acked.append((nid, threading.get_ident())))
    host = SimpleNamespace(_seen_notifications=set(), _trim_seen_notifications=lambda: None,
                           _save_state=lambda: None)
    Orb._show_notifications(host, [{"id": 7, "title": "", "body": ""}])
    assert _wait_for(lambda: acked)
    assert acked[0][0] == 7 and acked[0][1] != main


# ── 13. a stopped listener is not a listener ────────────────────────────────────

def test_a_stopped_listener_does_not_count_as_listening():
    stopped = SimpleNamespace(is_alive=lambda: False)
    assert orb_app._voice_listening(SimpleNamespace(_native_voice=stopped)) is False
    assert orb_app._voice_listening(SimpleNamespace(
        _native_voice=SimpleNamespace(is_alive=lambda: True))) is True
    host = SimpleNamespace(_voiceprint_offered=False, _authed=True, _native_voice=stopped,
                           opened=[])
    host.start_voiceprint = lambda first_run=False: host.opened.append(first_run)
    Orb._offer_voiceprint_setup(host)
    assert host.opened == [], "no recording card for a microphone nobody is reading"


# ── 14 / 17. interrupts: no second bubble, and chatter keeps the running answer ─

class _TurnOrb:
    STUCK_AFTER_STOP_S = Orb.STUCK_AFTER_STOP_S
    _after_interrupt = Orb._after_interrupt
    _run_pending_followup = Orb._run_pending_followup
    _watch_stuck_request = Orb._watch_stuck_request

    def __init__(self, busy=True):
        self._busy = busy
        self._voice_turn_seq = 5
        self._request_inflight_seq = 5 if busy else 0
        self._interrupted = False
        self._pending_followup = None
        self.sent, self.lines, self.timers = [], [], []
        self.panel = SimpleNamespace(
            _add=lambda tag, text: self.lines.append(text),
            _send_text=lambda text, display=True: self.sent.append((text, display)))

    def after(self, ms, fn):
        self.timers.append(fn)


def test_a_finished_task_sends_the_sentence_without_a_second_bubble():
    o = _TurnOrb(busy=False)
    o._after_interrupt({"ok": True, "handled": False, "task_running": False}, "幫我查天氣")
    assert o.sent == [("幫我查天氣", False)]


def test_chatter_mid_task_keeps_the_running_answer_and_says_what_is_true():
    o = _TurnOrb(busy=True)
    o._after_interrupt({"ok": True, "handled": False, "task_running": True}, "謝謝")
    assert o._voice_turn_seq == 5, "the running request is still the latest turn"
    assert o._interrupted is False
    assert o._pending_followup == "謝謝", "answered after the task, not dropped"
    assert not any("停止中" in line for line in o.lines), "nothing is stopping"
    # A real stop does give the running answer up.
    stop = _TurnOrb(busy=True)
    stop._after_interrupt({"ok": True, "handled": True, "reply": "好"}, "停")
    assert stop._voice_turn_seq == 6 and stop._interrupted is True


def test_typing_mid_task_does_not_start_a_new_turn_before_the_server_answers(monkeypatch):
    calls = []
    host = SimpleNamespace(
        _authed=True, _busy=True, name="小言", voice=False, _native_voice=None,
        begin_command_feedback=lambda *a, **k: calls.append("new_turn"),
        interrupt_task=lambda text, m: calls.append(("interrupt", text)))
    panel = SimpleNamespace(orb=host, entry=SimpleNamespace(get=lambda: "謝謝",
                                                             delete=lambda *a: None),
                            conv_id="orb")
    panel._add = lambda tag, text: calls.append((tag, text))
    monkeypatch.setattr(orb_app, "_local_voice_reply", lambda text, name: "")
    orb_app.ChatPanel.send(panel)
    assert ("interrupt", "謝謝") in calls and "new_turn" not in calls


# ── 15. a window closed while its answer was on the way ─────────────────────────

def test_a_login_that_succeeds_after_the_card_closed_still_logs_the_orb_in(monkeypatch):
    results = []
    card = SimpleNamespace(_alive=lambda: False,
                           orb=SimpleNamespace(_auth_result=lambda *a: results.append(a)))
    orb_app.Onboarding._after_login(card, {"ok": True, "user": {"email": "a@b.c",
                                                                "can_use": True}},
                                    has_key=True)
    assert results == [(True, True, True, {"email": "a@b.c", "can_use": True})]


def test_a_problem_report_finished_after_its_dialog_closed_is_still_kept(monkeypatch):
    queued, later = [], []
    monkeypatch.setattr(prd.problem_reporting, "upload_report",
                        lambda report, token="": {"ok": False, "retryable": True,
                                                  "reason": "offline"})
    monkeypatch.setattr(prd.problem_reporting, "queue_report",
                        lambda report, reason="": queued.append(reason))
    monkeypatch.setattr(prd.auth, "stored_token", lambda: "t")
    dialog = SimpleNamespace(_report={"report_id": "r"}, _queued=None, _on_result=None,
                             _master=SimpleNamespace(after=lambda ms, fn: later.append(fn)))
    dialog._later = lambda fn: later.append(fn)
    prd.ProblemReportDialog._send_worker(dialog)
    assert queued == ["offline"], "the unsent report is kept even with the dialog gone"


# ── 16. the phone has its own conversation ─────────────────────────────────────

def test_phone_commands_do_not_run_in_the_desktop_conversation(monkeypatch):
    client = R.RelayClient(site="http://s", get_token=lambda: "t", enabled=lambda: True)
    seen = {}

    def fake_cycle(pull, exec_, push, *, fetch_artifact=None, conversation_id=None):
        seen["conv"] = conversation_id
        client._run = False
        return 0

    monkeypatch.setattr(R, "_cycle", fake_cycle)
    monkeypatch.setattr(R.time, "sleep", lambda s: None)
    client._run = True
    client._loop()
    assert seen["conv"] and seen["conv"] != "orb"
    assert client.conversation_id == "orb", "the desktop chat is still what is mirrored"
    same = R.RelayClient(site="http://s", get_token=lambda: "t", enabled=lambda: True,
                         remote_conversation_id="orb")
    assert same.remote_conversation_id != "orb"


@pytest.fixture(autouse=True)
def _no_real_speech(monkeypatch):
    monkeypatch.setattr(orb_app.voice_out, "speak", lambda *a, **k: False, raising=False)
    yield
