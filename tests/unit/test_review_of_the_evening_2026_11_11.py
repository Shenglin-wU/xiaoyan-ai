"""An independent review of the evening's three unreleased commits (a0dbcae, e39fbe9,
571952f), each finding traced before it was fixed."""
from __future__ import annotations

import time

import numpy as np
import pytest

from app.agent import capability_inquiry, claim_gate, interrupt_controller
from app.browser import tab_strip_reader
from app.orb import cloud_stt


# -- whose abilities ---------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "幫我查iPhone 17的相機功能有哪些", "幫我查Excel的樞紐分析功能有什麼用", "幫我查一下勞保的給付功能有哪些",
    "你能力很好，幫我查明天台北天氣", "你們公司的產品功能有哪些，幫我做成簡報", "相機功能有哪些",
])
def test_a_lookup_about_something_elses_features_is_not_about_xiaoyan(text):
    assert not capability_inquiry.is_about_abilities(text)


@pytest.mark.parametrize("text", [
    "你除了查資料還會什麼", "你的功能只有這些嗎", "功能只有這些嗎", "實際能使用功能只有13項?",
    "小言的功能有哪些", "你還能做什麼", "你是通用型AI嗎", "這個軟體的功能有哪些",
])
def test_a_question_about_its_own_abilities_still_is(text):
    assert capability_inquiry.is_about_abilities(text)


# -- where, then what ----------------------------------------------------------------
@pytest.mark.parametrize("text,joined", [
    ("打開YouTube，播放音樂", "打開YouTube播放音樂"),
    ("幫我開YouTube，放一首周杰倫的歌", "幫我開YouTube放一首周杰倫的歌"),
    ("打開YouTube，聽歌", "打開YouTube聽歌"),
    ("打開YouTube，看看我的通知", None),
    ("打開YouTube，放大字體", None),
    ("打開YouTube，放到全螢幕", None),
    ("打開YouTube，看我的觀看紀錄", None),
    ("打開YouTube，看訂閱內容", None),
])
def test_only_something_to_play_joins_the_place(text, joined):
    assert claim_gate.one_place_one_action(text) == (joined or text)


# -- a detail of the running job is not a request of its own ----------------------------
@pytest.mark.parametrize("text", ["字大一點", "然後加上日期", "還有要放店名", "主題是聲音療癒", "標題用紅色",
                                  "把標題改成紅色"])
def test_a_detail_of_the_job_can_join_it(text):
    assert not interrupt_controller._OWN_REQUEST_RE.search(text)


@pytest.mark.parametrize("text", ["把那個音量調小一點", "聲音小一點", "調小聲一點", "把YouTube關掉", "幫我截圖",
                                  "提醒我十點開會"])
def test_a_control_of_the_computer_is_its_own_request(text):
    assert interrupt_controller._OWN_REQUEST_RE.search(text)


# -- the playing mark is the browser's note, not the page's title -------------------------
def test_words_in_a_videos_title_are_not_the_playing_mark():
    assert tab_strip_reader.tab_notes("周杰倫 - 稻香 - YouTube - 音訊播放中") == " - 音訊播放中"
    assert tab_strip_reader.tab_notes("YouTube 無法播放音訊怎麼辦 - YouTube") == ""
    assert tab_strip_reader.tab_notes("No audio playing on Windows 11 - YouTube") == ""


def test_a_paused_video_titled_about_audio_is_not_playing(monkeypatch):
    from app.browser import runtime_router as rr

    real = getattr(rr._front_tab_says_playing, "real", rr._front_tab_says_playing)
    monkeypatch.setattr(rr, "_window_we_work_in", lambda: {"window_handle": "w1"})
    titles = ["YouTube 無法播放音訊怎麼辦 - YouTube"]
    monkeypatch.setattr(tab_strip_reader, "read_tabs",
                        lambda handle: {"tabs": [{"selected": True, "title": titles[0]}]})
    assert real() is False
    titles[0] = "YouTube 無法播放音訊怎麼辦 - YouTube - 音訊播放中"
    assert real() is True


# -- two ears -------------------------------------------------------------------------
def _g(text, ok=True, **more):
    return {"ok": ok, "text": text, "reason": "ok" if ok else "ReadTimeout", "source": "generateContent", **more}


def test_an_answer_without_its_confidence_does_not_win_a_disagreement():
    out = cloud_stt._two_ears(_g("先不要發"), {"ok": True, "text": "先不要吧", "source": "openai:old",
                                              "confidence": None})
    assert out["text"] == "先不要發" and out["chosen"] == "gemini_preferred"


def test_what_gemini_heard_as_english_stays_with_gemini():
    out = cloud_stt._two_ears(_g("open the door", language="en"),
                              {"ok": True, "text": "歐噴的豆", "source": "openai:x", "confidence": -0.01})
    assert out["text"] == "open the door"


def test_the_log_probability_does_not_leave_as_a_confidence():
    out = cloud_stt._two_ears(_g("世代機"), {"ok": True, "text": "是待機", "source": "openai:x",
                                            "model": "x", "confidence": -0.008})
    assert out["text"] == "是待機" and "confidence" not in out
    assert out["ears"]["other_confidence"] == -0.008 and out["model"] == "x"


def test_an_other_ear_late_twice_rests_and_is_not_asked(monkeypatch):
    asked = []
    monkeypatch.setattr(cloud_stt, "enabled", lambda: True)
    monkeypatch.setattr(cloud_stt, "available", lambda: True)
    monkeypatch.setattr(cloud_stt, "openai_available", lambda: True)
    monkeypatch.setattr(cloud_stt, "_gemini_first", lambda audio, **kw: _g("打開 YouTube"))
    monkeypatch.setattr(cloud_stt, "_openai_transcribe", lambda wav, **kw: asked.append(1) or {"ok": False})
    cloud_stt._note_other_ear(False)
    assert not cloud_stt._other_ear_resting()
    cloud_stt._note_other_ear(False)
    assert cloud_stt._other_ear_resting()

    out = cloud_stt.transcribe(np.zeros(8000, dtype=np.float32))

    assert out["text"] == "打開 YouTube" and asked == []


def test_a_gemini_answer_is_not_held_past_its_own_limit(monkeypatch):
    """Gemini at 1.7 s that waited 0.6 s for a slow other ear missed the orb's 2.25 s race."""
    monkeypatch.setattr(cloud_stt, "enabled", lambda: True)
    monkeypatch.setattr(cloud_stt, "available", lambda: True)
    monkeypatch.setattr(cloud_stt, "openai_available", lambda: True)
    monkeypatch.setattr(cloud_stt, "TWO_EARS_BY_S", 0.3)
    monkeypatch.setattr(cloud_stt, "OTHER_EAR_WAIT_S", 5.0)

    def gemini(audio, **kw):
        time.sleep(0.25)
        return _g("打開 YouTube")

    def slow_other(wav, **kw):
        time.sleep(1.2)
        return {"ok": True, "text": "打開油管", "confidence": -0.01}

    monkeypatch.setattr(cloud_stt, "_gemini_first", gemini)
    monkeypatch.setattr(cloud_stt, "_openai_transcribe", slow_other)
    t0 = time.time()

    out = cloud_stt.transcribe(np.zeros(8000, dtype=np.float32))

    assert out["text"] == "打開 YouTube" and out["chosen"] == "gemini_only"
    assert time.time() - t0 < 0.9


def test_only_the_client_that_failed_is_dropped(monkeypatch):
    class Client:
        closed = False

        def close(self):
            self.closed = True

    old, new = Client(), Client()
    monkeypatch.setattr(cloud_stt, "_CLIENT", new)
    cloud_stt._discard_http_client(old)          # a failure on a client already replaced
    assert cloud_stt._CLIENT is new and not new.closed
    cloud_stt._discard_http_client(new)
    assert cloud_stt._CLIENT is None and new.closed


def test_nobody_spoke_is_not_asked_of_the_same_recogniser_again(tmp_path, monkeypatch):
    """A sound in the room: Gemini, as the dedicated recogniser, said nobody spoke - and
    the last resort asked Gemini AND the other ear for the same audio once more."""
    from app.orb import voice_native as V

    voice = V.NativeVoice(str(tmp_path), "", lambda *a: None, lambda: "小言", lambda s: None,
                          require_wake=lambda: False)
    voice._log = lambda msg: None
    audio = np.zeros(16000, dtype=np.float32)

    class Dedicated:
        name = "gemini_cloud_stt"

        def transcribe(self, audio, **kw):
            return {"ok": True, "text": "", "reason": "ok", "source": "gemini_cloud_stt", "candidates": []}

    again = []
    voice._dedicated_transcribe_result(audio, provider=Dedicated())
    monkeypatch.setattr(voice, "_run_stt_race", lambda *a, **k: {"ok": False, "text": "", "reason": "empty"})
    monkeypatch.setattr(voice, "_cloud_transcribe_result", lambda a: again.append(1) or {"ok": False})
    monkeypatch.setattr(V.cloud_stt, "available", lambda: True)

    out = voice._transcribe_audio(audio, 0.05)

    assert out["ok"] is False and again == []
    # another capture is asked as before
    voice._transcribe_audio(np.zeros(12000, dtype=np.float32), 0.05)
    assert again == [1]
