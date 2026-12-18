"""Wake-on-name has to be installable, and its blockers have to be sayable."""

from __future__ import annotations

import pathlib

import re
from pathlib import Path

from app import paths
from app.voice import standby_runtime
from app.voice.wakeword import kws_bridge

ROOT = Path(__file__).resolve().parents[2]


def test_the_engine_is_installed_where_the_runtime_looks_for_it():
    """The setup script hardcoded <repo>/runtime while the bridge resolves DATA_ROOT.

    Those coincide only in a dev tree. On an installed copy DATA_ROOT is under
    AppData, so the engine landed in one place and was looked for in another —
    live_available() could never become true however many times it was installed.
    """
    source = (ROOT / "scripts" / "setup_kws_wakeword.py").read_text(encoding="utf-8")
    assert 'ENGINE = paths.DATA_ROOT / "voice_engines" / "kws"' in source
    assert 'ROOT / "runtime" / "voice_engines"' not in source
    # And the bridge agrees with that location.
    assert str(paths.DATA_ROOT) in str(kws_bridge.kws_python())


def test_the_voice_installer_offers_the_wake_word_engine():
    """Nothing called setup_kws_wakeword.py, so a shipped build could never wake
    on a name — the feature existed only on a developer machine."""
    ps1 = (ROOT / "scripts" / "install_voice_engine.ps1").read_text(encoding="utf-8")
    assert "setup_kws_wakeword.py" in ps1
    # It must not abort the whole voice install: STT still works without wake-word.
    assert "warn" in ps1.lower()


def test_the_installer_writes_where_the_app_reads():
    """It downloaded a second full Whisper model into <install dir>/runtime, which
    the app never reads; on a fresh machine the model landed where STT could not
    find it."""
    ps1 = (ROOT / "scripts" / "install_voice_engine.ps1").read_text(encoding="utf-8")
    assert "XIAOYAN_DATA_ROOT" in ps1
    assert not re.search(r'Join-Path \$root "runtime\\whisper_models"', ps1)


def test_status_says_which_blocker_it_is(monkeypatch):
    """「engine_available: false」 cannot be acted on. A missing engine and an
    unpronounceable name need different fixes."""
    monkeypatch.setattr(kws_bridge, "live_available", lambda: False)
    blocked = standby_runtime.status()
    assert blocked["blocked_by"] == "engine_not_installed"
    assert "喚醒詞引擎" in blocked["hint"]

    # 「Friday」 used to be the example here, because only the Mandarin model existed.
    # It is a supported name now, so the case this pins is a name NO model can hear.
    monkeypatch.setattr(kws_bridge, "live_available", lambda: True)
    monkeypatch.setattr(standby_runtime, "wake_word", lambda: "01")
    named = standby_runtime.status()
    assert named["blocked_by"] == "wake_word_not_pronounceable"
    assert "01" in named["hint"]

    monkeypatch.setattr(standby_runtime, "wake_word", lambda: "Friday")
    assert standby_runtime.status()["blocked_by"] == ""


def test_status_never_starts_the_spotter_subprocess(monkeypatch):
    """Status is polled, and probing spawns the engine. It must also not touch the
    engine while the user has standby switched off — an existing invariant this
    nearly broke."""
    probed = {"n": 0}
    monkeypatch.setattr(kws_bridge, "live_available", lambda: True)
    monkeypatch.setattr(kws_bridge, "probe_wake_word",
                        lambda name: probed.__setitem__("n", probed["n"] + 1) or {"ok": True})

    standby_runtime.status()

    assert probed["n"] == 0


def test_a_working_setup_reports_no_blocker(monkeypatch):
    monkeypatch.setattr(kws_bridge, "live_available", lambda: True)
    monkeypatch.setattr(standby_runtime, "wake_word", lambda: "小言")
    monkeypatch.setattr(standby_runtime, "_last_blocker", "")
    assert standby_runtime.status()["blocked_by"] == ""
    assert standby_runtime.status()["hint"] == ""


def test_a_latin_name_cannot_be_a_wake_word_but_a_chinese_one_can():
    """A real engine call — skipped honestly when the engine is not installed.

    It used to assert that 「Friday」 fails. That was a statement about the only
    model that could be installed, not about the name, and it becomes wrong the
    moment the English model is present. probe_wake_word also loads the model dir
    for the CONFIGURED name, so asking it about some other name is not meaningful
    either way. What is true regardless of which model is installed: the name the
    machine is configured with must probe OK, and a name with nothing to
    pronounce must not."""
    import pytest

    from app.voice import wake_names

    if not kws_bridge.live_available():
        pytest.skip("KWS engine not installed on this machine")
    assert kws_bridge.probe_wake_word(wake_names.configured_name())["ok"] is True
    assert kws_bridge.probe_wake_word("01")["ok"] is False


def test_a_blocker_from_one_name_is_not_reported_against_another(monkeypatch):
    """Found by review. The remembered blocker was global, so failing with a name
    the spotter cannot tokenise and then choosing a Chinese one kept telling the
    user 「小言 cannot be a wake word」 — about a name that works."""
    from app.voice import standby_runtime as sr

    monkeypatch.setattr(sr.kws_bridge, "live_available", lambda: True)
    monkeypatch.setattr(sr, "is_enabled", lambda: True)
    monkeypatch.setattr(sr, "_service", None, raising=False)
    monkeypatch.setattr(sr, "_last_blocker", "wake_word_not_pronounceable", raising=False)
    monkeypatch.setattr(sr, "_last_blocker_for", "Friday", raising=False)

    monkeypatch.setattr(sr, "wake_word", lambda: "Friday")
    assert sr.status()["blocked_by"] == "wake_word_not_pronounceable"

    monkeypatch.setattr(sr, "wake_word", lambda: "小言")
    after_rename = sr.status()
    assert after_rename["blocked_by"] == "", after_rename["hint"]
    assert "小言" not in after_rename["hint"]


def test_the_model_follows_the_name_the_user_chose():
    """The product supported only Chinese names, and said so as if the NAME were
    at fault. Upstream publishes an English model too; the choice is derived from
    the wake word instead of pinned in three places."""
    from app.voice.wakeword import kws_models

    assert kws_models.for_wake_word("小言") is kws_models.MANDARIN
    assert kws_models.for_wake_word("FRIDAY") is kws_models.ENGLISH
    # A mixed name takes Mandarin: that is the part someone calls out. Claiming that
    # was not enough — the whole string used to reach the pinyin tokeniser, which has
    # no entry for "AI", so the name that was said to be supported always failed.
    assert kws_models.for_wake_word("小言 AI") is kws_models.MANDARIN
    assert kws_models.callable_part("小言 AI") == "小言"
    assert kws_models.callable_part("小言AI") == "小言"
    # Single-script names are passed through untouched.
    assert kws_models.callable_part("小言") == "小言"
    assert kws_models.callable_part("FRIDAY") == "FRIDAY"
    # The English model's vocabulary is uppercase (HEY SIRI / ALEXA are its own
    # examples). A real probe returned tokens for FRIDAY and IndexError for
    # Friday, so the casing is normalised rather than left to the user.
    assert kws_models.callable_part("Friday") == "FRIDAY"
    assert kws_models.callable_part("friday") == "FRIDAY"


def test_the_model_choice_has_exactly_one_definition():
    """It was written out in kws_bridge AND the setup script, which is how one copy
    could not know the other had a second model available."""
    import re

    for path in ("app/voice/wakeword/kws_bridge.py", "scripts/setup_kws_wakeword.py",
                 "app/voice/wakeword/kws_worker.py"):
        source = pathlib.Path(path).read_text(encoding="utf-8")
        assert not re.search(r'"sherpa-onnx-kws-[a-z]', source), path
    owner = pathlib.Path("app/voice/wakeword/kws_models.py").read_text(encoding="utf-8")
    assert owner.count('name="sherpa-onnx-kws-') == 2


def test_an_english_name_is_no_longer_called_unusable():
    from app.voice import wake_names

    assert wake_names.can_be_wake_word("FRIDAY") is True
    assert wake_names.can_be_wake_word("小言") is True
    # Still honest about what no model can hear.
    assert wake_names.can_be_wake_word("01") is False


def test_the_tokeniser_follows_the_installed_model_not_the_name(tmp_path):
    """A leftover model from a previous name must be tokenised the way IT needs."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "kws_worker_probe", "app/voice/wakeword/kws_worker.py")
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)

    mandarin = tmp_path / "mandarin"
    mandarin.mkdir()
    assert worker._tokeniser_for(mandarin) == ("ppinyin", "")

    english = tmp_path / "english"
    english.mkdir()
    (english / "bpe.model").write_bytes(b"x")
    kind, bpe = worker._tokeniser_for(english)
    assert kind == "bpe" and bpe.endswith("bpe.model")


def test_the_spotter_is_asked_for_the_part_it_can_tokenise():
    """Found by review: the command still carried the whole mixed name."""
    from app.voice.wakeword import kws_bridge

    cmd = kws_bridge.live_command("小言 AI")
    assert cmd[cmd.index("--wake-word") + 1] == "小言"
    assert kws_bridge.live_command("FRIDAY")[-5] == "FRIDAY"


def test_probing_a_name_loads_that_name_s_model(monkeypatch):
    """model_dir() always resolved the CONFIGURED name, so probing any other name
    loaded a model that could not tokenise it and failed about the wrong thing."""
    from app.voice.wakeword import kws_bridge, kws_models

    monkeypatch.delenv("XIAOYAN_KWS_MODEL_DIR", raising=False)
    assert kws_bridge.model_dir("小言").name == kws_models.MANDARIN.name
    assert kws_bridge.model_dir("FRIDAY").name == kws_models.ENGLISH.name
