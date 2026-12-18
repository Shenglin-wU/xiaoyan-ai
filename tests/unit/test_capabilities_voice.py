"""Capability awareness + voice scaffolding unit tests."""

from app import voice
from app.agent import capabilities


def test_capability_snapshot_shape():
    s = capabilities.snapshot()
    for key in ("browser", "desktop", "file", "clipboard", "voice_input",
                "voice_output", "wakeword", "image_generation", "skills"):
        assert key in s
    for axis in ("supported", "available", "authorized", "healthy"):
        assert axis in s["file"]
    assert "authorized_workspaces" in s["file"]


def test_capability_summary_is_honest_not_browser_only():
    sentence = capabilities.summary_sentence()
    assert "安全流程" in sentence
    assert "不會假裝完成" in sentence


def test_voice_input_honest_without_openai_key(monkeypatch):
    # With no OpenAI key, server STT is honestly unavailable (never a fake one).
    monkeypatch.setattr("app.security.keystore.get_api_key", lambda p: None)
    assert voice.select_stt() is None


def test_wakeword_is_not_pretending_to_listen():
    # Transcript-level wake detection is real, but it must NOT claim always-on
    # background acoustic listening — that honesty guarantee is the point here.
    st = voice.status()
    wake = st["wakeword"]
    assert wake["available"] is True and wake["mode"] == "transcript_level"
    assert wake["background_acoustic"] is False


def test_voice_output_provider_selection():
    import sys

    tts = voice.select_tts()
    if sys.platform == "win32":
        assert tts is not None and tts.name == "windows_sapi"


def test_image_generation_is_wired_for_draft_artifacts():
    s = capabilities.snapshot()
    assert s["image_generation"]["supported"] is True
    assert s["image_generation"]["available"] is True
    assert s["image_generation"]["provider"] == "local_svg_artifact"
    assert "產生社群草稿配圖" in capabilities.summary_sentence()
