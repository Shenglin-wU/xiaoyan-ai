"""Owner, 2026-11-15 (installed 0.1.97): 「我每次第一句話都有叫他名字+指令，但是他還是會說『我在，
請連同名字說指令』…如果我只叫名字才要提醒，如果我名字加指令就不用再提醒」.

Two things were behind it:

* a breath after the name closed a piece that held the name alone, and 「我在，請…」 was
  spoken at once - over the command, which was then lost;
* resting, only the recogniser on this computer listens, and said quickly at the start of
  a sentence the name comes back from it as other words (measured: 「Friday 幫我播放音樂」
  -> 「大家幫我播放音樂」), so a name + command was a command nobody had been called for.
"""
from __future__ import annotations

import json
import queue
import time

import pytest

from app.orb import voice_native as V


@pytest.fixture
def voice(tmp_path, monkeypatch):
    nv = V.NativeVoice(str(tmp_path / "models"), "", lambda *a: None, lambda: "FRIDAY", lambda s: None)
    nv.logged = []
    nv._log = nv.logged.append
    nv._log_path = str(tmp_path / "orb_voice.log")
    nv._stt_q = queue.Queue()
    said = []
    monkeypatch.setattr(V, "_speak_status_with_latency", lambda line, **k: said.append(line) or True)
    monkeypatch.setattr(V, "NAME_THEN_COMMAND_S", 0.25)
    monkeypatch.setattr(V, "NAME_THEN_COMMAND_MAX_S", 2.0)
    nv.said = said
    return nv


def _wait(seconds):
    time.sleep(seconds)


# ── the name alone is answered only when nothing follows ───────────────────────

def test_the_name_alone_is_answered_after_a_moment_of_quiet(voice):
    voice._answer_the_name_unless_a_command_follows("我在，請說。")
    assert voice.said == []                      # not at once
    _wait(0.6)
    assert voice.said == ["我在，請說。"]


def test_nothing_is_said_over_a_command_that_follows_the_name(voice):
    voice._answer_the_name_unless_a_command_follows("我在，請連同名字說指令。")
    voice._speech_active = True                  # the owner goes straight on
    _wait(0.5)
    assert voice.said == []
    voice._speech_active = False
    voice._handling = True                       # ... the piece is being recognised
    _wait(0.4)
    assert voice.said == []
    voice._commands_heard = 1                    # ... and was taken as a command
    voice._handling = False
    _wait(0.6)
    assert voice.said == []


def test_noise_after_the_name_still_gets_the_answer(voice):
    voice._answer_the_name_unless_a_command_follows("我在，請說。")
    voice._speech_active = True
    _wait(0.4)
    voice._speech_active = False                 # it was nothing: no command came of it
    _wait(0.6)
    assert voice.said == ["我在，請說。"]


def test_resting_again_cancels_the_answer(voice):
    voice._answer_the_name_unless_a_command_follows("我在，請說。")
    voice._standby = True
    _wait(0.6)
    assert voice.said == []


def test_what_follows_the_bare_name_is_that_calls_command(voice):
    assert not voice._follows_the_bare_name()
    voice._bare_name_at = time.time() - 1.0
    assert voice._follows_the_bare_name()
    voice._bare_name_at = time.time() - 30.0
    assert not voice._follows_the_bare_name()


# ── the name, as this computer's recogniser writes it ──────────────────────────

@pytest.mark.parametrize("heard,maybe", [
    ("大家幫我播放音樂", True), ("不來在現在幾點", True), ("，大家明天天氣如何", True),
    ("大家", False), ("大家好", False),                    # nothing after it that could be a command
    ("幫我播放音樂", False), ("我跟大家說一下", False)])
def test_a_form_measured_for_this_name_gets_a_second_hearing(voice, heard, maybe):
    assert voice._may_be_the_name_misheard(heard) is maybe


def test_a_form_is_learnt_from_sentences_both_recognisers_heard(voice):
    both = [{"ok": True, "source": "local", "text": "福來得幫我打開記事本"},
            {"ok": True, "source": "dedicated:gemini_cloud_stt", "text": "FRIDAY，幫我打開記事本"}]
    assert not voice._may_be_the_name_misheard("福來得幫我查天氣")
    voice._learn_how_the_name_is_heard_here(both)
    assert not voice._may_be_the_name_misheard("福來得幫我查天氣")      # once is not a habit
    voice._learn_how_the_name_is_heard_here(both)
    assert voice._may_be_the_name_misheard("福來得幫我查天氣")
    kept = json.loads(open(voice._heard_as_path(), encoding="utf-8").read())
    assert kept == {"friday": {"福來得": 2}}
    assert not any("福來得" in line for line in voice.logged)          # never the words


@pytest.mark.parametrize("local,cloud", [
    ("FRI DAY 幫我打開記事本", "FRIDAY，幫我打開記事本"),      # the name was heard here: nothing to learn
    ("幫我打開記事本", "幫我打開記事本"),                      # nobody was called
    ("今天天氣不錯喔", "FRIDAY，幫我打開記事本"),              # not the same sentence
    ("幫我打開記事本", "FRIDAY，幫我打開記事本"),              # the name was simply dropped: no form
])
def test_what_teaches_nothing(voice, local, cloud):
    voice._learn_how_the_name_is_heard_here([{"ok": True, "source": "local", "text": local},
                                             {"ok": True, "source": "dedicated:gemini_cloud_stt", "text": cloud}])
    assert not __import__("os").path.exists(voice._heard_as_path())


def test_resting_a_measured_form_is_confirmed_by_the_cloud_before_anything_happens(voice, monkeypatch):
    asked = []

    def cloud(audio, **k):
        asked.append(1)
        return {"ok": True, "text": "FRIDAY，幫我播放音樂", "source": "dedicated:gemini_cloud_stt"}

    monkeypatch.setattr(voice, "_dedicated_transcribe_result", cloud)
    local = {"ok": True, "text": "大家幫我播放音樂", "source": "local"}
    out = voice._name_confirmed_while_resting(object(), local)
    assert asked == [1] and out["text"] == "FRIDAY，幫我播放音樂"      # woken with the whole sentence

    monkeypatch.setattr(voice, "_dedicated_transcribe_result",
                        lambda audio, **k: {"ok": True, "text": "大家幫我搬一下桌子", "source": "dedicated:x"})
    out = voice._name_confirmed_while_resting(object(), local)
    assert out is local                          # said to the room: resting drops it, as before
    plain = {"ok": True, "text": "幫我搬一下桌子", "source": "local"}
    asked.clear()
    assert voice._name_confirmed_while_resting(object(), plain) is plain and asked == []   # nothing uploaded
