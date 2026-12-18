"""「剛安裝小言 系統默認名稱是小言 等使用者改名就用改過名子的叫他 他才有回應
以及 不要把我設定的名字加到默認範圍內」

Every install starts as 小言 and answers to that. After a rename only the new name
wakes it, and one owner's chosen name is never a name the product answers to.
"""
from __future__ import annotations

import pytest

from app.db import database
from app.voice import wake_names


@pytest.fixture(autouse=True)
def fresh_install():
    database.set_setting("assistant_nickname", None)
    database.set_setting("assistant_name_pronunciations", {})
    yield
    database.set_setting("assistant_nickname", None)
    database.set_setting("assistant_name_pronunciations", {})


def test_a_fresh_install_is_called_小言():
    assert wake_names.configured_name() == "小言"
    names = [n.casefold() for n in wake_names.variants()]
    assert "小言" in names and "小燕" in names          # its own mis-hearings
    assert "friday" not in names


def test_after_a_rename_only_the_new_name_wakes_it():
    database.set_setting("assistant_nickname", "Nova")
    names = [n.casefold() for n in wake_names.variants()]
    assert "nova" in names
    assert "小言" not in names and "小燕" not in names


def test_no_other_owners_name_is_built_in():
    for name in ("friday", "FRIDAY", "Friday"):
        assert name not in wake_names._KNOWN_ALIASES
    assert set(wake_names._KNOWN_ALIASES) == {wake_names.DEFAULT_NAME}


def test_spelling_variants_come_from_the_name_itself():
    database.set_setting("assistant_nickname", "Jarvis")
    names = [n.casefold() for n in wake_names.variants()]
    assert "jarvis" in names and "jar vis" in names     # how a recogniser spaces it
    assert "小言" not in names


def test_the_owner_can_add_how_their_name_sounds():
    database.set_setting("assistant_nickname", "Nova")
    wake_names.add_pronunciation("No Va")
    names = [n.casefold() for n in wake_names.variants()]
    assert "no va" in names, "an owner's own pronunciation, kept on their machine"


def test_the_old_default_stops_being_a_name_after_a_rename():
    """A command addressed to the new name loses it; the same sentence addressed to
    the name this install no longer uses is left exactly as it arrived."""
    from app.agent import router

    database.set_setting("assistant_nickname", "Nova")
    assert router._strip_leading_wake_name("Nova，幫我查天氣") == "幫我查天氣"
    assert router._strip_leading_wake_name("小言，幫我查天氣") == "小言，幫我查天氣"
