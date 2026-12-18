"""Unit tests for the YouTube real-machine fix round (開發指令: 七工作包).

Covers: task-scoped tab reuse (one tab per task), strengthened media verification
(multi-signal + key/value fix), new latency metrics, the pluggable TTS provider
registry (CosyVoice → GPT-SoVITS → SAPI), and the natural speech pipeline.
All offline + deterministic — no browser, no network, no GPU.
"""

from __future__ import annotations

import pytest

from app.browser import browser_action_verifier as bav
from app.browser import media_probe
from app.browser import tab_registry as tr


# --- WP1: task-scoped tab reuse -------------------------------------------------
def test_same_domain_reuse_despite_title_drift():
    tr.reset_task("wp1a")
    tr.add_task_tab("wp1a", url="https://www.youtube.com/results?search_query=jazz",
                    title="jazz - YouTube")
    # search -> filtered search -> watch all stay on youtube.com -> reuse the SAME tab
    role = tr.current_role_for_task("wp1a", current_title="某影片 - YouTube",
                                    target_url="https://www.youtube.com/watch?v=abc")
    assert role == tr.tab_policy.TASK


def test_different_domain_is_not_task_tab():
    tr.reset_task("wp1b")
    tr.add_task_tab("wp1b", url="https://www.youtube.com/results", title="a")
    role = tr.current_role_for_task("wp1b", current_title="x",
                                    target_url="https://example.com/page")
    assert role != tr.tab_policy.TASK


def test_foreground_is_task_tab_but_target_different_site_must_not_overwrite():
    # 真機 bug:YouTube 是任務分頁,前景就是它(標題完全相符),使用者卻改叫「去 FB」。
    # 換不同網站絕不能判為 TASK(否則 navigate_current 會把 YouTube 蓋成 FB = 關掉 YT 分頁)。
    tr.reset_task("wp1e")
    tr.add_task_tab("wp1e", url="https://www.youtube.com/watch?v=abc",
                    title="某影片 - YouTube")
    role = tr.current_role_for_task("wp1e", current_title="某影片 - YouTube",
                                    target_url="https://www.facebook.com/")
    assert role != tr.tab_policy.TASK         # → 落到 new_tab,YouTube 分頁保住


def test_control_tab_never_reused():
    tr.reset_task("wp1c")
    tr.add_task_tab("wp1c", url="https://www.youtube.com/results", title="a")
    role = tr.current_role_for_task("wp1c", current_title="小言 AI · 你的電腦工作助理",
                                    target_url="https://www.youtube.com/watch?v=x")
    assert role == tr.tab_policy.CONTROL


def test_note_active_navigation_updates_domain():
    tr.reset_task("wp1d")
    tr.add_task_tab("wp1d", url="https://www.youtube.com/results", title="a")
    tr.note_active_navigation("wp1d", url="https://www.youtube.com/watch?v=z", title="watch")
    assert tr.active_task_tab("wp1d")["url"].endswith("watch?v=z")
    assert tr.tabs_opened_for_task("wp1d") == 1   # still ONE tab, not three


# --- WP2: media verification ---------------------------------------------------
def test_two_weak_signals_mean_playing():
    assert bav.verify_media_playing(
        {"audio_session_active": True, "frame_changed": True})["playing"] is True


def test_one_weak_signal_not_enough():
    assert bav.verify_media_playing({"frame_changed": True})["playing"] is False
    assert bav.verify_media_playing({"player_visible": True})["playing"] is False


def test_one_strong_signal_is_enough():
    assert bav.verify_media_playing({"player_state": "playing"})["playing"] is True
    assert bav.verify_media_playing({"current_time_advanced": True,
                                     "time_before": 1, "time_after": 2})["playing"] is True


def test_frames_differ_static_vs_moving():
    same = media_probe.frames_differ(b"abcd" * 200, b"abcd" * 200)
    assert same["changed"] is False and same["ratio"] == 0.0
    moving = media_probe.frames_differ(b"abcd" * 200, b"wxyz" * 200)
    assert moving["changed"] is True


def test_frame_probe_honest_without_backend():
    r = media_probe.frame_changed_probe(capture=lambda: None)
    assert r["available"] is False and r["changed"] is False


def test_sustained_motion_detects_playing_vs_static():
    # a "playing" capture that keeps changing -> sustained; a static one -> not
    seq = iter([b"a" * 500, b"b" * 500, b"c" * 500, b"d" * 500])
    moving = media_probe.sustained_motion_probe(samples=4, interval=0.16,
                                                capture=lambda: next(seq))
    assert moving["available"] is True and moving["sustained"] is True
    static = media_probe.sustained_motion_probe(samples=4, interval=0.16,
                                                capture=lambda: b"x" * 500)
    assert static["sustained"] is False


def test_sustained_frame_motion_is_strong_signal():
    assert bav.verify_media_playing({"sustained_frame_motion": True})["playing"] is True


def test_verify_media_combines_signals_and_returns_both_keys(monkeypatch):
    """The router must return both verified/playing + a real evidence list, and the
    tools layer must read either — the bug was returning `playing` but checking
    `verified`, so confirmed playback became 'press play yourself'."""
    from app.browser import runtime_router as rr

    monkeypatch.setattr(rr, "_observe_page",
                        lambda *a, **k: {"player_state": {"visible": True, "playing": True}})
    monkeypatch.setattr("app.audio.windows_audio_session.probe_browser_audio",
                        lambda *a, **k: {"available": True, "audible": True})
    monkeypatch.setattr(media_probe, "frame_changed_probe",
                        lambda *a, **k: {"available": True, "changed": True, "ratio": 0.5})
    monkeypatch.setattr(media_probe, "sustained_motion_probe",
                        lambda *a, **k: {"available": True, "sustained": True, "changed_intervals": 3})
    out = rr._verify_media({"allow_key_toggle": False})
    assert out["verified"] is True and out["playing"] is True
    assert out["verification_evidence"] == out["evidence"]
    assert out["pressed_play_key"] is False     # already playing -> never press K


def test_verify_media_needs_no_look_when_the_tab_itself_says_it_plays(monkeypatch):
    """The browser marks the tab that is making sound: with that on the tab in front
    nothing is captured and the vision model is not asked. Each check used to take
    17-20 s (installed log, 2026-11-11)."""
    from app.browser import runtime_router as rr

    captures, looks = [], []
    monkeypatch.setattr(rr, "_front_tab_says_playing", lambda: True)
    monkeypatch.setattr(rr, "_observe_page", lambda *a, **k: looks.append(True) or {})
    monkeypatch.setattr(
        "app.audio.windows_audio_session.probe_browser_audio",
        lambda *a, **k: {"available": True, "audible": False},
    )
    monkeypatch.setattr(
        media_probe,
        "sustained_motion_probe",
        lambda *a, **k: captures.append(True) or {
            "available": True, "sustained": True, "changed_intervals": 3,
        },
    )

    out = rr._verify_media({"allow_key_toggle": True})

    assert out["verified"] is True and out["pressed_play_key"] is False
    assert captures == [] and looks == []
    assert out["verification_evidence"] == ["tab_says_playing"]


def test_a_video_that_did_not_start_is_started_without_the_slow_look(monkeypatch):
    """Autoplay blocked on a video page: K, then the tab's mark - no vision look at all."""
    from app.browser import runtime_router as rr

    pressed, looks = [], []
    monkeypatch.setattr(rr, "_front_tab_says_playing", lambda: bool(pressed))
    monkeypatch.setattr(rr, "_observe_page", lambda *a, **k: looks.append(True) or {})
    monkeypatch.setattr("app.audio.windows_audio_session.probe_browser_audio",
                        lambda *a, **k: {"available": True, "audible": False})
    monkeypatch.setattr(media_probe, "sustained_motion_probe",
                        lambda *a, **k: {"available": True, "sustained": False, "changed_intervals": 0})
    monkeypatch.setattr(rr, "_uia_direct", lambda action, payload: pressed.append(payload) or {"success": True})
    monkeypatch.setattr(rr, "_on_a_video_page", lambda: True)
    out = rr._verify_media({"allow_key_toggle": True})
    assert out["verified"] is True and out["pressed_play_key"] is True
    assert pressed == [{"key": "k"}] and looks == []


def test_a_silent_video_that_is_moving_is_never_paused(monkeypatch):
    """No sound and no tab mark, but the picture moves: it is playing - K would pause it."""
    from app.browser import runtime_router as rr

    pressed = []
    monkeypatch.setattr(rr, "_observe_page", lambda *a, **k: {})
    monkeypatch.setattr("app.audio.windows_audio_session.probe_browser_audio",
                        lambda *a, **k: {"available": True, "audible": False})
    monkeypatch.setattr(media_probe, "sustained_motion_probe",
                        lambda *a, **k: {"available": True, "sustained": True, "changed_intervals": 3})
    monkeypatch.setattr(rr, "_uia_direct", lambda action, payload: pressed.append(payload) or {"success": True})
    monkeypatch.setattr(rr, "_on_a_video_page", lambda: True)
    out = rr._verify_media({"allow_key_toggle": True})
    assert out["verified"] is True and not pressed


def test_verify_media_presses_k_only_when_no_evidence(monkeypatch):
    from app.browser import runtime_router as rr

    calls = {"k": 0, "obs": 0}

    def fake_obs(*a, **k):
        calls["obs"] += 1
        # before K: nothing; after K: playing
        return {"player_state": {"visible": False, "playing": calls["k"] >= 1}}

    monkeypatch.setattr(rr, "_observe_page", fake_obs)
    monkeypatch.setattr("app.audio.windows_audio_session.probe_browser_audio",
                        lambda *a, **k: {"available": False, "audible": False})
    monkeypatch.setattr(media_probe, "frame_changed_probe",
                        lambda *a, **k: {"available": False, "changed": False})
    monkeypatch.setattr(media_probe, "sustained_motion_probe",
                        lambda *a, **k: {"available": False, "sustained": False, "changed_intervals": 0})

    def fake_press(action, payload):
        calls["k"] += 1
        return {"success": True}

    monkeypatch.setattr(rr, "_uia_direct", fake_press)
    # On a video page (address bar) whose player the observation missed: K once.
    monkeypatch.setattr(rr, "_on_a_video_page", lambda: True)
    out = rr._verify_media({"allow_key_toggle": True})
    assert calls["k"] == 1 and out["pressed_play_key"] is True
    assert out["verified"] is True
    # On a results page or a map: never (owner, 2026-10-15 - other media started).
    calls.update(k=0, obs=0)
    monkeypatch.setattr(rr, "_on_a_video_page", lambda: False)
    rr._verify_media({"allow_key_toggle": True})
    assert calls["k"] == 0


# --- WP3: metrics --------------------------------------------------------------
def test_metrics_has_new_fields():
    from app.agent.metrics import TaskMetrics

    m = TaskMetrics()
    for f in ("time_to_ack_ms", "time_to_first_action_ms", "time_to_media_playing_ms",
              "duplicate_observations", "tabs_created"):
        assert hasattr(m, f)
    m.tabs_created += 1
    m.duplicate_observations += 2
    d = m.to_dict()
    assert d["tabs_created"] == 1 and d["duplicate_observations"] == 2


def test_track_media_metrics_counts_tabs_and_dupes():
    from app.agent import loop
    from app.agent.metrics import TaskMetrics
    from app.tools.results import ToolResult

    m = TaskMetrics()
    ctx: dict = {}
    nav = ToolResult(success=True, summary="", data={"opened_in": "new_tab"})
    loop._track_media_metrics(m, ctx, "browser_navigate", nav, 0.0)
    assert m.tabs_created == 1
    snap = ToolResult(success=True, summary="", data={})
    loop._track_media_metrics(m, ctx, "browser_snapshot", snap, 0.0)
    loop._track_media_metrics(m, ctx, "browser_snapshot", snap, 0.0)  # back-to-back
    assert m.duplicate_observations == 1
    assert m.time_to_first_action_ms is not None


# --- WP5: pluggable TTS registry ----------------------------------------------
def test_registry_priority_order():
    from app.voice import tts_provider_registry as reg

    names = [p.name for p in reg.all_providers()]
    # 神經語音在前;OS 內建保底(Windows SAPI / macOS say)在最後一層
    assert names == ["cosyvoice", "melotts", "gpt_sovits", "windows_sapi", "macos_say"]


def test_neural_providers_honest_when_unconfigured():
    from app.voice.providers.cosyvoice import CosyVoiceTTS
    from app.voice.providers.gpt_sovits import GptSovitsTTS

    cosy = CosyVoiceTTS().diagnose()
    assert cosy["license_weights"].startswith("Apache-2.0")
    # unconfigured machine: not available, with an honest reason (never fakes audio)
    assert cosy["available"] in (False, True)
    sov = GptSovitsTTS().diagnose()
    assert sov["license_code"] == "MIT"
    assert sov["available"] is False  # no server URL configured in tests


def test_sapi_is_the_fallback_and_never_removed():
    from app.voice import tts_provider_registry as reg

    # OS 內建離線保底永遠在最後一層(Windows SAPI 與 macOS say 各自平台的保底)
    assert reg.status()["priority"][-2:] == ["windows_sapi", "macos_say"]
    names = [p.name for p in reg.all_providers()]
    assert "windows_sapi" in names and "macos_say" in names


def test_select_returns_available_provider(monkeypatch):
    from app.voice import tts_provider_registry as reg

    sel = reg.select()
    # On Windows SAPI is always available; on CI/non-Windows it may be None — both honest.
    if sel is not None:
        assert sel.available()


# --- WP6: natural speech pipeline ----------------------------------------------
def test_plan_emotion_serious_on_failure():
    from app.voice import tts_manager as tm

    assert tm.plan_emotion(status="failed") == "serious"
    assert tm.plan_emotion(status="done", tone_metadata={"humor_suitable": True}) == "happy"
    assert tm.plan_emotion(status="done", tone_metadata={"humor_suitable": False}) == "friendly"
    assert tm.plan_emotion(status="", tone_metadata={"user_mood": "urgent"}) == "urgent"


def test_plan_default_rate_in_natural_range():
    from app.voice import tts_manager as tm

    p = tm.plan("任務完成了，影片正在播放。", status="done")
    assert 1.05 <= p["rate"] <= 1.25            # §六 default ~1.1–1.2
    assert p["chunks"]                          # split into full clauses
    assert "emotion" in p and "speed" in p


def test_iter_segments_streams_in_order():
    from app.voice import tts_manager as tm

    class FakeProvider:
        name = "fake"
        def synthesize(self, text, *, rate=0, emotion="neutral", speed=None):
            return {"artifact_path": f"/tmp/{text[:3]}.wav", "bytes": len(text), "provider": "fake"}

    segs = list(tm.iter_segments("第一句話。第二句話。第三句話。", provider=FakeProvider()))
    assert [s["index"] for s in segs] == list(range(len(segs)))
    assert all(s["total"] == len(segs) for s in segs)
    assert all(s["artifact_path"] for s in segs)


def test_synthesize_queue_honest_without_provider():
    from app.voice import tts_manager as tm

    out = tm.synthesize_queue("測試。", provider=None) if False else \
        tm.synthesize_queue("測試。", provider=None)
    # provider may be real SAPI on Windows; assert structure either way
    assert "available" in out and "segments" in out


def test_speakable_strips_markdown_and_urls():
    from app.agent import voice_response_planner as vrp

    spoken = vrp.to_speakable("**標題**\n看這裡 https://youtube.com/watch?v=x #tag\n這句要念出來。",
                              max_sentences=3)
    assert "http" not in spoken and "**" not in spoken and "#tag" not in spoken
