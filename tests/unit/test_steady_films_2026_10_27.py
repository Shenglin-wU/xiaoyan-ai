"""A film made from pictures never jumps (owner, 2026-10-27: 「畫面怎會亂跳？…畫面不要亂跳」).

Measured on the demo: the same picture reframed every 1.5-3 s, a punch-in under each
heading, beat pulses after them and a picture flung up at a cut - the jump cuts and
accents of a talking-head or party edit, on still pictures.
"""

from __future__ import annotations

from app.media import design
from app.media import video_editor as ve
from app.media import video_effects as fx


def test_jolting_transitions_become_crossfades():
    assert fx.calm_transition("whip_up") == "crossfade"
    assert fx.calm_transition("slide_up") == "crossfade"
    assert fx.calm_transition("none") == "none"
    assert fx.calm_transition("fade_black") == "fade_black"
    assert fx.calm_transition(["zoom", "crossfade", "none"]) == ["crossfade", "crossfade", "none"]


def test_jolting_moves_are_dropped():
    # A slow push-in grows and snaps back where it ends - dropped too (2026-11-02);
    # a screen recording's follow-zoom eases both ways and stays.
    kept = fx.steady_effects([fx.Effect("zoom_punch", 1.0), fx.Effect("pulse", 2.0), fx.Effect("zoom_cut", 3.0),
                              fx.Effect("shake", 4.0), fx.Effect("zoom_slow", 5.0), fx.Effect("film_grain", 0.0),
                              fx.Effect("zoom_follow", 6.0)])
    assert [e.kind for e in kept] == ["film_grain", "zoom_follow"]


def test_only_the_owner_asking_brings_moves_back():
    assert design.owner_asked_for_motion("加一點轉場特效，節奏感強一點")
    assert design.owner_asked_for_motion("每段開頭加震動")
    assert not design.owner_asked_for_motion("正片也重做 畫面不要亂跳")
    assert not design.owner_asked_for_motion("不要特效")
    assert not design.owner_asked_for_motion("幫我做一支買房的影片")


def test_a_plan_is_not_steady_unless_set():
    assert ve.Plan(clips=[]).steady is False


def test_every_film_is_steady_unless_the_owner_asks(monkeypatch, tmp_path):
    # First films made from pictures (10-27), then ordinary footage too (2026-11-02:
    # 「不管是轉場還是正常畫面，她會一直畫面放大放小」).
    from app.tools import video

    monkeypatch.setattr(design, "owner_asked_for_motion", lambda text="": False)
    assert video._steady_film([ve.Clip(tmp_path / "a.jpg")])
    assert video._steady_film([ve.Clip(tmp_path / "phone.mp4")])
    assert not video._steady_film([])
    monkeypatch.setattr(design, "owner_asked_for_motion", lambda text="": True)
    assert not video._steady_film([ve.Clip(tmp_path / "phone.mp4")])


def test_a_film_made_from_pictures_is_not_a_screen_recording(monkeypatch, tmp_path):
    from app.media import footage_read
    from app.media import video_transcript as vt
    from app.tools import video

    monkeypatch.setattr(footage_read, "is_screen_recording", lambda p: True)    # clean, still pictures
    monkeypatch.setattr(vt, "cached", lambda p: {"engine": "narration"})
    assert not video._is_screen_recording([ve.Clip(tmp_path / "made.mp4")])
    monkeypatch.setattr(vt, "cached", lambda p: None)
    assert video._is_screen_recording([ve.Clip(tmp_path / "screen.mp4")])
