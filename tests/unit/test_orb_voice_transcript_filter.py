from types import SimpleNamespace

from app.orb import voice_native as V


class _FakeModel:
    def __init__(self, text, avg_lp=-0.4, no_sp=0.1):
        self.seg = SimpleNamespace(text=text, avg_logprob=avg_lp, no_speech_prob=no_sp)

    def transcribe(self, *args, **kwargs):
        return [self.seg], {}


def test_orb_rejects_ui_word_hallucination_before_dispatch(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    sent = []
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", lambda s: None)
    nv._model = _FakeModel("Friday 開啟 截圖 停止 取消 送出 複製 貼上 發文 搜尋 貼圖")

    nv._handle(b"audio", 1.0, 0.1)

    assert sent == []
    assert nv._pending == []


def test_orb_dispatches_incomplete_high_risk_command_for_confirmation(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    sent = []
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", lambda s: None)
    nv._model = _FakeModel("Friday 幫我發")

    nv._handle(b"audio", 1.0, 0.1)

    assert sent == ["幫我發"]
    assert nv._pending == []


def test_orb_rejects_low_audio_confidence_environment_text(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    sent, statuses = [], []
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", statuses.append)
    nv._model = _FakeModel(
        "今天心情好像很舒服所以我要走走",
        avg_lp=-1.5,
        no_sp=0.76,
    )

    nv._handle(b"audio", 1.0, 0.1)

    assert sent == []
    assert nv._pending == []
    assert statuses[-1] == "聆聽中 · 沒有辨識清楚，請再說一次"


def test_orb_followup_clear_command_still_reaches_pending_queue(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    sent = []
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", lambda s: None)
    nv._model = _FakeModel("幫我整理資料轉成 PDF")
    nv._awake_until = __import__("time").time() + 60

    nv._handle(b"audio", 1.0, 0.1)

    assert sent == ["幫我整理資料轉成 PDF"]
    assert nv._pending == []


def test_orb_does_not_rewrite_real_estate_homophones_without_nbest_evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(V.voice_out, "speak", lambda text: None)
    sent = []
    nv = V.NativeVoice(str(tmp_path), "", sent.append, lambda: "Friday", lambda s: None)
    nv._model = _FakeModel("Friday 幫我查楊梅中正路時價登陸")

    nv._handle(b"audio", 1.0, 0.1)

    assert sent == ["幫我查楊梅中正路時價登陸"]
    assert nv._pending == []
