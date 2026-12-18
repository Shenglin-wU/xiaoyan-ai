from app.orb import voice_out


class _ImmediateThread:
    def __init__(self, target, args=(), daemon=False):
        self.target = target
        self.args = args

    def start(self):
        self.target(*self.args)


def test_voice_output_gate_blocks_speech_thread(monkeypatch):
    calls = []
    monkeypatch.setattr(voice_out, "_worker", lambda text, g: calls.append((text, g)))
    monkeypatch.setattr(voice_out.threading, "Thread", _ImmediateThread)

    voice_out.set_enabled(False)
    voice_out.speak("不應該出聲")
    assert calls == []

    voice_out.set_enabled(True)
    voice_out.speak("可以出聲")
    assert calls and calls[0][0] == "可以出聲"


def test_voice_output_does_not_speak_raw_urls(monkeypatch):
    calls = []
    monkeypatch.setattr(voice_out, "_worker", lambda text, g: calls.append(text))
    monkeypatch.setattr(voice_out.threading, "Thread", _ImmediateThread)

    voice_out.set_enabled(True)
    voice_out.speak("請看 https://example.com/a?b=1")

    assert calls
    assert "https://" not in calls[0]
    assert "連結已放在畫面上" in calls[0]


def test_voice_output_keeps_markdown_link_label():
    assert voice_out._prepare_speech_text("下載：[報告](https://example.com/report.pdf)") == "下載：報告"


def test_voice_output_marks_speaking_before_worker_thread_starts(monkeypatch):
    observed = []

    class DeferredThread:
        def __init__(self, target, args=(), daemon=False):
            self.target = target
            self.args = args

        def start(self):
            observed.append(voice_out.is_speaking())

    monkeypatch.setattr(voice_out.threading, "Thread", DeferredThread)
    voice_out.set_enabled(True)
    voice_out.stop()

    assert voice_out.speak("收到，我來處理。") is True
    assert observed == [True]
    voice_out.stop()


def test_recent_speech_echo_matches_exact_and_close_transcripts(monkeypatch):
    voice_out._speech_history.clear()
    voice_out._remember_speech("BOSS，好的，我現在幫您打開我的 FB。")

    assert voice_out.is_recent_echo("好的我現在幫您打開我的FB") is True
    assert voice_out.is_recent_echo("現在幫您打開我的FB") is True
    assert voice_out.is_recent_echo("幫我查楊梅天氣") is False


def test_echo_guard_uses_playback_length_and_can_be_skipped_for_barge_in(monkeypatch):
    voice_out._speaking.clear()
    monkeypatch.setattr(voice_out.time, "monotonic", lambda: 100.0)
    voice_out._speech_started_monotonic = 90.0
    voice_out._echo_tail_until = 0.0

    voice_out._mark_playback_ended(suppress_echo_tail=True)

    assert voice_out.echo_guard_remaining(now=100.2) == 0.6
    voice_out._speech_started_monotonic = 99.0
    voice_out._mark_playback_ended(suppress_echo_tail=False)
    assert voice_out.echo_guard_remaining(now=100.0) == 0.0


def test_disabling_voice_output_stops_current_speech(monkeypatch):
    stopped = []
    monkeypatch.setattr(voice_out, "stop", lambda: stopped.append(True))

    voice_out.set_enabled(False)
    assert stopped == [True]

    voice_out.set_enabled(True)


def test_neural_voice_failure_falls_back_to_os_voice_by_default(monkeypatch):
    calls = []
    monkeypatch.setattr(voice_out, "_edge", lambda text, g: False)
    monkeypatch.setattr(voice_out, "_sapi", lambda text, g: calls.append(("sapi", text)))
    monkeypatch.setattr(voice_out, "_say", lambda text, g: calls.append(("say", text)))
    monkeypatch.setattr(voice_out, "_ALLOW_SAPI_FALLBACK", True)
    voice_out._gen["n"] = 999

    voice_out._worker("神經語音失敗也要有聲音", 999)

    assert calls == [("sapi", "神經語音失敗也要有聲音")]


def test_os_voice_fallback_can_be_explicitly_disabled(monkeypatch):
    calls = []
    monkeypatch.setattr(voice_out, "_edge", lambda text, g: False)
    monkeypatch.setattr(voice_out, "_sapi", lambda text, g: calls.append(("sapi", text)))
    monkeypatch.setattr(voice_out, "_say", lambda text, g: calls.append(("say", text)))
    monkeypatch.setattr(voice_out, "_ALLOW_SAPI_FALLBACK", False)
    voice_out._gen["n"] = 998

    voice_out._worker("不要使用備援語音", 998)

    assert calls == []


def test_voice_output_synthesizes_in_chunks(monkeypatch):
    calls = []
    monkeypatch.setattr(voice_out, "_edge", lambda text, g: calls.append(text) or True)
    voice_out._gen["n"] = 999

    voice_out._worker("收到，我先查資料。完成後會放在畫面上。", 999)

    assert len(calls) >= 2
    assert calls[0].startswith("收到")


def test_voice_output_keeps_speaking_flag_across_all_chunks(monkeypatch):
    states = []
    monkeypatch.setattr(voice_out, "_chunks", lambda text: ["第一段。", "第二段。", "第三段。"])

    def fake_edge(text, g):
        states.append(voice_out.is_speaking())
        return True

    monkeypatch.setattr(voice_out, "_edge", fake_edge)
    voice_out._gen["n"] = 1000

    voice_out._worker("第一段。第二段。第三段。", 1000)

    assert states == [True, True, True]
    assert voice_out.is_speaking() is False


def test_voice_output_continues_after_one_chunk_failure(monkeypatch):
    calls = []
    monkeypatch.setattr(voice_out, "_chunks", lambda text: ["第一段。", "第二段。", "第三段。"])

    def fake_edge(text, g):
        calls.append(text)
        return text != "第二段。"

    monkeypatch.setattr(voice_out, "_edge", fake_edge)
    voice_out._gen["n"] = 1001

    voice_out._worker("第一段。第二段。第三段。", 1001)

    assert calls == ["第一段。", "第二段。", "第二段。", "第三段。"]
