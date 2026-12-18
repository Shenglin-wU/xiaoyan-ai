from __future__ import annotations

import pytest

from app.api import settings
from app.voice import wake_names

pytestmark = pytest.mark.usefixtures("friday_owner")


def test_custom_name_does_not_enable_product_or_test_defaults():
    assert wake_names.variants(["小安"]) == ["小安"]
    assert "Friday" not in wake_names.variants(["小安"])
    assert "小言" not in wake_names.variants(["小安"])


def test_known_aliases_only_follow_the_configured_name():
    friday = wake_names.variants(["Friday"])
    assert "Friday" in friday
    assert "Fry Day" in friday
    assert "小言" not in friday


def test_configured_name_is_normalized_and_bounded(monkeypatch):
    monkeypatch.setattr(
        "app.db.database.get_setting",
        lambda key, default=None: f"  {'安' * 50}  " if key == "assistant_nickname" else default,
    )
    assert wake_names.configured_name() == "安" * 40


def test_setting_name_updates_database_and_live_voice(monkeypatch):
    stored: dict[str, str] = {}
    configured: dict[str, str] = {}
    monkeypatch.setattr(
        settings.database,
        "set_setting",
        lambda key, value: stored.update({key: value}),
    )
    monkeypatch.setattr(
        "app.voice.runtime.configure",
        lambda **kwargs: configured.update(kwargs),
    )

    result = settings.set_name(settings.NameRequest(name="  小安  "))

    assert result == {"ok": True, "assistant_nickname": "小安"}
    assert stored == {"assistant_nickname": "小安"}
    assert configured == {"wakeword": "小安"}


def test_custom_pronunciation_alias_is_scoped_to_current_name(monkeypatch):
    stored: dict[str, object] = {}

    def fake_get(key, default=None):
        if key == "assistant_nickname":
            return "安琪"
        return stored.get(key, default)

    monkeypatch.setattr("app.db.database.get_setting", fake_get)
    monkeypatch.setattr(
        "app.db.database.set_setting",
        lambda key, value: stored.update({key: value}),
    )

    assert wake_names.add_pronunciation("Angel") == ["Angel"]
    assert "Angel" in wake_names.variants(["安琪"])
    assert "Angel" not in wake_names.variants(["小安"])
