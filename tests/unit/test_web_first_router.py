"""Router preflight follows mode_policy: data queries do not open a site first;
human-operation web tasks do."""

from __future__ import annotations

from app.agent import router
from app.browser import web_task_entry as wte


class _P:
    name = "claude"
    model = "test"

    def build_initial_messages(self, *a, **k):
        return []


def _stub_provider(monkeypatch, captured):
    def _run(provider, message, **kwargs):
        captured["loop_ran"] = True
        captured["note"] = kwargs.get("context_note", "")
        return {"status": "done", "friendly_message": "done", "steps": [],
                "confirmation": None, "context_update": {}, "meta": {}}

    monkeypatch.setattr(router, "select_provider", lambda: (_P(), ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    monkeypatch.setattr(router.loop, "run_tool_loop", _run)


def test_plain_web_query_skips_hard_preflight(monkeypatch):
    captured = {}
    _stub_provider(monkeypatch, captured)
    called = {"pf": False}
    monkeypatch.setattr(wte, "run", lambda **k: called.__setitem__("pf", True) or {})

    res = router.handle_chat("What are the latest Taiwan housing news?", "t_policy_web_query")

    assert called["pf"] is False
    assert res["meta"]["trace"]["web_first"] is False
    assert captured["loop_ran"] is True


def test_real_price_human_operation_preflights_official_site(monkeypatch):
    captured = {}
    _stub_provider(monkeypatch, captured)
    called = {}
    def _preflight(**k):
        called["preflight"] = k
        return {"result": wte.OBSERVED, "obstructions_handled": [], "reason": "",
                "opened": True, "observation": {}}

    monkeypatch.setattr(wte, "run", _preflight)

    from app.browser import real_price_agent
    monkeypatch.setattr(real_price_agent, "run", lambda *a, **k: {
        "result": "partial", "why_stopped": "form_fields_not_detected",
        "fields_detected": [], "filled_fields": [], "query_attempted": False,
        "candidate_count": 0, "dom_candidates_count": 0, "uia_candidates_count": 0,
        "vision_candidates_count": 0})

    res = router.handle_chat("lvr real_price query Yangmei Jinshan building",
                             "t_policy_real_price")

    assert called["preflight"]["task_type"] == "real_price_query"
    assert res["meta"]["trace"]["web_first"] is True
    assert res["meta"]["trace"]["web_task_entry_entered"] is True
    assert res["meta"]["trace"]["real_price"]["query_form_agent_entered"] is True


def test_needs_user_attention_short_circuits_before_loop(monkeypatch):
    captured = {}
    _stub_provider(monkeypatch, captured)
    monkeypatch.setattr(wte, "run", lambda **k: {
        "result": wte.NEEDS_USER_ATTENTION, "reason": "login_required",
        "obstructions_handled": [], "opened": True, "observation": {}})

    res = router.handle_chat("lvr real_price query Yangmei Jinshan building",
                             "t_policy_attn")

    assert res["status"] == router.progress.NEEDS_USER_ATTENTION
    assert captured.get("loop_ran") is not True
    assert res["meta"]["trace"]["web_task_entry_entered"] is True


def test_pure_chat_skips_preflight(monkeypatch):
    captured = {}
    _stub_provider(monkeypatch, captured)
    called = {"pf": False}
    monkeypatch.setattr(wte, "run", lambda **k: called.__setitem__("pf", True) or {})

    res = router.handle_chat("你好，介紹一下你自己", "t_policy_chat")

    assert called["pf"] is False
    assert res["meta"]["trace"]["web_first"] is False
    assert captured["loop_ran"] is True


def test_line_desktop_software_request_skips_web_preflight_even_if_misresolved(monkeypatch):
    called = {"pf": False}
    monkeypatch.setattr(wte, "run", lambda **k: called.__setitem__("pf", True) or {})
    trace = {}

    out = router._web_preflight(
        "t_policy_line_desktop",
        "打開 LINE 軟體",
        {
            "intent": "open_app",
            "target_resolution": {"target_url": "https://line.me/", "task_type": "open_app"},
            "execution_strategy": {"web_first": True},
        },
        trace,
    )

    assert out == {"stop": False, "note_addition": ""}
    assert called["pf"] is False
    assert trace["web_preflight_result"] == "skipped_local_desktop_request"
