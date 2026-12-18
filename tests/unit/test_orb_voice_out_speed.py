from app.orb import voice_out
import sys
import types


def test_edge_tts_rate_is_fast_but_natural():
    assert voice_out._RATE == "+15%"


def test_prefetches_next_tts_chunk(monkeypatch):
    synthesized = []
    played = []

    monkeypatch.setattr(voice_out, "_chunks", lambda text: ["第一段。", "第二段。", "第三段。"])
    monkeypatch.setattr(voice_out, "_synth_edge_file",
                        lambda text: synthesized.append(text) or f"{text}.mp3")
    monkeypatch.setattr(voice_out, "_play_audio_file",
                        lambda path, g: played.append(path) or True)
    voice_out._gen["n"] = 2001

    voice_out._worker("第一段。第二段。第三段。", 2001)

    assert synthesized == ["第一段。", "第二段。", "第三段。"]
    assert played == ["第一段。.mp3", "第二段。.mp3", "第三段。.mp3"]


def test_short_tts_cache_reuses_synthesized_file(tmp_path, monkeypatch):
    monkeypatch.setattr(voice_out, "_DATA", str(tmp_path))

    calls = []

    class FakeCommunicate:
        def __init__(self, text, voice, rate):
            calls.append((text, voice, rate))
            self.text = text

        async def save(self, path):
            with open(path, "wb") as f:
                f.write(("mp3:" + self.text).encode("utf-8"))

    fake_edge_tts = types.SimpleNamespace(Communicate=FakeCommunicate)
    monkeypatch.setitem(sys.modules, "edge_tts", fake_edge_tts)

    p1 = voice_out._synth_edge_file("收到，我來處理。")
    p2 = voice_out._synth_edge_file("收到，我來處理。")

    assert p1 == p2
    assert len(calls) == 1
    assert voice_out._is_cached_audio(p1) is True


def test_tts_started_callback_runs_once():
    calls = []
    voice_out._start_callbacks[9911] = lambda: calls.append("started")

    voice_out._notify_started(9911)
    voice_out._notify_started(9911)

    assert calls == ["started"]


def test_temporary_audio_is_not_mistaken_for_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(voice_out, "_DATA", str(tmp_path))
    temp_path = tmp_path / "tts_cache" / "xiaoyan-tts-abc.mp3"
    temp_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path.write_bytes(b"x")

    assert voice_out._is_cached_audio(str(temp_path)) is False


def test_prewarm_accepts_extra_phrases(monkeypatch):
    warmed = []
    monkeypatch.setattr(voice_out, "_synth_edge_file", lambda text: warmed.append(text) or "x.mp3")
    voice_out.set_enabled(True)

    voice_out.prewarm_common_phrases(["BOSS，收到，我來處理。", "收到，我來處理。"])

    assert "BOSS，收到，我來處理。" in warmed
    assert warmed.count("收到，我來處理。") == 1
