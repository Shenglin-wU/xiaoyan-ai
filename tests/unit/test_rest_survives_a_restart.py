"""「我叫他待機 我也沒叫他名子 怎麼會收音?」

Installed log, 2026-11-14: 待機 at 17:01:13 held for eighteen minutes. At 17:19:50 the
update restarted 小言; at 17:29:42 「小李去帶看」, said to a colleague with no name, was
sent and answered. The resting state lived only in the process, and a start counted as
the owner having just switched listening on, so the long-quiet rule did not apply for
ten minutes either.
"""
from __future__ import annotations

import os
import time
from types import SimpleNamespace

import pytest

from app.orb import voice_native as V


def _voice(folder):
    """A listener whose data folder is `folder` (the model folder is one level below)."""
    models = os.path.join(str(folder), "models")
    os.makedirs(models, exist_ok=True)
    v = V.NativeVoice(models, "", lambda *a: None, lambda: "小言", lambda s: None)
    v.logged = []
    v._log = v.logged.append
    return v


@pytest.fixture(autouse=True)
def _no_real_listening(monkeypatch):
    monkeypatch.setattr(V.threading, "Thread",
                        lambda target, name=None, daemon=True: SimpleNamespace(
                            start=lambda: None, is_alive=lambda: True))
    monkeypatch.setattr(V.voice_out, "stop", lambda *a, **k: None)
    monkeypatch.setattr(V, "_speak_status_with_latency", lambda *a, **k: True)


def test_resting_is_still_resting_after_the_program_restarts(tmp_path):
    before = _voice(tmp_path)
    before.enter_standby(announce=False)
    assert os.path.exists(before._rest_path())

    after = _voice(tmp_path)                      # the update restarted 小言
    assert after._standby is False
    after.start(by_owner=False)
    assert after._standby is True
    assert any("kept across the restart" in line for line in after.logged)


def test_a_listener_replaced_by_the_watchdog_is_still_resting(tmp_path):
    old = _voice(tmp_path)
    old.start(by_owner=False)
    old.enter_standby(announce=False)
    new = _voice(tmp_path)
    new.carry_on_from(old)
    new.start(by_owner=False)
    assert new._standby is True


def test_the_name_or_typing_ends_the_rest_for_good(tmp_path):
    v = _voice(tmp_path)
    v.enter_standby(announce=False)
    v.leave_standby()                             # typed to 小言
    assert not os.path.exists(v._rest_path())
    v.enter_standby(announce=False)
    v._set_resting(False)                         # what the name does
    again = _voice(tmp_path)
    again.start(by_owner=False)
    assert again._standby is False


def test_switching_listening_on_by_hand_ends_the_rest(tmp_path):
    _voice(tmp_path).enter_standby(announce=False)
    v = _voice(tmp_path)
    v.start(by_owner=True)                        # the menu, or 「打開麥克風」
    assert v._standby is False and not os.path.exists(v._rest_path())
    assert not v._name_needed_again()


def test_never_rested_starts_awake(tmp_path):
    v = _voice(tmp_path)
    v.start(by_owner=False)
    assert v._standby is False


def test_a_start_nobody_made_by_hand_is_not_the_owner_talking(tmp_path, monkeypatch):
    """Right after it the owner's voice needs no name for START_GRACE_S - someone who
    opened 小言 says what they opened it for - and then the name is needed, not ten
    minutes later."""
    monkeypatch.setattr(V, "IDLE_NAME_S", 600.0)
    monkeypatch.setattr(V, "START_GRACE_S", 120.0)
    v = _voice(tmp_path)
    v.start(by_owner=False)
    assert not v._name_needed_again()
    started = time.time()
    monkeypatch.setattr(V.time, "time", lambda: started + 119)
    assert not v._name_needed_again()
    monkeypatch.setattr(V.time, "time", lambda: started + 125)
    assert v._name_needed_again()                 # 17:29:42 was 592 s after the restart
    v.note_talked_to()
    assert not v._name_needed_again()


def test_a_replaced_listener_keeps_the_conversation_it_was_in(tmp_path, monkeypatch):
    monkeypatch.setattr(V, "IDLE_NAME_S", 600.0)
    old = _voice(tmp_path)
    old.start(by_owner=True)
    old._talked_to_at = time.time() - 30          # the owner spoke to it half a minute ago
    new = _voice(tmp_path)
    new.carry_on_from(old)
    new.start(by_owner=False)
    assert abs(new._talked_to_at - old._talked_to_at) < 0.01
    assert not new._name_needed_again()


def test_the_orb_says_which_start_it_is():
    from app.orb import app as orb_app

    seen = []
    host = SimpleNamespace(_voice_standby=False, _save_state=lambda: None,
                           _voice_status=lambda s: None,
                           _start_native_voice=lambda **kw: seen.append(kw),
                           _offer_voiceprint_setup=lambda: None,
                           panel=SimpleNamespace(show_without_focus=lambda: None))
    host.after = lambda ms, fn: None
    orb_app.Orb._set_voice_standby_enabled(host, True)
    assert seen == [{"by_owner": True}]
