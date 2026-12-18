"""「先停一下吧」 and then two commands that never ran: a stopped request that does
not come back is let go of after a few seconds, and the waiting command runs."""
from __future__ import annotations

import app.orb.app as orb
from app.agent import direct_local_tasks as dlt


class _Panel:
    def __init__(self):
        self.lines, self.sent = [], []

    def _add(self, tag, text):
        self.lines.append((tag, text))

    def clear_thinking(self):
        pass

    def _send_text(self, text, display=True):
        self.sent.append(text)


class _Orb:
    STUCK_AFTER_STOP_S = orb.Orb.STUCK_AFTER_STOP_S
    _watch_stuck_request = orb.Orb._watch_stuck_request
    _abandon_stuck_request = orb.Orb._abandon_stuck_request
    _after_interrupt = orb.Orb._after_interrupt
    _run_pending_followup = orb.Orb._run_pending_followup

    def __init__(self):
        self._busy = True
        self._request_inflight_seq = 7
        self._voice_turn_seq = 7
        self._interrupted = False
        self._pending_followup = None
        self.panel = _Panel()
        self.timers = []

    def set_busy(self, b):
        self._busy = b

    def after(self, ms, fn):
        self.timers.append((ms, fn))


def test_the_waiting_command_runs_once_the_old_one_is_abandoned():
    o = _Orb()
    o._after_interrupt({"ok": True, "needs_followup_turn": True, "reply": "好"}, "幫我開啟YouTube播放音樂")
    assert o._busy and o.timers, "a watchdog was set"
    ms, fire = o.timers.pop(0)
    assert ms == 8000
    fire()
    assert not o._busy and o._request_inflight_seq == 0
    assert o._voice_turn_seq > 7, "the old reply is now stale"
    # the follow-up is scheduled and sent
    for _ms, fn in o.timers:
        fn()
    assert o.panel.sent == ["幫我開啟YouTube播放音樂"]


def test_a_request_that_finished_in_time_is_left_alone():
    o = _Orb()
    o._after_interrupt({"ok": True, "handled": True, "reply": "好"}, "停")
    _ms, fire = o.timers.pop(0)
    o._request_inflight_seq = 9            # a newer request owns the orb now
    fire()
    assert o._busy and o._request_inflight_seq == 9


def test_a_chat_with_someone_is_not_searched_for_on_disk(monkeypatch):
    monkeypatch.setattr(dlt, "_search_common_local_items",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("searched disk")))
    assert dlt._open_any_local_item("幫我開啟章佳豪的對話", "c") is None


def test_the_disk_search_has_a_deadline(tmp_path, monkeypatch):
    monkeypatch.setattr(dlt.Path, "home", staticmethod(lambda: tmp_path))
    deep = tmp_path / "Desktop"
    for i in range(30):
        (deep / f"d{i}" / "node_modules" / "x").mkdir(parents=True)
    import time
    t0 = time.monotonic()
    dlt._search_common_local_items("找不到的東西", budget_s=0.2)
    assert time.monotonic() - t0 < 2


def test_a_fragment_right_after_a_voice_command_joins_it():
    import time

    o = _Orb()
    o._last_voice_command = ("幫我整理楊梅", time.monotonic(), 7)
    o.VOICE_CONTINUE_S = orb.Orb.VOICE_CONTINUE_S
    o._STOP_WORDS_RE = orb.Orb._STOP_WORDS_RE
    cont = orb.Orb._continues_last_voice_command
    assert cont(o, "民生街大樓的實價登錄")
    assert not cont(o, "停")                         # a stop is a stop, not more words
    o._last_voice_command = ("幫我整理楊梅", time.monotonic() - 10, 7)
    assert not cont(o, "民生街")                      # too late: a new command
    o._last_voice_command = ("幫我整理楊梅", time.monotonic(), 6)
    assert not cont(o, "民生街")                      # that command already finished
