"""Browser action verifier (開發指令 §三/§四.10/§九).

After a visible (UIA/Vision/coordinate) action, decide from observed signals
whether it actually worked — entered the expected page, the player is really
playing, or the result was a DEAD video that must be rejected and replaced. Pure +
offline-testable; the signals are gathered by the observer (vision/title/audio).
"""

from __future__ import annotations

from typing import Any

# Phrases that mean the chosen video is unplayable -> reject + pick next (§四.9).
_DEAD_VIDEO_MARKERS = ("無法播放這部直播影片的錄影存檔", "無法使用這部影片", "影片無法使用",
                       "video unavailable", "this live stream recording is not available",
                       "playback on other websites has been disabled", "已遭刪除", "私人影片")


def is_dead_video(signals: dict[str, Any]) -> bool:
    text = (signals.get("page_text") or signals.get("error_text") or "").lower()
    if signals.get("unplayable") is True:
        return True
    return any(m.lower() in text for m in _DEAD_VIDEO_MARKERS)


def verify_navigation(before: dict[str, Any], after: dict[str, Any], *,
                      expect_page_type: str = "") -> dict[str, Any]:
    """Did a click actually move us to the expected page?"""
    changed = (before.get("title") != after.get("title")) or \
              (before.get("url") != after.get("url")) or \
              (before.get("page_type") != after.get("page_type"))
    ok = changed
    if expect_page_type:
        ok = ok and (after.get("page_type") == expect_page_type)
    return {"verified": bool(ok), "changed": bool(changed),
            "page_type": after.get("page_type", "")}


def verify_media_playing(signals: dict[str, Any]) -> dict[str, Any]:
    """Real evidence the media is playing (§四.10): play->pause toggled, the
    current time advanced, the frame is changing, or an audio session is active."""
    evidence = []
    if signals.get("play_button_is_pause") or signals.get("controls_state") == "pause":
        evidence.append("play_button_became_pause")
    t0, t1 = signals.get("time_before"), signals.get("time_after")
    if isinstance(t0, (int, float)) and isinstance(t1, (int, float)) and t1 > t0:
        evidence.append("current_time_advanced")
    if signals.get("frame_changed"):
        evidence.append("frame_changed")
    if signals.get("audio_session_active"):
        evidence.append("audio_session_active")
    if signals.get("player_state") == "playing":
        evidence.append("player_state_playing")
    if signals.get("player_visible"):
        evidence.append("player_visible")
    if signals.get("sustained_frame_motion"):
        evidence.append("sustained_frame_motion")
    if signals.get("tab_says_playing"):
        evidence.append("tab_says_playing")
    # Decide from independent, credible signals (§二): a single STRONG signal
    # (time advanced / pause-toggle / vision says playing / sustained frame motion)
    # is enough; otherwise we need TWO independent weak signals (e.g. audio active +
    # frame moving) so a lone flaky signal never declares success. Sustained frame
    # motion is STRONG because a static page does not keep changing every interval
    # (§十二.3) — this is the CPU-only signal that works without Vision/audio.
    # The browser's own 「playing audio」 mark on the tab in front is STRONG too: it is
    # about that very tab, which the level meter (any tab, any browser) is not.
    strong = {"play_button_became_pause", "current_time_advanced", "player_state_playing",
              "sustained_frame_motion", "tab_says_playing"}
    # A visible player is context, not evidence: a paused player beside the owner's
    # music playing in another tab made two 「weak signals」 and a false 「playing」.
    weak = [e for e in evidence if e not in strong and e != "player_visible"]
    playing = any(e in strong for e in evidence) or len(weak) >= 2
    return {"playing": bool(playing), "evidence": evidence}


def classify_click_result(before: dict[str, Any], after: dict[str, Any], *,
                          goal: str = "play_media") -> dict[str, Any]:
    """One verdict the orchestrator acts on: ok | dead_video | no_effect."""
    if is_dead_video(after):
        return {"result": "dead_video", "action": "reject_and_pick_next"}
    if goal == "play_media":
        m = verify_media_playing(after)
        if m["playing"]:
            return {"result": "ok", "evidence": m["evidence"]}
        nav = verify_navigation(before, after, expect_page_type="video_watch")
        if nav["verified"]:
            return {"result": "opened_not_yet_playing", "action": "press_play_or_verify"}
        return {"result": "no_effect", "action": "reobserve_or_pick_next"}
    nav = verify_navigation(before, after)
    return ({"result": "ok"} if nav["verified"]
            else {"result": "no_effect", "action": "reobserve_or_pick_next"})
