"""2026-10-23, installed log: 「幫我打開YouTube播放今天的新聞」 opened the video in 3 s and
the reply came at 25 s - the full playback check (page reading, the player, frames) ran
before answering. Chrome already marks the tab that makes sound; the video just opened
is looked for there first."""

from __future__ import annotations

from app.agent import media_control, router

_TITLE = "【LIVE】10/23 午間新聞｜台灣大小事一次看"


def _clock():
    now = [0.0]

    def tick(s):
        now[0] += s
    return (lambda: now[0]), tick


def test_the_tab_of_the_video_just_opened_says_it_plays():
    clock, sleep = _clock()
    tabs = lambda: [{"title": "Gmail"},  # noqa: E731
                    {"title": "【LIVE】10/23 午間新聞｜台灣大小事一次看 - YouTube - 音訊播放中"}]
    assert media_control.tab_playing_titled(_TITLE, tabs=tabs, sleep=sleep, clock=clock)


def test_another_tab_playing_music_is_not_this_video():
    clock, sleep = _clock()
    tabs = lambda: [{"title": "Lofi 讀書音樂 - YouTube - 音訊播放中"},  # noqa: E731
                    {"title": "【LIVE】10/23 午間新聞｜台灣大小事一次看 - YouTube"}]
    assert not media_control.tab_playing_titled(_TITLE, tabs=tabs, sleep=sleep, clock=clock)


def test_it_waits_a_moment_for_the_player_then_gives_up():
    clock, sleep = _clock()
    reads = []

    def tabs():
        reads.append(clock())
        playing = clock() >= 2.0
        return [{"title": _TITLE + " - YouTube" + (" - 音訊播放中" if playing else "")}]
    assert media_control.tab_playing_titled(_TITLE, tabs=tabs, sleep=sleep, clock=clock)
    clock2, sleep2 = _clock()
    assert not media_control.tab_playing_titled(
        _TITLE, tabs=lambda: [{"title": _TITLE}], sleep=sleep2, clock=clock2, wait_s=3)
    assert clock2() <= 3.7


def test_the_router_skips_the_slow_check_when_the_tab_says_so(monkeypatch):
    calls = []
    monkeypatch.setattr(media_control, "tab_playing_titled", lambda title, **k: True)
    monkeypatch.setattr("app.agent.executor.run_tool",
                        lambda name, args, confirmed=False: calls.append(name)
                        or type("R", (), {"verified": False})())
    env = {"meta": {"reason": "youtube_play", "playing_title": _TITLE}}
    assert router._playing_now(env) is True and calls == []


def test_without_the_tab_mark_the_full_check_still_decides(monkeypatch):
    calls = []
    monkeypatch.setattr(media_control, "tab_playing_titled", lambda title, **k: False)
    monkeypatch.setattr("app.agent.executor.run_tool",
                        lambda name, args, confirmed=False: calls.append(name)
                        or type("R", (), {"verified": False})())
    env = {"meta": {"reason": "youtube_play", "playing_title": _TITLE}}
    assert router._playing_now(env) is False and calls == ["browser_verify_media"]


def test_the_play_reply_carries_the_video_title(monkeypatch):
    from app.agent.skills import youtube_play
    from app.browser import youtube_search

    monkeypatch.setattr(youtube_search, "fetch_results",
                        lambda q, **k: [{"video_id": "abc", "title": _TITLE}])
    monkeypatch.setattr(youtube_search, "pick_best", lambda cands, **k: "abc")
    monkeypatch.setattr("app.agent.executor.run_tool",
                        lambda name, args, confirmed=False: type(
                            "R", (), {"success": True, "verified": True, "summary": "",
                                      "error_type": "", "data": {}})())
    env = youtube_play.run("幫我打開YouTube播放今天的新聞", "c-play-title")
    assert env["meta"]["playing_title"] == _TITLE


def test_the_second_look_asks_no_model_and_presses_no_key(monkeypatch):
    """2026-11-02, a free key: a live stream opened and the reply never came - the second
    look asked the vision model and pressed K (which pauses a muted autoplay)."""
    seen = []
    monkeypatch.setattr(media_control, "tab_playing_titled", lambda title, **k: False)
    monkeypatch.setattr("app.agent.executor.run_tool",
                        lambda name, args, confirmed=False: seen.append(dict(args))
                        or type("R", (), {"verified": True})())
    env = {"meta": {"reason": "youtube_play", "playing_title": _TITLE}}
    assert router._playing_now(env) is True
    assert seen == [{"want_vision": False, "allow_key_toggle": False}]


def test_a_second_look_that_hangs_never_holds_the_reply(monkeypatch):
    import threading
    import time

    gate = threading.Event()
    monkeypatch.setattr(media_control, "tab_playing_titled", lambda title, **k: False)
    monkeypatch.setattr(router, "PLAY_SECOND_LOOK_S", 0.3)
    monkeypatch.setattr("app.agent.executor.run_tool",
                        lambda name, args, confirmed=False: gate.wait(5)
                        or type("R", (), {"verified": False})())
    opened = {"meta": {"reason": "youtube_play", "playing_title": _TITLE},
              "steps": [{"tool": "browser_navigate", "success": True}]}
    started = time.monotonic()
    assert router._playing_now(opened) is True                  # the video page did open
    assert time.monotonic() - started < 2
    assert router._playing_now({"meta": {}, "steps": [{"tool": "browser_verify_media"}]}) is False
    gate.set()
