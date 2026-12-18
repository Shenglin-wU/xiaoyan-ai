"""§4/§8/§10/§13/§14/§16: the provider-free Local Controller state machine."""

from __future__ import annotations

from app.browser import action_loop, local_controller, perception_loop


def _pool(*names):
    ranked = [{"candidate_id": f"c{i}", "name": n, "clickable_point": [10, 10 * i],
               "source": "uia", "is_ad": False, "is_shorts": False} for i, n in enumerate(names, 1)]
    return {"available": True, "count": len(ranked), "source": "uia_document",
            "revision": 1, "ranked": ranked, "candidates": ranked, "page_state": "results_visible"}


def test_controller_first_dead_then_second_plays(monkeypatch):
    monkeypatch.setattr(perception_loop, "observe", lambda h, **k: _pool("歌一", "歌二"))
    monkeypatch.setattr(action_loop, "act", lambda h, c: {"clicked": True, "method": "uia_invoke"})
    seq = iter([{"verified": False, "evidence": [], "changed": True},
                {"verified": True, "evidence": ["audio_session_active", "frame_changed"], "changed": True}])
    monkeypatch.setattr(action_loop, "verify", lambda h, b: next(seq))
    monkeypatch.setattr("app.browser.action_verifier.window_title", lambda h: "t")

    out = local_controller.run(handle="123", query="歌")
    assert out["success"] is True and out["stage"] == "completed"
    assert out["candidate_id"] == "c2"                 # first rejected, second played
    rec = out["record"]
    assert rec["search_count"] == 0 and rec["tabs_created"] == 0   # never searched / new-tabbed
    assert rec["local_action_count"] == 2 and rec["llm_rounds"] == 0  # provider-free
    assert rec["verification_evidence"]


def test_controller_honest_stop_when_all_fail(monkeypatch):
    monkeypatch.setattr(perception_loop, "observe", lambda h, **k: _pool("歌一", "歌二"))
    monkeypatch.setattr(action_loop, "act", lambda h, c: {"clicked": True, "method": "bounds_click"})
    monkeypatch.setattr(action_loop, "verify", lambda h, b: {"verified": False, "evidence": [], "changed": False})
    monkeypatch.setattr("app.browser.action_verifier.window_title", lambda h: "t")

    out = local_controller.run(handle="123", query="歌",
                               budget={"max_candidate_attempts": 2})
    assert out["success"] is False and out["reason"] == "no_playable_candidate"
    assert out["record"]["local_action_count"] == 2   # bounded, then honest stop


def test_controller_no_results_honest(monkeypatch):
    monkeypatch.setattr(perception_loop, "observe",
                        lambda h, **k: {"available": False, "count": 0, "revision": 1,
                                        "reason": "no_candidates", "source": ""})
    out = local_controller.run(handle="123", query="x",
                               budget={"max_observations_same_revision": 1})
    assert out["success"] is False and out["stage"] == "query_submitted"
    assert out["record"]["duplicate_observations"] >= 1


def test_controller_is_provider_free():
    # The local loop must not depend on a remote provider (§8/§10): it completes
    # with no provider configured because it never imports/calls one.
    import inspect

    src = inspect.getsource(local_controller)
    assert "providers" not in src and "BaseAgentProvider" not in src
    assert "run_tool_loop" not in src                  # not a second agent loop


def test_play_media_tool_uses_controller(monkeypatch):
    from app.browser import local_controller as lc
    from app.browser import local_media_controller as lmc

    monkeypatch.setattr(lc, "run", lambda **k: {"success": True, "stage": "completed",
                                                "candidate_id": "c1", "name": "歌",
                                                "record": {"verification_evidence": ["x"],
                                                           "local_action_count": 1,
                                                           "candidate_source": "uia"}})
    out = lmc.play_from_current_results(handle="123", query="歌")
    assert out["success"] is True and out["candidate_id"] == "c1"
