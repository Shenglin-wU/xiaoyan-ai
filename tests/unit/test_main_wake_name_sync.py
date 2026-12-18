from __future__ import annotations

from app import main


def test_startup_restores_custom_name_into_voice_runtime(monkeypatch):
    configured: dict[str, str] = {}
    monkeypatch.setattr(
        "app.voice.wake_names.configured_name",
        lambda default="小言": "小安",
    )
    monkeypatch.setattr(
        "app.voice.runtime.configure",
        lambda **kwargs: configured.update(kwargs),
    )

    assert main._sync_voice_wake_name() == "小安"
    assert configured == {"wakeword": "小安"}
