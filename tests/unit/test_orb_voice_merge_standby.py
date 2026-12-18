"""球收音兩個真機回報 bug 的修正:
1) 話沒講完就急著操作 → 講完等一拍(MERGE_QUIET_S)合併片段再送出,一句=一個指令。
2) 待機比對太嚴(「你先待機吧」不會中)+ 待機中環境音仍讓球閃「聽到了」→ 放寬指令、
   待機完全靜默、只認名字喚醒,回覆「好的，待機」。"""
from __future__ import annotations

import queue
import threading
import time
from concurrent.futures import Future
from types import SimpleNamespace

from app.orb import voice_native as V

import pytest  # noqa: E402

pytestmark = pytest.mark.usefixtures("friday_owner")


def _nv(tmp_path, on_text=None, on_status=None, on_active=None):
    return V.NativeVoice(str(tmp_path), "", on_text or (lambda t: None),
                         lambda: "小言", on_status or (lambda s: None),
                         on_active or (lambda b: None))


def test_standby_regex_accepts_natural_phrasings():
    for s in ["待機", "你先待機", "你先待機吧", "幫我休息一下", "請休息", "安靜一下",
              "閉嘴啦", "先睡覺吧", "沒事了", "休息一下吧", "Daiji", "dai ji", "taiji"]:
        assert V._is_standby_command(s), s


def test_standby_regex_rejects_real_queries():
    for s in ["查休息站", "待機模式怎麼開", "幫我查休息的好去處", "我想睡覺怎麼辦"]:
        assert not V._is_standby_command(s), s


def test_merge_waits_while_speaking_then_dispatches(tmp_path):
    got = []
    nv = _nv(tmp_path, on_text=got.append)
    nv._stt_q = queue.Queue()
    nv._pending = ["幫我查楊梅實價登錄", "我要大樓的"]
    nv._pending_t = time.time()
    nv._speech_active = True            # 你還在講 → 不送
    nv._maybe_dispatch_pending()
    assert got == [] and nv._pending

    nv._speech_active = False
    nv._pending_t = time.time()         # 剛安靜,還沒滿 MERGE_QUIET_S → 不送
    nv._maybe_dispatch_pending()
    assert got == []

    nv._pending_t = time.time() - (V.MERGE_QUIET_S + 0.2)   # 安靜夠久 → 合併成一句送出
    nv._maybe_dispatch_pending()
    assert got == ["幫我查楊梅實價登錄，我要大樓的"]
    assert nv._pending == []


def test_standby_submit_is_silent(tmp_path):
    lights, statuses = [], []
    nv = _nv(tmp_path, on_status=statuses.append, on_active=lights.append)
    nv._stt_q = queue.Queue()
    nv._standby = True
    nv._submit(b"", 1.0, 0.1)           # 待機中收到環境音 → 不脈動、不顯示「聽到了」
    assert lights == [] and statuses == []

    nv._standby = False
    nv._submit(b"", 1.0, 0.1)           # 正常模式維持即時回饋
    assert lights == [True] and statuses == ["聽到了…"]


def test_active_notifications_are_debounced(tmp_path):
    lights = []
    nv = _nv(tmp_path, on_active=lights.append)

    nv._set_active(True)
    nv._set_active(True)
    nv._set_active(False)
    nv._set_active(False)

    assert lights == [True, False]


def test_inactive_clears_provisional_transcription_even_if_already_inactive(tmp_path):
    partials = []
    nv = V.NativeVoice(str(tmp_path), "", lambda t: None, lambda: "Friday",
                       lambda s: None, on_partial=partials.append)

    nv._set_active(False)

    assert partials == [""]


def test_submit_adds_no_chat_row_and_clears_on_drop(tmp_path):
    """「對話文字會跳」: every captured sound put a 「正在辨識語音…」 row into the chat
    and took it away again. A capture adds no row; a dropped one only clears."""
    partials = []
    nv = V.NativeVoice(str(tmp_path), "", lambda t: None, lambda: "Friday",
                       lambda s: None, on_partial=partials.append)

    nv._submit(b"audio", 0.5, 0.1)

    assert all(p == "" for p in partials)


def test_wake_name_matching(tmp_path):
    """Custom wake names are exclusive; changing to Friday must not keep 小言 active."""
    nv = _nv(tmp_path)                                   # get_name -> 小言
    nv_f = V.NativeVoice(str(tmp_path), "", lambda t: None,
                         lambda: "Friday", lambda s: None)
    assert nv_f._woke("Fly Day 起床")
    assert nv_f._woke("fryday 幫我查")
    assert not nv_f._woke("小言起床")        # 使用者改名後不再固定認小言
    assert not nv_f._woke("小明你好")        # 中文名嚴格,不誤醒
    assert not nv_f._woke("今天天氣如何")
    assert nv._woke("小燕幫我查")            # 同音字照樣醒
    assert not nv._woke("小明你好")


def test_wake_name_is_stripped_before_dispatch():
    assert V._strip_wake_name("Friday 幫我查天氣", "Friday") == "幫我查天氣"
    assert V._strip_wake_name("Fly Day 開啟 LINE", "Friday") == "開啟 LINE"
    assert V._strip_wake_name("小燕 幫我截圖", "小言") == "幫我截圖"


def test_short_natural_fragment_is_not_rejected_by_removed_legacy_gate():
    decision = V.acceptance.decide(
        "集中", wake_name="Friday", active_conversation=False,
        wake_matched=False, avg_logprob=-0.65, no_speech_prob=0.03,
    )
    assert decision.status == "accepted"


def test_action_wake_command_survives_mediocre_confidence_in_voice_decision():
    decision = V.acceptance.decide(
        "開啟資料夾", wake_name="Friday", active_conversation=True,
        wake_matched=False, avg_logprob=-1.55, no_speech_prob=0.55,
    )
    assert decision.status == "accepted"


def test_valid_first_pass_with_wake_name_beats_conservative_final(tmp_path):
    nv = V.NativeVoice(
        model_dir=str(tmp_path),
        ca_cert="",
        on_text=lambda t: None,
        get_name=lambda: "Friday",
        on_status=lambda *a: None,
    )
    nv._last_valid_partial_text = "Friday 早安"
    nv._last_valid_partial_at = time.monotonic()
    nv._last_valid_partial_language = "zh"

    first = nv._trusted_partial_for_turn(
        peak=0.05,
        awake=False,
        final_result={
            "ok": True,
            "text": "Friday 找安",
            "avg_lp": -1.8,
            "no_sp": 0.62,
            "source": "local",
        },
    )

    assert first["text"] == "Friday 早安"
    assert first["trusted_first_pass"] is True


def test_displayed_mandarin_partial_beats_conflicting_english_final(tmp_path):
    nv = V.NativeVoice(
        str(tmp_path), "", lambda text: None, lambda: "Friday", lambda status: None
    )
    nv._last_valid_partial_text = "剛剛有聽到我語音說話嗎"
    nv._last_valid_partial_at = time.monotonic()
    nv._last_valid_partial_language = "zh-TW"
    nv._awake_until = time.time() + 60

    first = nv._trusted_partial_for_turn(
        peak=0.05,
        awake=True,
        final_result={
            "ok": True,
            "text": "hello",
            "avg_lp": 0.0,
            "no_sp": 0.0,
            "source": "cloud:test",
            "language": "en",
        },
    )

    assert first["text"] == "剛剛有聽到我語音說話嗎"
    assert first["prefer_over_final"] is True


def test_first_pass_without_wake_or_followup_is_not_actionable(tmp_path):
    nv = _nv(tmp_path)
    nv._last_valid_partial_text = "旁邊的人在聊天"
    nv._last_valid_partial_at = time.monotonic()
    nv._last_valid_partial_language = "zh"

    assert nv._trusted_partial_for_turn(peak=0.05, awake=False) == {}


def test_unreliable_long_final_does_not_discard_correct_first_pass(tmp_path):
    nv = V.NativeVoice(
        str(tmp_path), "", lambda text: None, lambda: "Friday", lambda status: None
    )
    nv._last_valid_partial_text = "Friday 幫我查天氣"
    nv._last_valid_partial_at = time.monotonic()
    nv._last_valid_partial_language = "zh"

    first = nv._trusted_partial_for_turn(
        peak=0.05,
        awake=False,
        final_result={
            "ok": True,
            "text": "幫我查詢今天附近可能會下雨的天氣資訊",
            "avg_lp": -1.55,
            "no_sp": 0.52,
            "source": "local",
            "language": "zh",
        },
    )

    assert first["text"] == "Friday 幫我查天氣"
    assert first["trusted_first_pass"] is True


def test_candidate_stage_does_not_make_final_voice_decision(tmp_path):
    nv = V.NativeVoice(
        str(tmp_path), "", lambda text: None, lambda: "Friday", lambda status: None
    )
    result = {
        "ok": True,
        "text": "幫我查天氣",
        "avg_lp": -1.5,
        "no_sp": 0.5,
        "source": "local",
        "language": "zh",
    }

    assert nv._stt_candidate_confidence(result, peak=0.05) > 0.0
    assert "voice_decision" not in result

    nv._awake_until = time.time() + 60
    result.pop("candidate_reject_reason", None)
    assert nv._stt_candidate_confidence(result, peak=0.05) > 0.0


def test_hotwords_only_include_wake_aliases_not_command_lists(tmp_path):
    nv = V.NativeVoice(model_dir=str(tmp_path), ca_cert="", on_text=lambda t: None,
                       get_name=lambda: "Friday", on_status=lambda *a: None)
    hot = nv._hotwords()
    assert "Friday" in hot and "Fly Day" in hot
    assert "小言" not in hot and "小燕" not in hot
    assert "資料夾" not in hot and "截圖" not in hot
    assert "開啟" not in hot and "搜尋" not in hot


def test_lowercase_friday_keeps_english_aliases_without_locking_other_names():
    assert "Fly Day" in V._wake_aliases("friday")
    assert "Fry Day" in V._wake_aliases("friday")
    assert "Fryday" in V._wake_aliases("friday")
    assert V._wake_aliases("小美") == ["小美"]
    assert "Friday" not in V._wake_aliases("小美")
    assert "小言" not in V._wake_aliases("小美")


def test_fast_wake_match_uses_only_exact_configured_aliases():
    assert V._fast_wake_match("小安，早安", "小安")
    assert not V._fast_wake_match("小言，早安", "小安")
    assert V._fast_wake_match("Fry Day hello", "Friday")
    assert not V._fast_wake_match("friend day hello", "Friday")


def test_live_partial_does_not_open_the_window_for_an_unverified_voice(tmp_path):
    statuses = []
    standby_events = []
    dispatched = []
    nv = V.NativeVoice(
        str(tmp_path),
        "",
        dispatched.append,
        lambda: "小安",
        statuses.append,
        on_standby=standby_events.append,
    )
    nv._standby = True

    nv._on_live_partial("小安")

    # A provisional subtitle carries no audio, so the voiceprint has not vouched for
    # it. It says 「我在」 and nothing more: waking up and the conversation window are
    # decided on the finished utterance.
    assert nv._standby is True
    assert nv._awake_until == 0.0
    assert statuses[-1] == "我在 · 正在聽你說"
    assert standby_events == []
    assert dispatched == []


def test_default_stt_profile_uses_measured_benchmark(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "app.voice.stt.model_selection._profile_path",
        lambda: tmp_path / "profile.json",
    )
    monkeypatch.setattr(
        "app.voice.stt.model_selection.run_microbenchmark",
        lambda: {"benchmark": "whisper_inference_v1", "results": [],
                 "selected_model": "small"},
    )
    assert V.select_whisper_model() == "small"
    assert V.WHISPER_BEAM == 2


def test_native_voice_resolves_dedicated_provider_for_each_utterance(tmp_path, monkeypatch):
    nv = _nv(tmp_path)
    selected = []

    class Provider:
        def __init__(self, name, available):
            self.name = name
            self._available = available

        def available(self):
            return self._available

    providers = [Provider("logged_out", False), Provider("relay_after_login", True)]
    monkeypatch.setattr(V.stt_registry, "dedicated_provider", lambda: providers.pop(0))

    def submit(kind, fn, audio):
        future = Future()
        future.set_result(fn(audio))
        return future

    monkeypatch.setattr(nv, "_submit_stt", submit)
    monkeypatch.setattr(
        nv,
        "_dedicated_transcribe_result",
        lambda audio, provider=None, cancel_event=None: selected.append(provider.name) or {
            "ok": True, "text": "小言早安", "source": "dedicated:" + provider.name,
            "reason": "ok", "latency_s": 0.01, "avg_lp": -0.1, "no_sp": 0.01,
            "confidence": 0.95, "language": "zh-TW",
        },
    )

    first = nv._run_stt_race([0.0] * 100, 0.2)
    second = nv._run_stt_race([0.0] * 100, 0.2)

    assert first["reason"] == "stt_backend_busy"
    assert second["ok"] is True
    assert selected == ["relay_after_login"]


def test_voice_decision_selected_candidate_drives_display_context_and_dispatch(tmp_path, monkeypatch):
    sent = []
    shown = []
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", lambda s: None,
                       on_partial=shown.append)
    nv._awake_until = time.time() + 60
    monkeypatch.setattr(V, "VOICE_MERGE_COMMANDS", False)
    monkeypatch.setattr(
        nv,
        "_transcribe_audio",
        lambda audio, peak: {
            "ok": True,
            "text": "Friday 被吻要怎麼發",
            "normalized_transcript": "Friday 被吻要怎麼發",
            "source": "dedicated:fixture",
            "language": "zh-TW",
            "confidence": 0.80,
            "avg_lp": -0.2,
            "no_sp": 0.01,
            "all_candidates": [
                {"text": "Friday 被吻要怎麼發", "confidence": 0.80,
                 "language": "zh-TW", "source": "fixture"},
                {"text": "Friday 脆文要怎麼發", "confidence": 0.75,
                 "language": "zh-TW", "source": "fixture"},
            ],
        },
    )

    nv._handle([0.0] * 100, 1.0, 0.2, utterance_id="utterance-canonical-b")

    assert sent == ["脆文要怎麼發"]
    assert "我聽到：脆文要怎麼發" in shown
    assert "脆文" in nv._stt_context_entities


def test_short_local_stt_uses_fast_beam(tmp_path):
    nv = _nv(tmp_path)
    captured = {}

    class Model:
        def transcribe(self, *args, **kwargs):
            captured.update(kwargs)
            return [SimpleNamespace(text="Friday 早安", avg_logprob=-0.2, no_speech_prob=0.01)], {}

    nv._model = Model()

    result = nv._local_transcribe_result([0.0] * int(V.SR * 0.8))

    assert result["ok"] is True
    assert captured["beam_size"] == 1
    assert result["beam_size"] == 1


def test_long_local_stt_keeps_accuracy_beam(tmp_path):
    nv = _nv(tmp_path)
    captured = {}

    class Model:
        def transcribe(self, *args, **kwargs):
            captured.update(kwargs)
            return [SimpleNamespace(text="請幫我整理今天房地產新聞", avg_logprob=-0.2, no_speech_prob=0.01)], {}

    nv._model = Model()

    result = nv._local_transcribe_result([0.0] * int(V.SR * 2.0))

    assert result["ok"] is True
    assert captured["beam_size"] == V.WHISPER_BEAM
    assert result["beam_size"] == V.WHISPER_BEAM


def test_default_vad_profile_lets_a_sentence_finish():
    # 2026-09-17: the fast profile (0.18 s hang, no merge) cut one spoken request
    # into four commands at every breath. A sentence gets room for a pause, and
    # a pause followed by more words is one command.
    assert 0.4 <= V.SILENCE_HANG_S <= 0.6
    assert 0.3 <= V.MIN_SPEECH_S <= 0.4
    assert 0.06 <= V.VOICE_TAIL_LOCK_S <= 0.12
    assert 0.2 <= V.VOICE_POST_SUBMIT_COOLDOWN_S <= 0.35
    assert 0.5 <= V.MERGE_QUIET_S <= 0.8
    assert 1.0 <= V.MERGE_MAX_S <= 2.0
    assert V.MEDIA_MERGE_QUIET_S <= 1.0
    assert V.MEDIA_MERGE_MAX_S <= 2.5
    assert 2.0 <= V.STT_RACE_SECOND_WAIT_S <= 2.5
    assert 0.8 <= V.LIVE_STT_FINAL_WAIT_S <= 1.2
    # Fragments that arrive while the first half is still running are joined by
    # the orb (Orb._continues_last_voice_command); capture itself stays immediate.
    assert V.VOICE_MERGE_COMMANDS is False


def test_tail_noise_after_silence_does_not_reopen_utterance():
    assert V._should_hold_speech_tail(
        rms=0.019, thresh=0.012, peak=0.06, silence=0.12, speech_len=0.8
    ) is True
    assert V._should_hold_speech_tail(
        rms=0.04, thresh=0.012, peak=0.06, silence=0.12, speech_len=0.8
    ) is True
    assert V._should_hold_speech_tail(
        rms=0.019, thresh=0.012, peak=0.06, silence=0.03, speech_len=0.8
    ) is False


def test_complete_media_command_dispatches_without_merge_wait():
    assert V._complete_media_command("開啟 YouTube 播放熱血音樂") is True
    assert V._complete_media_command("開啟 YouTube") is False
    assert V._complete_media_command("播放") is False


def test_status_for_common_command_kinds():
    assert V._status_for_command("幫我整理成 PDF") == "整理檔案中…"
    assert V._status_for_command("YouTube 播放熱血音樂") == "準備播放…"
    assert V._status_for_command("查桃園天氣") == "查天氣中…"
    assert V._status_for_command("現在幾點") == "確認時間中…"
    assert V._status_for_command("幫我截圖") == "擷取畫面中…"
    assert V._status_for_command("查實價登錄") == "查資料中…"
    assert V._status_for_command("打開 LINE") == "操作中…"


def test_default_voice_turn_dispatches_immediately_without_merge(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    sent, statuses = [], []
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", statuses.append)
    nv._model = _FakeModel("Friday 撟急??交?璇祕?寧?", avg_lp=-0.4, no_sp=0.1)

    nv._handle(b"audio", 1.0, 0.1)

    assert sent
    assert nv._pending == []
    assert statuses[-1] == "處理中…"


def test_hotword_leak_is_rejected_by_voice_decision():
    leaked = "Fry Day，開啟 截圖 停止 取消 送出 複製 貼上 發文 搜尋"
    decision = V.acceptance.decide(
        leaked, wake_name="Friday", active_conversation=False,
        wake_matched=False, avg_logprob=-0.2, no_speech_prob=0.01,
    )
    assert decision.status == "rejected"


class _FakeModel:
    def __init__(self, text, avg_lp=-1.2, no_sp=0.5):
        self.seg = SimpleNamespace(text=text, avg_logprob=avg_lp, no_speech_prob=no_sp)

    def transcribe(self, *args, **kwargs):
        return [self.seg], {}


class _QueueModel:
    def __init__(self, texts, avg_lp=-0.4, no_sp=0.1):
        self.texts = list(texts)
        self.avg_lp = avg_lp
        self.no_sp = no_sp

    def transcribe(self, *args, **kwargs):
        text = self.texts.pop(0)
        return [SimpleNamespace(text=text, avg_logprob=self.avg_lp,
                                no_speech_prob=self.no_sp)], {}


def test_youtube_media_fragments_merge_into_one_command(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    monkeypatch.setattr(V.cloud_stt, "transcribe", lambda *a, **k: {"ok": False, "reason": "off"})
    sent, statuses = [], []
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", statuses.append)
    nv._model = _QueueModel(["Friday 開啟 YouTube", "播放", "熱飯音樂"])

    nv._handle(b"audio1", 0.8, 0.1)
    nv._handle(b"audio2", 0.4, 0.1)
    nv._handle(b"audio3", 0.5, 0.1)

    assert sent == []
    assert nv._pending == ["開啟 YouTube", "播放", "熱飯音樂"]
    nv._pending_t = time.time() - (V.MEDIA_MERGE_QUIET_S + 0.2)
    nv._maybe_dispatch_pending()

    assert sent == ["開啟 YouTube，播放，熱飯音樂"]
    assert nv._pending == []


def test_sentence_with_keyi_is_not_mistaken_for_bare_confirmation():
    assert V._is_fast_turn("可以") is True
    assert V._is_fast_turn("我今天心情還可以，幫我播放一首") is False


def test_mood_music_fragments_merge_before_dispatch(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    monkeypatch.setattr(V.cloud_stt, "transcribe", lambda *a, **k: {"ok": False, "reason": "off"})
    sent = []
    nv = V.NativeVoice(
        str(tmp_path), "", sent.append, lambda: "Friday", lambda status: None
    )
    nv._awake_until = time.time() + 60
    nv._model = _QueueModel([
        "我今天心情還可以，幫我播放一首",
        "適合我現在的音樂",
    ])

    nv._handle(b"audio1", 2.5, 0.2)
    nv._handle(b"audio2", 1.0, 0.2)

    assert sent == []
    assert nv._pending == ["我今天心情還可以，幫我播放一首", "適合我現在的音樂"]
    nv._pending_t = time.time() - (V.MEDIA_MERGE_QUIET_S + 0.2)
    nv._maybe_dispatch_pending()

    assert sent == ["我今天心情還可以，幫我播放一首，適合我現在的音樂"]


def test_recognized_command_shows_provisional_transcript_before_dispatch(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    monkeypatch.setattr(V.cloud_stt, "transcribe", lambda *a, **k: {"ok": False, "reason": "off"})
    sent, partials = [], []
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", lambda s: None,
                       on_partial=partials.append)
    nv._model = _FakeModel("Friday 幫我查實佳的路", avg_lp=-0.35, no_sp=0.05)

    nv._handle(b"audio", 0.8, 0.1)

    assert "我聽到：幫我查實佳的路" in partials
    assert sent == ["幫我查實佳的路"]


def test_handle_accepts_friday_good_morning(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    sent = []
    statuses = []
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", statuses.append)
    nv._model = _FakeModel("Friday 早安")

    nv._handle(b"audio", 0.8, 0.1)

    assert sent == ["早安"]
    assert nv._pending == []
    assert statuses[-1] == "處理中…"


def test_handle_uses_cloud_stt_before_local_whisper(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    monkeypatch.setattr(V.cloud_stt, "available", lambda: True)
    monkeypatch.setattr(V.cloud_stt, "transcribe", lambda *a, **k: {
        "ok": True, "text": "Friday 早安", "reason": "ok", "latency_s": 0.8
    })
    sent = []
    statuses = []
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", statuses.append)

    nv._handle(b"audio", 0.8, 0.1)

    assert sent == ["早安"]
    assert nv._pending == []
    assert nv._model is None
    assert statuses[-1] == "處理中…"


def test_cloud_stt_result_only_formats_entities_before_routing(tmp_path, monkeypatch):
    monkeypatch.setattr(V.cloud_stt, "transcribe", lambda *a, **k: {
        "ok": True, "text": "Friday 查楊 梅金山階時價登路", "reason": "ok",
        "source": "interactions", "latency_s": 0.1,
    })
    nv = V.NativeVoice(str(tmp_path), "", lambda text: None, lambda: "Friday", lambda s: None)

    res = nv._cloud_transcribe_result(b"audio")

    assert res["text"] == "Friday 查楊梅金山階時價登路"


def test_live_stt_is_used_only_after_primary_backends_are_unavailable(tmp_path, monkeypatch):
    nv = V.NativeVoice(str(tmp_path), "", lambda text: None, lambda: "Friday", lambda s: None)

    class FakeLive:
        ready = True

        def result(self, token, timeout=0.45):
            assert token == 9
            return {
                "ok": True, "text": "Friday 幫我開啟 LINE", "avg_lp": 0.0,
                "no_sp": 0.0, "source": "cloud:live", "reason": "ok",
                "latency_s": 0.08,
            }

    nv._live_stt = FakeLive()
    monkeypatch.setattr(V.cloud_stt, "available", lambda: (_ for _ in ()).throw(
        AssertionError("HTTP cloud should not start after reliable Live STT")))

    result = nv._transcribe_audio(b"audio", 0.1, live_token=9)

    assert result["source"] == "cloud:live"
    assert nv._last_stt_race["mode"] == "gemini_live_last_resort"


def test_live_stt_english_translation_is_rejected_and_local_mandarin_wins(tmp_path, monkeypatch):
    monkeypatch.setattr(V.cloud_stt, "available", lambda: False)
    nv = V.NativeVoice(str(tmp_path), "", lambda text: None, lambda: "Friday", lambda s: None)

    class FakeLive:
        ready = True

        def result(self, token, timeout=0.45):
            return {
                "ok": True,
                "text": "Friday please open YouTube and play energetic music",
                "avg_lp": 0.0,
                "no_sp": 0.0,
                "source": "cloud:live",
                "reason": "ok",
                "latency_s": 0.08,
            }

    nv._live_stt = FakeLive()
    nv._model = object()
    monkeypatch.setattr(nv, "_local_transcribe_result", lambda audio: {
        "ok": True,
        "text": "Friday 幫我開 YouTube 播放熱血音樂",
        "avg_lp": -0.2,
        "no_sp": 0.02,
        "source": "local",
        "reason": "ok",
        "latency_s": 0.3,
    })

    result = nv._transcribe_audio(b"audio", 0.2, live_token=9)

    assert result["source"] == "local"
    assert result["text"] == "Friday 幫我開 YouTube 播放熱血音樂"


def test_gemini_fallback_can_return_an_english_utterance(tmp_path, monkeypatch):
    import time

    monkeypatch.setattr(V.cloud_stt, "available", lambda: True)
    monkeypatch.setattr(V, "STT_RACE_SECOND_WAIT_S", 0.03)
    monkeypatch.setattr(V, "STT_RACE_EMPTY_WAIT_S", 0.15)
    monkeypatch.setattr(V, "_stt_hedge_delay_s", lambda: 0.01)
    nv = V.NativeVoice(str(tmp_path), "", lambda text: None, lambda: "Friday", lambda s: None)
    nv._model = object()
    monkeypatch.setattr(nv, "_cloud_transcribe_result", lambda audio: {
        "ok": True,
        "text": "Friday please open YouTube and play energetic music",
        "avg_lp": 0.0,
        "no_sp": 0.0,
        "source": "cloud:live",
        "language": "en",
        "reason": "ok",
        "latency_s": 0.01,
    })

    def local_result(audio):
        time.sleep(0.06)
        return {
            "ok": True,
            "text": "Friday 幫我開 YouTube 播放熱血音樂",
            "avg_lp": -0.2,
            "no_sp": 0.02,
            "source": "local",
            "reason": "ok",
            "latency_s": 0.06,
        }

    monkeypatch.setattr(nv, "_local_transcribe_result", local_result)

    result = nv._transcribe_audio(b"audio", 0.2)

    assert result["source"] == "local"
    assert result["text"] == "Friday 幫我開 YouTube 播放熱血音樂"


def test_dedicated_stt_races_with_warmed_local(tmp_path, monkeypatch):
    provider = SimpleNamespace(name="relay", available=lambda: True)
    monkeypatch.setattr(V.stt_registry, "dedicated_provider", lambda: provider)
    nv = V.NativeVoice(str(tmp_path), "", lambda text: None, lambda: "Friday", lambda s: None)
    nv._model = object()
    monkeypatch.setattr(nv, "_dedicated_transcribe_result", lambda audio, provider=None, cancel_event=None: {
        "ok": True, "text": "Friday 早安", "avg_lp": 0.0, "no_sp": 0.0,
        "source": "dedicated:relay", "reason": "ok", "latency_s": 0.08,
    })
    local_calls = []
    monkeypatch.setattr(nv, "_local_transcribe_result", lambda audio: local_calls.append(audio) or {
        "ok": True, "text": "Friday 早", "avg_lp": -0.8, "no_sp": 0.2,
        "source": "local", "reason": "ok", "latency_s": 0.4,
    })

    res = nv._transcribe_audio(b"audio", 0.1)

    assert res["source"] in {"dedicated:relay", "local"}
    assert nv._last_stt_race["mode"] == "dedicated_local_parallel"
    assert nv._last_stt_race["chosen"] == res["source"]
    assert len(local_calls) == 1
    nv.stop()


def test_dedicated_and_local_use_isolated_worker_pools(tmp_path, monkeypatch):
    provider = SimpleNamespace(name="relay", available=lambda: True)
    monkeypatch.setattr(V.stt_registry, "dedicated_provider", lambda: provider)
    nv = V.NativeVoice(str(tmp_path), "", lambda text: None, lambda: "Friday", lambda s: None)
    nv._model = object()
    monkeypatch.setattr(nv, "_dedicated_transcribe_result", lambda audio, provider=None, cancel_event=None: {
        "ok": True, "text": "Friday 早安", "avg_lp": 0.0, "no_sp": 0.0,
        "source": "dedicated:relay", "reason": "ok", "latency_s": 0.01,
    })
    monkeypatch.setattr(nv, "_local_transcribe_result", lambda audio: {
        "ok": False, "text": "", "avg_lp": -9.0, "no_sp": 1.0,
        "source": "local", "reason": "skip", "latency_s": 0.01,
    })

    nv._transcribe_audio(b"one", 0.1)
    first_executors = dict(nv._stt_executors)
    nv._transcribe_audio(b"two", 0.1)

    assert first_executors["cloud"] is None
    assert first_executors["local"] is not None
    assert first_executors["dedicated"] is not None
    assert nv._stt_executors == first_executors
    nv.stop()


def test_fast_dedicated_result_does_not_wait_for_slow_local_backend(tmp_path, monkeypatch):
    provider = SimpleNamespace(name="relay", available=lambda: True)
    monkeypatch.setattr(V.stt_registry, "dedicated_provider", lambda: provider)
    nv = V.NativeVoice(str(tmp_path), "", lambda text: None, lambda: "Friday", lambda s: None)
    nv._model = object()
    release_local = threading.Event()
    local_calls = []

    monkeypatch.setattr(nv, "_dedicated_transcribe_result", lambda audio, provider=None, cancel_event=None: {
        "ok": True, "text": "Friday 早安", "avg_lp": 0.0, "no_sp": 0.0,
        "source": "dedicated:relay", "reason": "ok", "latency_s": 0.01,
    })

    def slow_local(audio):
        local_calls.append(audio)
        release_local.wait(2.0)
        return {
            "ok": True, "text": "Friday 早安", "avg_lp": -0.1, "no_sp": 0.01,
            "source": "local", "reason": "ok", "latency_s": 2.0,
        }

    monkeypatch.setattr(nv, "_local_transcribe_result", slow_local)
    try:
        elapsed = []
        for idx in range(3):
            started = time.perf_counter()
            result = nv._transcribe_audio(f"audio-{idx}".encode(), 0.1)
            elapsed.append(time.perf_counter() - started)
            assert result["source"] == "dedicated:relay"

        assert max(elapsed) < 0.3
        assert len(local_calls) >= 1
        assert nv._last_stt_race["mode"] == "dedicated_local_parallel"
    finally:
        release_local.set()
        nv.stop()


def test_cold_warmup_empty_cloud_uses_local_transcript(tmp_path, monkeypatch):
    monkeypatch.setattr(V.cloud_stt, "available", lambda: True)
    nv = V.NativeVoice(str(tmp_path), "", lambda text: None, lambda: "Friday", lambda s: None)
    nv._model_warmup_started = True
    nv._model = object()
    monkeypatch.setattr(nv, "_cloud_transcribe_result", lambda audio: {
        "ok": False, "text": "", "avg_lp": -9.0, "no_sp": 1.0,
        "source": "cloud", "reason": "timeout", "latency_s": 1.25,
    })
    monkeypatch.setattr(nv, "_local_transcribe_result", lambda audio: {
        "ok": True, "text": "Friday 早安", "avg_lp": -0.2, "no_sp": 0.02,
        "source": "local", "reason": "ok", "latency_s": 0.35,
    })

    res = nv._transcribe_audio(b"audio", 0.1)

    assert res["source"] == "local"
    assert res["text"] == "Friday 早安"
    assert nv._last_stt_race["mode"] == "dedicated_local_parallel"


def test_cold_stt_uses_reliable_cloud_without_loading_local(tmp_path, monkeypatch):
    monkeypatch.setattr(V.cloud_stt, "available", lambda: True)
    nv = V.NativeVoice(str(tmp_path), "", lambda text: None, lambda: "Friday", lambda s: None)
    monkeypatch.setattr(nv, "_cloud_transcribe_result", lambda audio: {
        "ok": True, "text": "Friday 早安", "avg_lp": 0.0, "no_sp": 0.0,
        "source": "cloud:interactions", "reason": "ok", "latency_s": 0.08,
    })

    local_calls = []

    def fail_local(audio):
        local_calls.append(audio)
        raise RuntimeError("local backend unavailable")

    monkeypatch.setattr(nv, "_local_transcribe_result", fail_local)

    res = nv._transcribe_audio(b"audio", 0.1)

    assert res["source"] == "cloud:interactions"
    assert nv._last_stt_race["mode"] == "gemini_last_resort"
    assert nv._last_stt_race["chosen"] == "cloud:interactions"
    assert len(local_calls) == 0


def test_parallel_stt_waits_for_local_when_first_result_is_weak(tmp_path, monkeypatch):
    monkeypatch.setattr(V.cloud_stt, "available", lambda: True)
    nv = V.NativeVoice(str(tmp_path), "", lambda text: None, lambda: "Friday", lambda s: None)
    nv._model = object()
    monkeypatch.setattr(nv, "_cloud_transcribe_result", lambda audio: {
        "ok": False, "text": "", "avg_lp": -9.0, "no_sp": 1.0,
        "source": "cloud", "reason": "timeout", "latency_s": 0.05,
    })
    monkeypatch.setattr(nv, "_local_transcribe_result", lambda audio: {
        "ok": True, "text": "Friday 幫我查天氣", "avg_lp": -0.2, "no_sp": 0.02,
        "source": "local", "reason": "ok", "latency_s": 0.2,
    })

    res = nv._transcribe_audio(b"audio", 0.2)

    assert res["source"] == "local"
    assert res["text"] == "Friday 幫我查天氣"
    assert nv._last_stt_race["chosen"] == "local"
    assert nv._last_stt_race["mode"] == "dedicated_local_parallel"


def test_relay_timeout_uses_warmed_local_and_records_fallback_route(tmp_path, monkeypatch):
    provider = SimpleNamespace(name="relay", available=lambda: True)
    monkeypatch.setattr(V.stt_registry, "dedicated_provider", lambda: provider)
    nv = V.NativeVoice(str(tmp_path), "", lambda text: None, lambda: "Friday", lambda s: None)
    nv._model = object()
    monkeypatch.setattr(nv, "_dedicated_transcribe_result",
                        lambda audio, provider=None, cancel_event=None: {
                            "ok": False, "text": "", "avg_lp": -9.0, "no_sp": 1.0,
                            "source": "dedicated:relay", "reason": "timeout", "latency_s": 0.05,
                        })
    monkeypatch.setattr(nv, "_local_transcribe_result", lambda audio: {
        "ok": True, "text": "Friday 幫我打開 YouTube", "avg_lp": -0.2,
        "no_sp": 0.02, "source": "local", "reason": "ok", "latency_s": 0.18,
    })
    recorded = []
    monkeypatch.setattr("app.voice.stt.runtime_state.record",
                        lambda **kwargs: recorded.append(kwargs))

    result = nv._run_stt_race(b"audio", 0.2)

    assert result["source"] == "local"
    assert recorded[-1]["route"] == "local_fallback"
    assert recorded[-1]["fallback_reason"] == "timeout"
    nv.stop()


def test_stt_hedge_delay_is_longer_on_low_core_laptop(monkeypatch):
    monkeypatch.delenv("XIAOYAN_STT_HEDGE_DELAY_S", raising=False)
    monkeypatch.setattr(V.os, "cpu_count", lambda: 4)
    assert V._stt_hedge_delay_s() == 0.55
    monkeypatch.setattr(V.os, "cpu_count", lambda: 16)
    assert V._stt_hedge_delay_s() == 0.22


def test_stt_candidate_collection_does_not_pre_reject_provider_text(tmp_path, monkeypatch):
    nv = V.NativeVoice(str(tmp_path), "", lambda text: None, lambda: "Friday", lambda s: None)
    nv._model = object()
    cloud = {
        "ok": True,
        "text": "Friday 開啟 截圖 停止 取消 送出 複製 貼上 發文 搜尋 貼圖",
        "avg_lp": 0.0,
        "no_sp": 0.0,
        "source": "cloud:interactions",
        "reason": "ok",
        "latency_s": 0.04,
    }
    local = {
        "ok": True, "text": "Friday 幫我查天氣", "avg_lp": -0.2, "no_sp": 0.02,
        "source": "local", "reason": "ok", "latency_s": 0.2,
    }

    res = nv._choose_stt_result([cloud, local], 0.2)

    texts = {item["text"] for item in res["all_candidates"]}
    assert cloud["text"] in texts
    assert local["text"] in texts
    assert cloud["candidate_confidence"] > 0.0


def test_stt_disagreement_prefers_strong_local_taiwan_term(tmp_path):
    nv = V.NativeVoice(str(tmp_path), "", lambda text: None, lambda: "Friday", lambda s: None)
    cloud = {
        "ok": True, "text": "Friday 幫我開啟大雞", "avg_lp": 0.0, "no_sp": 0.0,
        "source": "cloud:interactions", "reason": "ok", "latency_s": 0.05,
    }
    local = {
        "ok": True, "text": "Friday 幫我開啟大溪", "avg_lp": -0.1, "no_sp": 0.01,
        "source": "local", "reason": "ok", "latency_s": 0.2,
    }

    chosen = nv._choose_stt_result([cloud, local], 0.2)

    assert chosen["source"] == "local"
    assert local["lexicon_matches"] >= 1
    assert local["agreement"] < 0.94


def test_handle_accepts_friday_continue_confirmation(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    sent = []
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", lambda s: None)
    nv._model = _FakeModel("Fri Day 繼續", avg_lp=-0.49, no_sp=0.02)

    nv._handle(b"audio", 1.2, 0.3)

    assert sent == ["繼續"]
    assert nv._pending == []


def test_plausible_wake_command_is_not_rejected_by_second_confidence_gate(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    uncertain, sent, statuses = [], [], []
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", statuses.append,
                       on_uncertain=lambda text, conf, reason: uncertain.append((text, reason)))
    nv._model = _FakeModel("Friday 幫我查天氣", avg_lp=-1.9, no_sp=0.5)

    nv._handle(b"audio", 1.0, 0.1)

    assert sent == ["幫我查天氣"]
    assert nv._pending == []
    assert uncertain == []
    assert statuses[-1] == "查天氣中…"


def test_quality_approved_conversational_turn_is_ready_without_second_backend(tmp_path):
    nv = V.NativeVoice(
        str(tmp_path), "", lambda text: None, lambda: "Friday", lambda status: None,
    )
    result = {
        "ok": True,
        "text": "Friday 你有聽到我說話嗎",
        "avg_lp": -1.5,
        "no_sp": 0.97,
        "source": "local",
    }

    assert nv._stt_candidate_ready(result, peak=0.04) is True
    assert result["candidate_confidence"] > 0.0


def test_complete_youtube_command_dispatches_despite_laptop_confidence(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    sent, uncertain = [], []
    nv = V.NativeVoice(
        str(tmp_path), "", sent.append, lambda: "Friday", lambda status: None,
        on_uncertain=lambda text, confidence, reason: uncertain.append((text, reason)),
    )
    nv._model = _FakeModel(
        "Friday 幫我打開 YouTube 播放音樂",
        avg_lp=-1.45,
        no_sp=0.95,
    )

    nv._handle(b"audio", 1.4, 0.08)

    assert sent == ["幫我打開 YouTube 播放音樂"]      # what was said, not a synonym of it
    assert uncertain == []


def test_short_conversational_turn_after_wake_is_dispatched(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    sent, statuses = [], []
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", statuses.append)
    nv._model = _FakeModel("Friday 講話", avg_lp=-1.2, no_sp=0.3)

    nv._handle(b"audio", 0.8, 0.08)

    assert sent == ["講話"]
    assert nv._pending == []


def test_clear_wake_command_is_not_rejected_by_legacy_acoustic_gate(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    sent, uncertain = [], []
    nv = V.NativeVoice(
        str(tmp_path), "", sent.append, lambda: "Friday", lambda status: None,
        on_uncertain=lambda text, confidence, reason: uncertain.append((text, reason)),
    )
    nv._model = _FakeModel("Friday 早安", avg_lp=-2.05, no_sp=0.5)

    nv._handle(b"audio", 1.0, 0.1)

    assert sent == ["早安"]
    assert uncertain == []


def test_live_english_guess_is_not_shown_as_mandarin_transcript(tmp_path):
    partials = []
    nv = V.NativeVoice(
        str(tmp_path), "", lambda text: None, lambda: "Friday", lambda s: None,
        on_partial=partials.append,
    )

    nv._on_live_partial("Friday time")
    nv._on_live_partial("Friday 早安")

    assert partials == ["我聽到：Friday 早安"]


def test_standby_live_partial_keeps_named_wake_turn_only(tmp_path):
    partials = []
    nv = V.NativeVoice(
        str(tmp_path), "", lambda text: None, lambda: "Friday", lambda status: None,
        on_partial=partials.append,
    )
    nv._standby = True

    nv._on_live_partial("旁邊的人在聊天")
    nv._on_live_partial("Friday 幫我查天氣")

    assert partials == ["我聽到：Friday 幫我查天氣"]
    assert nv._last_valid_partial_text == "Friday 幫我查天氣"


def test_inactive_live_partial_does_not_promise_an_unroutable_command(tmp_path):
    partials = []
    nv = V.NativeVoice(
        str(tmp_path), "", lambda text: None, lambda: "Friday", lambda status: None,
        on_partial=partials.append,
    )

    nv._on_live_partial("幫我打開 YouTube")
    assert partials == []

    nv._awake_until = time.time() + 60
    nv._on_live_partial("幫我打開 YouTube")
    assert partials == ["我聽到：幫我打開 YouTube"]


def test_validated_partial_survives_slow_laptop_finalizer(tmp_path, monkeypatch):
    nv = V.NativeVoice(
        str(tmp_path), "", lambda text: None, lambda: "Friday", lambda status: None
    )
    nv._last_valid_partial_text = "Friday 幫我查天氣"
    nv._last_valid_partial_at = time.monotonic() - 8.0
    nv._last_valid_partial_language = "zh"
    monkeypatch.setattr(V, "VALIDATED_PARTIAL_TTL_S", 15.0)

    result = nv._validated_partial_result(peak=0.05)

    assert result["ok"] is True
    assert result["text"] == "Friday 幫我查天氣"


def test_handle_dispatches_correct_displayed_partial_when_final_is_unreliable(
        tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    sent = []
    nv = V.NativeVoice(
        str(tmp_path), "", sent.append, lambda: "Friday", lambda status: None
    )
    nv._standby = True
    nv._on_live_partial("Friday 幫我查天氣")
    monkeypatch.setattr(nv, "_transcribe_audio", lambda *args, **kwargs: {
        "ok": True,
        "text": "幫我查詢今天附近可能會下雨的天氣資訊",
        "avg_lp": -1.55,
        "no_sp": 0.52,
        "source": "local",
        "language": "zh",
    })

    nv._handle(b"audio", 1.0, 0.05, live_token=1)

    assert sent == ["幫我查天氣"]
    assert nv._standby is False


def test_recent_valid_live_subtitle_survives_finalizer_timeout(tmp_path, monkeypatch):
    from concurrent.futures import Future

    class _Live:
        ready = True

        @staticmethod
        def result(token, timeout=0.45):
            return {
                "ok": False, "text": "", "source": "cloud:live",
                "reason": "live_no_transcript", "avg_lp": -9.0, "no_sp": 1.0,
            }

    nv = V.NativeVoice(
        str(tmp_path), "", lambda text: None, lambda: "Friday", lambda status: None,
    )
    nv._model = object()
    nv._live_stt = _Live()
    nv._on_live_partial("Friday 早安")
    monkeypatch.setattr(V.cloud_stt, "available", lambda: True)
    monkeypatch.setattr(V, "STT_RACE_SECOND_WAIT_S", 0.01)
    monkeypatch.setattr(V, "STT_RACE_EMPTY_WAIT_S", 0.01)
    monkeypatch.setattr(nv, "_submit_stt", lambda *args, **kwargs: Future())

    result = nv._transcribe_audio(b"audio", 0.1, live_token=1)

    assert result["ok"] is True
    assert result["text"] == "Friday 早安"
    assert result["source"] == "cloud:live_partial"


def test_confirm_after_low_confidence_dispatches_pending_text(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    sent = []
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", lambda s: None,
                       on_uncertain=lambda text, conf, reason: None)
    nv._pending_uncertain_text = "幫我查天氣"
    nv._pending_uncertain_t = time.time()
    nv._model = _FakeModel("確認", avg_lp=-0.2, no_sp=0.02)
    nv._awake_until = time.time() + 60

    nv._handle(b"audio", 0.5, 0.2)

    assert sent == ["幫我查天氣"]
    assert nv._pending_uncertain_text == ""


def test_handle_rejects_transcribed_hotword_list(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    sent, statuses = [], []
    leaked = "Fry Day，開啟 截圖 停止 取消 送出 複製 貼上 發文 搜尋"
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", statuses.append)
    nv._model = _FakeModel(leaked, avg_lp=-0.8, no_sp=0.1)

    nv._handle(b"audio", 0.8, 0.1)

    assert sent == []
    assert nv._pending == []
    assert statuses[-1] == "聆聽中 · 沒有辨識清楚，請再說一次"


def test_followup_window_dispatches_direct_speech_immediately_by_default(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    sent, statuses = [], []
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", statuses.append)
    nv._model = _FakeModel("幫我查天氣", avg_lp=-0.4, no_sp=0.1)
    nv._awake_until = time.time() + 60

    nv._handle(b"audio", 1.0, 0.1)

    assert sent == ["幫我查天氣"]
    assert nv._pending == []
    assert statuses[-1] == "查天氣中…"


def test_handle_friday_daiji_enters_standby(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    sent, standby = [], []
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", lambda s: None,
                       on_standby=standby.append)
    nv._model = _FakeModel("Fryday Daiji", avg_lp=-0.55, no_sp=0.01)

    nv._handle(b"audio", 1.0, 0.1)

    assert nv._standby is True
    assert sent == []
    assert standby == [True]


def test_short_but_clear_bare_wake_word_opens_followup_window(tmp_path, monkeypatch):
    spoken, statuses = [], []
    monkeypatch.setattr(V.voice_out, "speak", spoken.append)
    nv = V.NativeVoice(str(tmp_path), "", lambda text: None, lambda: "Friday",
                       statuses.append)
    nv._model = _FakeModel("Fry Day", avg_lp=-0.55, no_sp=0.08)

    nv._handle(b"audio", 0.5, 0.115)

    assert nv._awake_until > time.time()
    assert statuses[-1] == "我醒著了 · 直接講就好"
    assert spoken[-1] == "我在，請說。"


def test_standby_rejects_ambient_bare_wake_hallucination_silently(tmp_path, monkeypatch):
    spoken, statuses = [], []
    monkeypatch.setattr(V.voice_out, "speak", spoken.append)
    nv = V.NativeVoice(
        str(tmp_path), "", lambda text: None, lambda: "Friday", statuses.append
    )
    nv._standby = True
    nv._model = _FakeModel("Fry Day", avg_lp=-1.05, no_sp=0.56)

    nv._handle(b"ambient", 0.5, 0.027)

    assert nv._standby is True
    assert nv._awake_until == 0.0
    assert spoken == []
    assert statuses[-1] == "休息中 · 只聽名字，不上傳"


def test_standby_backend_failure_is_silent(tmp_path):
    statuses = []
    nv = V.NativeVoice(
        str(tmp_path), "", lambda text: None, lambda: "Friday", statuses.append
    )
    nv._standby = True
    nv._model = object()                  # the recogniser on this computer is ready

    nv._mark_unclear("likely_background_noise")
    nv._mark_recognition_busy("stt_service_unavailable")

    assert statuses == ["休息中 · 只聽名字，不上傳"] * 2

    # Without one, resting cannot hear the name - and does not claim to.
    nv._model = None
    nv._mark_unclear("standby_no_local_stt")
    assert statuses[-1] == V.NativeVoice.STANDBY_DEAF_STATUS
    assert "只聽名字" not in statuses[-1]


def test_short_clear_wake_then_command_reaches_router(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    nv = V.NativeVoice(
        str(tmp_path), "", sent.append, lambda: "Friday", lambda status: None
    )
    nv._model = _FakeModel("Fry Day", avg_lp=-0.55, no_sp=0.08)
    nv._handle(b"wake", 0.5, 0.115)

    nv._model = _FakeModel("幫我查楊梅天氣", avg_lp=-0.32, no_sp=0.02)
    nv._handle(b"command", 1.4, 0.12)

    assert sent == ["幫我查楊梅天氣"]


def test_dispatch_deduplicates_spacing_and_punctuation_variants(tmp_path):
    sent, statuses = [], []
    nv = V.NativeVoice(
        str(tmp_path), "", sent.append, lambda: "Friday", statuses.append
    )

    nv._dispatch_text("幫我打開 YouTube。", "cloud")
    nv._dispatch_text("幫我打開YouTube", "local")

    assert sent == ["幫我打開 YouTube。"]
    assert statuses[-1] == "處理中 · 這句剛剛收過了"


def test_dispatch_rejects_recent_tts_echo_but_keeps_interrupt(tmp_path, monkeypatch):
    sent, statuses = [], []
    nv = V.NativeVoice(
        str(tmp_path), "", sent.append, lambda: "Friday", statuses.append
    )
    monkeypatch.setattr(V.voice_out, "is_recent_echo", lambda text: "打開我的FB" in text)

    nv._dispatch_text("好的，我現在幫您打開我的FB", "cloud")
    nv._dispatch_text("停", "cloud")

    assert sent == ["停"]
    assert "對話中" in statuses[0]


def test_weak_bare_wake_word_is_ignored_without_retry_prompt(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    sent, statuses = [], []
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", statuses.append)
    nv._model = _FakeModel("Fri Day", avg_lp=-1.05, no_sp=0.25)

    nv._handle(b"audio", 0.6, 0.03)

    assert sent == []
    assert nv._pending == []
    assert statuses[-1] == "聆聽中"


def test_a_ready_local_guess_waits_a_moment_for_the_cloud_and_the_cloud_wins(tmp_path, monkeypatch):
    """Local Whisper finished first and its guess was taken after 0.06 s, although the
    cloud hears far better (CER 22 % vs ~9 % under room noise, 2026-11-04)."""
    import time as _time

    provider = SimpleNamespace(name="gemini_cloud_stt", available=lambda: True)
    monkeypatch.setattr(V.stt_registry, "dedicated_provider", lambda: provider)
    nv = V.NativeVoice(str(tmp_path), "", lambda text: None, lambda: "小言", lambda s: None)
    nv._model = object()

    def cloud(audio, provider=None, cancel_event=None):
        _time.sleep(0.35)          # lands after the local guess, inside the wait
        return {"ok": True, "text": "小言打開 Chrome 搜尋台北天氣", "avg_lp": -0.25,
                "no_sp": 0.05, "confidence": 0.85, "source": "dedicated:gemini_cloud_stt",
                "reason": "ok", "latency_s": 0.35}

    monkeypatch.setattr(nv, "_dedicated_transcribe_result", cloud)
    monkeypatch.setattr(nv, "_local_transcribe_result", lambda audio: {
        "ok": True, "text": "小言開啟收拾臺北天氣", "avg_lp": -0.1, "no_sp": 0.01,
        "source": "local", "reason": "ok", "latency_s": 0.05,
    })

    result = nv._run_stt_race(b"audio", 0.2)

    assert result["source"] == "dedicated:gemini_cloud_stt"
    assert result["text"] == "小言打開 Chrome 搜尋台北天氣"
    nv.stop()
