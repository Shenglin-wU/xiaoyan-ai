"""Installed log, 2026-11-15 11:08-11:14 (0.1.96), the owner showing 小言 to a visitor:
「我說好幾次指令 他才動作 還有他辨識錯誤指令」, 「我剛剛要他關閉youtube 跟fb 但是他不太會動作」.

* 11:09:03, awake: the command said after 「我在，請說」 came back from the recogniser on
  this computer as the name alone, before the cloud had heard it - answered 「我在，請說」
  again and the command was gone.
* 「幫我播放影片」 (heard for 「播放音樂」) played a stranger's video found under the word 影片.
* 「幫我播放音樂好了，這個」 searched YouTube for 「好了，這個」.
* Three plays in a row left three tabs.
* 「幫我關閉YouTube跟FB」 pressed the pause key and asked whether to close the tab.
"""
from __future__ import annotations

import time
from concurrent import futures

import numpy as np
import pytest

from app.agent import media_control, progress
from app.agent.skills import youtube_play
from app.orb import voice_native as V
from app.voice.stt import registry as stt_registry


# ── the name alone, from the local recogniser, is not the last word ─────────────

def _result(text, source, latency=0.3):
    return {"ok": True, "text": text, "source": source, "avg_lp": -0.1, "no_sp": 0.0, "latency_s": latency}


@pytest.fixture
def voice(tmp_path, monkeypatch):
    class Cloud:
        name = "gemini_cloud_stt"

        @staticmethod
        def available():
            return True

    monkeypatch.setattr(stt_registry, "dedicated_provider", lambda: Cloud())
    nv = V.NativeVoice(str(tmp_path), "", lambda t: None, lambda: "FRIDAY", lambda s: None)
    nv._model = object()
    nv.logged = []
    nv._log = nv.logged.append
    pool = futures.ThreadPoolExecutor(max_workers=2)
    nv.answers = {}

    def submit(kind, fn, audio):
        text, after = nv.answers[kind]

        def work():
            time.sleep(after)
            if text is None:
                return {"ok": False, "text": "", "source": "dedicated:gemini_cloud_stt",
                        "reason": "timeout", "avg_lp": -9.0, "no_sp": 1.0, "latency_s": after}
            return _result(text, "local" if kind == "local" else "dedicated:gemini_cloud_stt", after)

        return pool.submit(work)

    monkeypatch.setattr(nv, "_submit_stt", submit)
    monkeypatch.setattr(nv, "_stt_future_result", lambda future, kind: future.result())
    monkeypatch.setattr(nv, "_stt_candidate_ready", lambda result, peak: bool(result.get("ok")))
    yield nv
    pool.shutdown(wait=False)


def test_a_command_the_local_recogniser_wrote_as_the_name_is_not_lost(voice):
    voice.answers = {"local": ("FRI DAY FRIDAY", 0.05), "dedicated": ("幫我播放音樂", 0.9)}
    out = voice._run_stt_race(np.zeros(16000, dtype=np.float32), 0.05)
    assert out["text"] == "幫我播放音樂" and out["source"].startswith("dedicated")
    assert any("the sentence is taken" in line for line in voice.logged)
    assert not any("播放" in line for line in voice.logged)        # never the words


def test_the_name_called_alone_still_wakes(voice):
    voice.answers = {"local": ("FRIDAY", 0.05), "dedicated": ("FRIDAY", 0.4)}
    out = voice._run_stt_race(np.zeros(16000, dtype=np.float32), 0.05)
    assert voice._nothing_but_the_name(out)


def test_with_nobody_to_ask_the_name_heard_here_stands(voice, monkeypatch):
    monkeypatch.setattr(V, "NAME_ONLY_CLOUD_WAIT_S", 0.3)
    voice.answers = {"local": ("FRIDAY", 0.05), "dedicated": (None, 0.1)}
    out = voice._run_stt_race(np.zeros(16000, dtype=np.float32), 0.05)
    assert out["ok"] and out["source"] == "local"


def test_a_sentence_the_local_recogniser_heard_is_not_kept_waiting(voice, monkeypatch):
    monkeypatch.setattr(V, "STT_CLOUD_PREFERENCE_WAIT_S", 0.1)
    voice.answers = {"local": ("幫我查明天的天氣", 0.05), "dedicated": ("幫我查明天的天氣", 2.0)}
    began = time.monotonic()
    voice._run_stt_race(np.zeros(16000, dtype=np.float32), 0.05)
    assert time.monotonic() - began < 1.0


@pytest.mark.parametrize("text,alone", [
    ("FRIDAY", True), ("FRI DAY FRIDAY", True), ("Friday, Friday.", True),
    ("FRIDAY 幫我播放音樂", False), ("幫我播放音樂", False), ("", False)])
def test_what_counts_as_the_name_alone(voice, text, alone):
    assert voice._nothing_but_the_name({"text": text}) is alone


# ── the play route ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("said,query", [
    ("幫我播放音樂好了，這個", "音樂"),
    ("幫我播放周杰倫的歌好了，這個", "周杰倫的歌"),
    ("播放五月天，那個", "五月天"),
    ("播放周杰倫 我很忙", "周杰倫 我很忙"),            # an artist and a title: untouched
])
def test_a_sentence_that_trails_off_names_what_came_before(said, query):
    assert youtube_play.build_target(said)["query"] == query


def test_a_video_with_no_subject_is_asked_about_not_guessed(monkeypatch):
    opened = []
    monkeypatch.setattr(youtube_play, "_navigate_and_reply", lambda *a, **k: opened.append(a) or {})
    env = youtube_play.run("幫我播放影片", "c1")
    assert opened == [] and env["status"] == progress.NEEDS_USER_ATTENTION
    assert "哪一種影片" in env["friendly_message"] and "播放音樂" in env["friendly_message"]


def test_a_new_play_takes_the_place_of_the_last_one(monkeypatch):
    from app.browser import youtube_search

    cands = [{"video_id": "new1", "title": "晨光鋼琴 咖啡館 音樂"}, {"video_id": "new2", "title": "另一首 鋼琴"}]
    monkeypatch.setattr(youtube_search, "fetch_results", lambda *a, **k: list(cands))
    monkeypatch.setattr(youtube_search, "pick_best", lambda c, **k: "new1")
    monkeypatch.setattr(youtube_play, "_pick_one_of_the_good", lambda c, best, **k: best)
    youtube_play._LAST_PLAY["c2"] = {"query": "影片", "cands": [{"video_id": "old", "title": "岳父壽宴 被老婆 罰站"}],
                                     "played": ["old"], "music_intent": False, "at": time.time()}
    calls = []

    class Res:
        success, verified, error_type, summary = True, True, "", "ok"
        data = {"opened_in": "new_tab"}

    def run_tool(name, args, confirmed=False):
        calls.append((name, dict(args)))
        return Res()

    from app.agent import executor, usage_habits

    monkeypatch.setattr(executor, "run_tool", run_tool)
    monkeypatch.setattr(usage_habits, "usual_music", lambda: "")
    monkeypatch.setattr(usage_habits, "note_music", lambda q: None)
    env = youtube_play.run("幫我播放鋼琴音樂", "c2")
    assert calls[0][0] == "browser_navigate" and calls[0][1].get("reuse_if_title") == "YouTube"
    assert calls[1] == ("browser_close_tab", {"title": "岳父壽宴 被老婆 罰站"})
    assert "原本那首的分頁我關掉了" in env["friendly_message"]
    youtube_play._LAST_PLAY.pop("c2", None)


def test_a_first_play_closes_nothing(monkeypatch):
    youtube_play._LAST_PLAY.pop("c3", None)
    from app.browser import youtube_search

    monkeypatch.setattr(youtube_search, "fetch_results", lambda *a, **k: [{"video_id": "v", "title": "鋼琴 音樂 一小時"}])
    monkeypatch.setattr(youtube_search, "pick_best", lambda c, **k: "v")
    monkeypatch.setattr(youtube_play, "_pick_one_of_the_good", lambda c, best, **k: best)
    calls = []

    class Res:
        success, verified, error_type, summary = True, True, "", "ok"
        data = {"opened_in": "new_tab"}

    from app.agent import executor, usage_habits

    monkeypatch.setattr(executor, "run_tool", lambda name, args, confirmed=False: calls.append((name, dict(args))) or Res())
    monkeypatch.setattr(usage_habits, "usual_music", lambda: "")
    monkeypatch.setattr(usage_habits, "note_music", lambda q: None)
    youtube_play.run("幫我播放鋼琴音樂", "c3")
    assert [c[0] for c in calls] == ["browser_navigate"] and "reuse_if_title" not in calls[0][1]
    youtube_play._LAST_PLAY.pop("c3", None)


# ── 「關閉 YouTube 跟 FB」 ──────────────────────────────────────────────────────

@pytest.mark.parametrize("said,sites", [
    ("幫我關閉YouTube跟FB", ["YouTube", "Facebook"]),
    ("把YouTube關掉", ["YouTube"]),
    ("關掉臉書和IG的分頁", ["Facebook", "Instagram"]),
    ("快點幫我關掉YouTube", ["YouTube"]),
    ("把脆跟 Gmail 都關起來", ["Threads", "Gmail"]),
])
def test_a_site_named_with_close_is_its_tab(said, sites):
    assert media_control.parse(said) == {"action": media_control.CLOSE_TABS, "sites": sites,
                                         "standby": False, "hint": ""}


@pytest.mark.parametrize("said", [
    "不要關閉YouTube", "YouTube關掉了嗎", "關閉YouTube然後幫我查天氣", "把YouTube視窗關掉",
    "關掉fb跟記事本", "關閉提醒", "幫我關閉", "把麥克風關掉"])
def test_what_is_not_a_request_to_close_those_tabs(said):
    assert media_control.close_sites(said) == []


@pytest.mark.parametrize("said", ["把音樂關掉", "暫停YouTube", "停止播放"])
def test_stopping_the_sound_is_still_the_pause_key(said):
    assert media_control.parse(said)["action"] == media_control.PAUSE


def test_a_question_about_it_presses_nothing():
    assert media_control.parse("YouTube關掉了嗎") is None
    assert media_control.parse("音樂關掉了沒") is None


def test_each_site_is_closed_and_what_was_not_open_is_said():
    class Res:
        def __init__(self, ok, error=""):
            self.success, self.error_type = ok, error

    asked = []

    def close(title):
        asked.append(title)
        return Res(True) if title == "Facebook" else Res(False, "tab_not_found")

    out = media_control.close_site_tabs(["YouTube", "Facebook"], close=close)
    assert asked == ["YouTube", "Facebook"] and out["ok"] and out["tool"] == "browser_close_tab"
    assert "Facebook 的分頁關掉了" in out["message"] and "YouTube 沒有開著的分頁" in out["message"]
    failed = media_control.close_site_tabs(["YouTube"], close=lambda t: Res(False, "close_not_verified"))
    assert not failed["ok"] and "沒關成" in failed["message"]
    none = media_control.close_site_tabs(["YouTube"], close=lambda t: Res(False, "tab_not_found"))
    assert none["ok"] and "不用關" in none["message"]


# ── 12:23, the same day ────────────────────────────────────────────────────────

@pytest.mark.parametrize("said", ["有重複的YouTube，關閉", "把多的 YouTube 關掉", "YouTube 只留一個其他關閉"])
def test_a_site_told_to_close_is_never_the_pause_key(said):
    """It paused the music; which tabs to close is for the model to work out."""
    assert media_control.parse(said) is None


@pytest.mark.parametrize("said,answer", [
    ("繼承一個技能", "yes"), ("記成一個技能", "yes"), ("記成技能", "yes"), ("好", "yes"),
    ("不用記成技能", "no"), ("不要", "no"),
    ("幫我把剛剛那個流程做成一個新的技能然後每天早上執行", ""), ("今天天氣如何", "")])
def test_saying_the_offers_own_word_back_answers_the_offer(said, answer):
    from app.agent import repetition

    assert repetition.answer_to_offer(said) == answer
