from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def test_whisper_worker_has_no_default_prompt_or_command_hotword_list():
    text = (ROOT / "app" / "voice" / "stt" / "whisper_worker.py").read_text(
        encoding="utf-8")
    assert 'ap.add_argument("--initial-prompt", default="")' in text
    assert "以下是繁體中文的句子" not in text


def test_voice_installer_selects_and_warms_benchmarked_model():
    text = (ROOT / "scripts" / "install_voice_engine.ps1").read_text(
        encoding="utf-8")
    assert "select_whisper_model" in text
    assert "np.zeros(1600" in text
    assert "downloaded and warmed" in text
    assert 'else { "small" }' not in text


def test_first_run_launcher_uses_same_model_selector_and_warms_before_stamp():
    text = (ROOT / "app" / "bootstrap" / "launcher.py").read_text(encoding="utf-8")
    assert "select_whisper_model" in text
    assert "np.zeros(1600" in text
    assert "voice model ready and warmed" in text
    assert text.index("voice model ready and warmed") < text.index(
        "inst.voice_model_stamp.write_text(model"
    )
