"""Social work on real platforms never sends a picture of the screen to an AI model.

Found 2026-11-17 on the first real look-only observation of a signed-in Facebook page:
the page read (browser_snapshot -> perception hub) judged the accessibility read thin and
sent a screenshot to Gemini, although real AI was off and the plan promises screenshots
never leave the computer. Inside `runtime_router.no_picture_model()` every read is
accessibility only, whoever asks (observation, publishing, the publish-button search)."""
from __future__ import annotations

from types import SimpleNamespace

from app.browser import runtime_router, vision_observer
from app.social import observation, visible_publisher


def test_the_flag_is_off_by_default_and_on_inside_the_block():
    assert runtime_router.picture_model_allowed()
    with runtime_router.no_picture_model():
        assert not runtime_router.picture_model_allowed()
    assert runtime_router.picture_model_allowed()


def test_the_vision_observer_refuses_inside_the_block(tmp_path, monkeypatch):
    shot = tmp_path / "s.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\n")
    called = []
    monkeypatch.setattr(vision_observer, "_vision_call", lambda *a, **k: called.append(a) or "{}")
    monkeypatch.setattr(vision_observer, "available", lambda: {"available": True, "reason": ""})
    with runtime_router.no_picture_model():
        out = vision_observer.observe(str(shot), goal="x")
    assert out["available"] is False and out["reason"] == "picture_model_not_allowed"
    assert called == []


def test_a_page_read_inside_the_block_asks_the_hub_for_no_look(monkeypatch):
    from app.browser import perception_hub

    asked = []

    def fake_observe(handle, **kw):
        asked.append(kw)
        return {"available": False, "_layers": {}}

    monkeypatch.setattr(perception_hub, "observe", fake_observe)
    with runtime_router.no_picture_model():
        runtime_router._observe_page("123", {"goal": "發文"})
    assert asked and all(k.get("want_vision") is False and not k.get("force_vision") for k in asked)


def test_the_observation_guard_asks_every_snapshot_without_a_look():
    seen = []
    guard = observation.ReadOnlyGuard(lambda t, a: seen.append((t, dict(a))) or SimpleNamespace(success=True),
                                      host="www.facebook.com", level="look")
    guard("browser_snapshot", {"goal": "帳號"})
    assert seen == [("browser_snapshot", {"goal": "帳號", "want_vision": False})]


def test_publishing_and_looking_run_inside_the_block(monkeypatch):
    monkeypatch.setattr(visible_publisher, "_publish", lambda **kw: runtime_router.picture_model_allowed())
    monkeypatch.setattr(visible_publisher, "_find_on_screen", lambda *a, **kw: runtime_router.picture_model_allowed())
    assert visible_publisher.publish(destination={}, text="x") is False
    assert visible_publisher.find_on_screen({}, "x") is False
    assert runtime_router.picture_model_allowed()


def test_a_look_reads_again_until_the_page_has_settled(monkeypatch):
    counts = iter([0, 4, 40, 41, 41])
    current = {"n": 0}

    def dispatch(tool, args):
        if tool == "browser_snapshot":
            current["n"] = next(counts)
        return SimpleNamespace(success=True, data={"text": "facebook"})

    monkeypatch.setattr(runtime_router, "page_controls", lambda: [{"name": str(i)} for i in range(current["n"])])
    monkeypatch.setattr(runtime_router, "current_address", lambda: "https://www.facebook.com/")
    monkeypatch.setattr(observation.time, "sleep", lambda s: None)
    monkeypatch.setattr("app.desktop.window_capture.capture_window", lambda h: {"ok": False})
    guard = observation.ReadOnlyGuard(dispatch, host="www.facebook.com", level="look")
    out = observation._observe_page(guard, "1", {"url": "https://www.facebook.com/", "local": False}, None, "look")
    assert len(out["elements"]) == 41
    snaps = [c for c in guard.calls if c["tool"] == "browser_snapshot"]
    assert len(snaps) == 4 and all(c["args"]["want_vision"] is False for c in snaps)
