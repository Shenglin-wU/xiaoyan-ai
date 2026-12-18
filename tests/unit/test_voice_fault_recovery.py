def test_stt_failure_leaves_recognition_state_and_prompts_retry(monkeypatch, tmp_path):
    from app.orb import voice_native

    statuses = []
    recorded = []
    voice = voice_native.NativeVoice(
        str(tmp_path), "", lambda text: None, lambda: "Friday",
        statuses.append,
    )
    monkeypatch.setattr(voice, "_transcribe_audio", lambda audio, peak: {
        "ok": False,
        "text": "",
        "source": "cloud",
        "reason": "TimeoutError",
        "avg_lp": -9.0,
        "no_sp": 1.0,
    })
    monkeypatch.setattr(voice_native.latency_metrics, "record_recognition",
                        lambda **kwargs: recorded.append(kwargs))

    voice._handle([], 0.8, 0.05, submitted_at=0.0)

    assert voice._active_reported is False
    assert "請再說一次" in statuses[-1]
    # A timeout is the recogniser failing, not the owner speaking unclearly.
    assert "連線不穩" in statuses[-1] and "沒有辨識清楚" not in statuses[-1]
    assert voice._unclear_count == 0
    assert recorded[-1]["success"] is False


def test_repeated_stt_failure_does_not_recalibrate_microphone(monkeypatch, tmp_path):
    from app.orb import voice_native

    statuses = []
    voice = voice_native.NativeVoice(
        str(tmp_path), "", lambda text: None, lambda: "Friday", statuses.append,
    )
    monkeypatch.setattr(voice, "_transcribe_audio", lambda audio, peak: {
        "ok": False,
        "text": "",
        "source": "cloud",
        "reason": "empty_cloud",
        "avg_lp": -9.0,
        "no_sp": 1.0,
    })
    monkeypatch.setattr(voice_native.latency_metrics, "record_recognition", lambda **kwargs: None)

    voice._handle([], 0.8, 0.05, submitted_at=0.0)
    voice._handle([], 0.8, 0.05, submitted_at=0.0)
    voice._handle([], 0.8, 0.05, submitted_at=0.0)

    assert statuses[-2] == "聆聽中 · 沒有辨識清楚，請再說一次"
    assert statuses[-1] == "我有聽到，但沒有辨識清楚，請靠近麥克風再說一次"
    assert voice._mic_candidate_cursor == 0
    assert voice._mic_error_kind == ""


def test_stt_backend_busy_does_not_recalibrate_microphone(monkeypatch, tmp_path):
    from app.orb import voice_native

    statuses = []
    voice = voice_native.NativeVoice(
        str(tmp_path), "", lambda text: None, lambda: "Friday", statuses.append,
    )
    monkeypatch.setattr(voice, "_transcribe_audio", lambda audio, peak: {
        "ok": False,
        "text": "",
        "source": "none",
        "reason": "stt_backend_busy",
        "avg_lp": -9.0,
        "no_sp": 1.0,
    })
    monkeypatch.setattr(voice_native.latency_metrics, "record_recognition", lambda **kwargs: None)

    voice._handle([], 0.8, 0.05, submitted_at=0.0)
    voice._handle([], 0.8, 0.05, submitted_at=0.0)

    assert statuses[-1] == "語音辨識正在處理，請稍等…"
    assert voice._mic_candidate_cursor == 0
    assert voice._mic_error_kind == ""


def test_clear_transcript_resets_unclear_count(monkeypatch, tmp_path):
    from app.orb import voice_native

    sent = []
    statuses = []
    voice = voice_native.NativeVoice(
        str(tmp_path), "", sent.append, lambda: "Friday", statuses.append,
    )
    voice._unclear_count = 2
    monkeypatch.setattr(voice, "_transcribe_audio", lambda audio, peak: {
        "ok": True,
        "text": "Friday 早安",
        "source": "cloud:interactions",
        "reason": "ok",
        "avg_lp": 0.0,
        "no_sp": 0.0,
    })
    monkeypatch.setattr(voice_native.latency_metrics, "record_recognition", lambda **kwargs: None)

    voice._handle([], 0.8, 0.15, submitted_at=0.0)

    assert sent == ["早安"]
    assert voice._unclear_count == 0
    assert statuses[-1] == "處理中…"


def test_stt_worker_exception_clears_active_state(monkeypatch, tmp_path):
    from app.orb import voice_native

    statuses = []
    recorded = []
    voice = voice_native.NativeVoice(
        str(tmp_path), "", lambda text: None, lambda: "Friday", statuses.append,
    )
    voice._run = True

    class Queue:
        def __init__(self):
            self.calls = 0

        def get(self, timeout):
            self.calls += 1
            if self.calls == 1:
                return ([], 0.5, 0.05, 0.0)
            voice._run = False
            raise RuntimeError("stop")

        def empty(self):
            return True

    voice._stt_q = Queue()
    monkeypatch.setattr(voice, "_handle", lambda *args: (_ for _ in ()).throw(ValueError("boom")))
    monkeypatch.setattr(voice, "_maybe_dispatch_pending", lambda: None)
    monkeypatch.setattr(voice_native.latency_metrics, "record_recognition",
                        lambda **kwargs: recorded.append(kwargs))

    voice._stt_worker()

    assert any("語音辨識暫時失敗" in status for status in statuses)
    assert recorded[0]["reason"] == "ValueError"
