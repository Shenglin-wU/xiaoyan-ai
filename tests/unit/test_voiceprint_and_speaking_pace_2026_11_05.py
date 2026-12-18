"""Owner, 2026-11-05: 「聲紋這部分我希望更準確」, 「錄製聲紋時候還沒講完就跳到下一句，或是
講完要等很久才會下一句」, 「我還沒念完就送出文字了」, and 「重新選擇一首音樂」 opening a
second YouTube page over the song still playing."""

from __future__ import annotations

import numpy as np
import pytest

from app.orb import voice_native as V
from app.voice import voiceprint as vp


# ── enrolment: a line is read when its words are heard to the end ────────────────
LINE = "今天天氣怎麼樣，出門要不要帶傘"


@pytest.mark.parametrize("heard, done", [
    ("今天天氣怎麼樣", False),                       # stopped at the comma
    ("出門要不要帶傘", False),                       # only the second half
    ("今天天氣怎麼樣出門要不要帶傘", True),
    ("今天天器怎麼樣出門要不要代傘", True),          # a few characters misheard
])
def test_a_line_is_ticked_when_it_was_read_to_its_end(heard, done):
    assert V.enrollment_line_read(heard, LINE) is done


def _enroll(tmp_path, monkeypatch, heard_text):
    nv = V.NativeVoice(str(tmp_path), "", lambda t, uid="": None, lambda: "小言", lambda s: None,
                       require_wake=lambda: True)
    ticks = []
    nv.start_enrollment(3, on_clip=lambda n, need: ticks.append(n), on_done=lambda r: None,
                        need_seconds=[1.2, 1.2, 1.2], lines=[LINE, "b", "c"])
    monkeypatch.setattr(nv, "_transcribe_audio", lambda *a, **k: {"ok": True, "text": heard_text})
    monkeypatch.setattr(V, "_voiced_seconds", lambda a: 1.5)
    nv._take_enrollment_clip(np.full(24000, 0.05, dtype=np.float32))
    return ticks


def test_a_pause_at_the_comma_does_not_tick_the_line(tmp_path, monkeypatch):
    assert _enroll(tmp_path, monkeypatch, "今天天氣怎麼樣") == []


def test_a_line_read_quickly_is_ticked_at_once(tmp_path, monkeypatch):
    assert _enroll(tmp_path, monkeypatch, "今天天氣怎麼樣出門要不要帶傘") == [1]


# ── strangers: a voice more like a known stranger than the owner is not the owner ──
def _unit(seed):
    v = np.random.default_rng(seed).normal(size=192).astype(np.float32)
    return v / np.linalg.norm(v)


def test_a_voice_like_a_known_stranger_is_not_taken_for_the_owner(tmp_path, monkeypatch):
    owner = _unit(1)
    tv = _unit(2)
    profile = {"embedding": owner.tolist(), "enrolled": owner.tolist(), "enabled": True}
    monkeypatch.setattr(vp, "load_profile", lambda: profile)
    monkeypatch.setattr(vp, "_write_profile", lambda p: profile.update(p))
    for i in range(6):                                  # the television, heard a few times
        assert vp.note_stranger(tv + 0.3 * _unit(10 + i))
    # A new line from the same television: a little like the owner, much more like the TV.
    probe = tv + 0.33 * owner
    probe = probe / np.linalg.norm(probe)
    monkeypatch.setattr(vp, "embed", lambda audio, sr=16000: probe)
    out = vp.check(np.zeros(16000, dtype=np.float32))
    assert out["owner"] is False and out["reason"] == "closer_to_a_known_stranger", out


def test_the_owners_own_voice_is_never_kept_as_a_stranger(monkeypatch):
    owner = _unit(1)
    profile = {"embedding": owner.tolist(), "enrolled": owner.tolist(), "enabled": True}
    monkeypatch.setattr(vp, "load_profile", lambda: profile)
    monkeypatch.setattr(vp, "_write_profile", lambda p: profile.update(p))
    far_owner = owner + 0.8 * _unit(3)
    assert not vp.note_stranger(far_owner / np.linalg.norm(far_owner))
    assert not profile.get("strangers")


# ── a sentence that sounds unfinished waits for the rest ───────────────────────────
@pytest.mark.parametrize("text, waits", [
    ("我放音樂吧，我今天", True),
    ("公司那個啊", True),
    ("那那你的信用卡每個月都是繳繳", True),
    ("保險有嗎", False),
    ("我今天心情不好", False),
    ("幫我看看", False),
])
def test_a_sentence_still_being_thought_is_held(text, waits):
    assert V._unfinished_sentence(text) is waits


def test_a_taken_over_turn_is_not_saved_as_a_reply(monkeypatch):
    from app.agent import router

    saved = []
    monkeypatch.setattr(router, "_save_message", lambda cid, role, text: saved.append((role, text)))
    monkeypatch.setattr(router, "_persist_context", lambda *a, **k: None)
    try:
        router._finish_turn("c_sup", {"friendly_message": "好，照你剛剛說的接著做。",
                                      "meta": {"superseded": True}}, {})
    except Exception:  # noqa: BLE001 - only the save matters here
        pass
    assert ("assistant", "好，照你剛剛說的接著做。") not in saved


# ── music ───────────────────────────────────────────────────────────────────────
def test_choosing_again_is_changing_the_song():
    from app.agent import media_control

    assert media_control.parse("重新選擇一首音樂")["action"] == media_control.NEXT
    assert media_control.parse("重新整理一下資料夾") is None


def test_i_put_on_music_is_a_play_request():
    from app.agent.skills import youtube_play

    assert youtube_play.build_target("我放音樂吧，我今天，我今天心情不好")["query"] == "音樂"


# ── speed and the mic ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("said", ["好，播一首音樂", "那幫我放首歌", "對，播周杰倫"])
def test_a_leading_acknowledgement_does_not_hide_a_play_request(said):
    from app.agent.skills import youtube_play

    assert youtube_play.build_target(said) is not None
    assert youtube_play.build_target("好聽的歌播一首") is None


def test_playback_is_confirmed_by_sound_and_motion_before_any_look(monkeypatch):
    from app.audio import windows_audio_session as audio
    from app.browser import media_probe
    from app.browser import runtime_router as rr

    looked = []
    monkeypatch.setattr(audio, "probe_browser_audio", lambda: {"audible": True})
    monkeypatch.setattr(media_probe, "sustained_motion_probe", lambda: {"changed_intervals": 3, "sustained": True})
    monkeypatch.setattr(rr, "_observe_page", lambda *a, **k: looked.append(1) or {})
    signals, _player, _aud = rr._gather_media_signals({})
    assert looked == [] and signals["sustained_frame_motion"]


def test_the_microphone_sentence_turns_off_listening_not_the_music():
    from app.agent import media_control, voice_control_intent

    assert voice_control_intent.classify("把麥克風聲音關掉") == voice_control_intent.DISABLE
    assert media_control.parse("把麥克風聲音關掉") is None
    assert media_control.parse("把音樂聲音關掉") is not None


def test_a_rewrite_never_claims_more_was_done():
    from app.agent import natural_reply

    draft = "我按了暫停鍵，但喇叭還有聲音；可能是其他程式在播，要我直接關掉那個分頁嗎？"
    assert not natural_reply._facts_kept(draft, "麥克風已經幫 BOSS 關好了！不過剛剛按了暫停鍵喇叭還有聲音，"
                                                "可能是其他程式在播，需要我直接關掉那個分頁嗎？")


def test_recording_words_bring_the_recorder():
    from app.agent import tool_selection

    assert "desktop" in tool_selection.select_families("錄製30秒")
