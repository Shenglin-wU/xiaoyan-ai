"""Owner, 2026-11-27: 「為甚麼在待命狀態下 我沒叫他 他會收音?」 - read from the installed log.

- After ten quiet minutes a name only this computer's recogniser heard (it is told to expect
  the name) confirmed itself and talk not meant for 小言 was answered (09:15).
- Resting, the ball moved with the room's sound and four paths wrote 「聆聽中」 over
  「休息中」 (332 times in one evening).
- 「大家…」 opened a second, cloud hearing of every such sentence while resting.
- The owner's own 「待機」 was refused while music played (scores 0.57-0.61).
- The server, the orb and the supervisor shared one rotating app.log; on Windows the rollover
  failed and every record was lost from 11-23 on."""

from __future__ import annotations

import sys

from app import logging_setup
from app.orb import voice_native as V


def _voice(tmp_path):
    return V.NativeVoice(str(tmp_path), "", lambda t, uid="": None, lambda: "小言", lambda s: None,
                         require_wake=lambda: True)


def test_the_name_counts_only_where_a_recogniser_not_expecting_it_heard_it(tmp_path):
    nv = _voice(tmp_path)
    mixed = {"ok": True, "text": "我等一下過去", "source": "dedicated:gemini",
             "all_candidates": [{"text": "小言我等一下過去", "source": "local"},
                                {"text": "我等一下過去", "source": "dedicated:gemini"}]}
    assert not nv._name_in(mixed)
    called = {**mixed, "text": "小言我等一下過去",
              "all_candidates": [{"text": "小言我等一下過去", "source": "dedicated:gemini"}]}
    assert nv._name_in(called)
    only_here = {"ok": True, "text": "小言幫我播音樂", "source": "local",
                 "all_candidates": [{"text": "小言幫我播音樂", "source": "local"}]}
    assert nv._name_in(only_here), "with no other recogniser, this one's word is the only word"


def test_resting_keeps_saying_it_is_resting(tmp_path):
    nv = _voice(tmp_path)
    nv._standby = True
    assert nv._idle_status() == nv._standby_status()
    nv._standby = False
    assert nv._idle_status() == "聆聽中"


def test_a_form_of_the_name_needs_words_said_to_xiaoyan_after_it(tmp_path):
    nv = _voice(tmp_path)
    nv._name_heard_as = lambda: ("大家",)
    assert nv._may_be_the_name_misheard("大家幫我播放音樂")
    assert nv._may_be_the_name_misheard("大家，待機休息")
    assert not nv._may_be_the_name_misheard("大家好久不見")
    assert not nv._may_be_the_name_misheard("大家都在等你喔")


def test_the_owners_sure_voice_may_rest_xiaoyan_over_music(tmp_path):
    nv = _voice(tmp_path)
    nv.media_playing = lambda: True
    assert nv._may_rest_by_voice(False, {"owner": True, "score": 0.58})
    assert not nv._may_rest_by_voice(False, {"owner": True, "score": 0.47})
    assert not nv._may_rest_by_voice(False, {"owner": None, "score": 0.9})
    nv.media_playing = lambda: False
    assert nv._may_rest_by_voice(False, {"owner": True, "score": 0.47})


def test_talk_with_someone_else_is_heard_here_first(tmp_path):
    import time

    nv = _voice(tmp_path)
    nv._model = object()
    nv._talked_to_at = time.time()             # just spoken to: the name is not needed again
    assert not nv._hears_locally_first({"owner": True, "score": 0.6})
    nv._aside_until = time.time() + 30
    assert nv._hears_locally_first({"owner": True, "score": 0.6})


def test_each_process_writes_its_own_log(monkeypatch):
    class Spec:
        def __init__(self, name):
            self.name = name

    main = sys.modules["__main__"]
    for module, want in (("app.orb", "orb.log"), ("app.orb.__main__", "orb.log"),
                         ("app.runtime.supervisor", "supervisor.log"), ("uvicorn", "app.log")):
        monkeypatch.setattr(main, "__spec__", Spec(module), raising=False)
        monkeypatch.setattr(sys, "argv", ["x"])
        assert logging_setup.log_file_name() == want
