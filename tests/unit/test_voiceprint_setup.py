"""「錄聲紋也要加到第一次安裝，有的使用者不錄聲紋，要可以跳過；還需要可以重新錄製」.

The first login offers the voiceprint card once; 先跳過 is remembered, and the
menu opens the same card to record or re-record."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

tk = pytest.importorskip("tkinter")

import app.orb.app as orb  # noqa: E402
from app.voice import voiceprint as vp  # noqa: E402


class FakeVoice:
    def __init__(self):
        self.job = None
        self.cancelled = False

    def start_enrollment(self, clips, on_clip, on_done, on_short=None, need_seconds=None, lines=None):
        self.job = SimpleNamespace(need=clips, on_clip=on_clip, on_done=on_done, on_short=on_short,
                                   need_seconds=need_seconds)

    def cancel_enrollment(self):
        self.cancelled = True
        self.job = None

    def is_alive(self):
        return True


@pytest.fixture
def owner(monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    root.name = "FRIDAY"
    root.VOICEPRINT_LINES = orb.Orb.VOICEPRINT_LINES
    root._native_voice = FakeVoice()
    root._voiceprint_setup = None
    root.offered = []
    root.done = []
    root._mark_voiceprint_offered = lambda: root.offered.append(True)
    root._voiceprint_done = root.done.append
    monkeypatch.setattr(orb, "_AVATAR_CACHE", {})   # images belong to one Tk root
    monkeypatch.setattr(vp, "engine_available", lambda: True)
    monkeypatch.setattr(vp, "model_path", lambda: "campplus.onnx")
    monkeypatch.setattr(vp, "enrolled", lambda: False)
    yield root
    root.destroy()


def _texts(card):
    out = []

    def walk(w):
        try:
            out.append(str(w.cget("text")))
        except tk.TclError:
            pass
        for child in w.winfo_children():
            walk(child)
    walk(card)
    return out


def _pump(root):
    for _ in range(5):
        root.update()


def test_the_first_run_card_can_be_skipped_and_the_skip_is_remembered(owner):
    card = orb.VoiceprintSetup(owner, first_run=True)
    texts = _texts(card)
    assert "讓FRIDAY認得你的聲音" in texts and "先跳過" in texts
    assert any("右鍵" in t and "錄製我的聲紋" in t for t in texts)
    card._close()
    assert owner.offered == [True]
    assert owner._native_voice.job is None, "skipping never starts listening for samples"


def test_recording_walks_through_the_three_sentences(owner):
    card = orb.VoiceprintSetup(owner, first_run=True)
    card._begin()
    job = owner._native_voice.job
    assert job.need == 3
    texts = _texts(card)
    assert any(t.startswith("1. 今天天氣") for t in texts)
    job.on_short()
    _pump(owner)
    assert "太短" in card.status.cget("text")
    job.on_clip(1, 3)
    _pump(owner)
    assert card._rows[0].cget("text").startswith("✓ ")
    assert "第 2 句" in card.status.cget("text")
    job.on_done({"ok": True})
    _pump(owner)
    assert "完成" in _texts(card) and owner.offered == [True] and owner.done == [{"ok": True}]
    card._close()


def test_a_failed_recording_offers_another_try_or_a_skip(owner):
    card = orb.VoiceprintSetup(owner, first_run=True)
    card._begin()
    owner._native_voice.job.on_done({"ok": False, "reason": "not_enough_speech"})
    _pump(owner)
    texts = _texts(card)
    assert "再錄一次" in texts and "先跳過" in texts
    card._close()


def test_closing_while_recording_stops_taking_samples(owner):
    card = orb.VoiceprintSetup(owner)
    card._begin()
    card._close()
    assert owner._native_voice.cancelled
    assert owner.offered == [], "the menu path does not touch the first-run answer"


def test_the_menu_re_records_over_the_old_voiceprint(owner, monkeypatch):
    monkeypatch.setattr(vp, "enrolled", lambda: True)
    card = orb.VoiceprintSetup(owner)
    texts = _texts(card)
    assert "重新錄製聲紋" in texts and "取消" in texts
    assert any("取代舊的" in t for t in texts)
    card._close()


def test_without_standing_voice_it_says_how_to_turn_it_on(owner):
    owner._native_voice = None
    card = orb.VoiceprintSetup(owner, first_run=True)
    card._begin()
    assert "語音常駐" in card.status.cget("text")
    card._close()


def _offer_host(**over):
    host = SimpleNamespace(_voiceprint_offered=False, _authed=True,
                           _native_voice=SimpleNamespace(is_alive=lambda: True),
                           _onboard=None, _update_dialog=None, opened=[], marked=[], later=[])
    host.start_voiceprint = lambda first_run=False: host.opened.append(first_run)
    host._mark_voiceprint_offered = lambda: host.marked.append(True)
    host.after = lambda ms, fn: host.later.append(ms)
    host._offer_voiceprint_setup = lambda: None
    host.__dict__.update(over)
    return host


@pytest.fixture
def engine(monkeypatch):
    monkeypatch.setattr(vp, "engine_available", lambda: True)
    monkeypatch.setattr(vp, "enrolled", lambda: False)
    monkeypatch.setattr(vp, "env_disabled", lambda: False)


def test_the_first_login_offers_it_once(engine):
    host = _offer_host()
    orb.Orb._offer_voiceprint_setup(host)
    assert host.opened == [True]
    answered = _offer_host(_voiceprint_offered=True)
    orb.Orb._offer_voiceprint_setup(answered)
    assert answered.opened == []


def test_no_offer_without_listening_and_none_over_another_window(engine):
    silent = _offer_host(_native_voice=None)
    orb.Orb._offer_voiceprint_setup(silent)
    assert silent.opened == [] and silent.marked == []
    busy = _offer_host(_onboard=object())
    orb.Orb._offer_voiceprint_setup(busy)
    assert busy.opened == [] and busy.later, "asks again once the other window is gone"


def test_an_existing_voiceprint_needs_no_offer(engine, monkeypatch):
    monkeypatch.setattr(vp, "enrolled", lambda: True)
    host = _offer_host()
    orb.Orb._offer_voiceprint_setup(host)
    assert host.opened == [] and host.marked == [True]


def test_turning_listening_on_later_brings_the_offer():
    calls = []
    host = SimpleNamespace(_voice_standby=False, _save_state=lambda: None,
                           _voice_status=lambda s: None, _start_native_voice=lambda **kw: None,
                           _offer_voiceprint_setup=lambda: None)
    host.after = lambda ms, fn: calls.append(fn)
    orb.Orb._set_voice_standby_enabled(host, True)
    assert host._offer_voiceprint_setup in calls


def test_standby_sets_aside_the_request_still_running(monkeypatch):
    """「我叫他待機 然後他下面去查 中正路?」: the answer to the previous request came
    in under the standby line. Standby stops it; the late reply cannot render."""
    posted, cancelled = [], []
    monkeypatch.setattr(orb, "_post_interrupt", lambda c, t, m="text": posted.append((c, t)))
    monkeypatch.setattr(orb._TTS_SCHEDULER, "cancel_for_new_input", lambda: cancelled.append(1))
    monkeypatch.setattr(orb.threading, "Thread",
                        lambda target, daemon=True: SimpleNamespace(start=target))
    busy = []
    host = SimpleNamespace(_request_inflight_seq=7, _voice_turn_seq=7, _busy=True,
                           _pending_followup="帶路", _interrupted=False,
                           set_busy=busy.append,
                           panel=SimpleNamespace(conv_id="orb", clear_thinking=lambda: None))
    orb.Orb._set_aside_running_request(host)
    assert posted == [("orb", "停")] and cancelled and busy == [False]
    assert host._pending_followup is None
    assert not orb.Orb.is_latest_voice_turn(host, 7)
    assert orb.Orb.finish_request_turn(host, 7) is False


def test_standby_with_nothing_running_stops_nothing(monkeypatch):
    posted = []
    monkeypatch.setattr(orb, "_post_interrupt", lambda *a, **k: posted.append(a))
    host = SimpleNamespace(_request_inflight_seq=0, _busy=False)
    orb.Orb._set_aside_running_request(host)
    assert posted == []


def test_a_standby_reply_really_stops_the_microphone():
    """「我剛剛叫他待機了 但是他居然還在收音?」: 待機 reaches the orb as meta on the
    reply, and only the orb can put the recogniser to sleep."""
    slept = []
    host = SimpleNamespace(
        voice=True, panel=SimpleNamespace(toggle_voice=lambda: None),
        _native_voice=SimpleNamespace(enter_standby=lambda announce=True: slept.append(announce)),
        _set_voice_standby_enabled=lambda on: slept.append(("standing", on)))
    orb.Orb._apply_voice_control_action(
        host, {"meta": {"reason": "standby", "enter_standby": True}})
    assert slept == [False], "the recogniser sleeps, and does not announce it twice"


def test_an_ordinary_reply_does_not_put_it_to_sleep():
    slept = []
    host = SimpleNamespace(
        voice=True, panel=SimpleNamespace(toggle_voice=lambda: None),
        _native_voice=SimpleNamespace(enter_standby=lambda announce=True: slept.append(announce)))
    orb.Orb._apply_voice_control_action(host, {"meta": {"reason": "weather"}})
    assert slept == []
