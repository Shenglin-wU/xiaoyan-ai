"""#6: web preflight must NOT degrade silently — on failure it still continues
(task-type dependent) but writes an in-context note so the model never claims a
fake success on an unconfirmed page."""

from app.agent import router
from app.browser import web_task_entry as wte


def test_web_preflight_exception_is_not_silent(monkeypatch):
    def boom(**kwargs):
        raise RuntimeError("preflight blew up")

    monkeypatch.setattr(wte, "run", boom)
    trace: dict = {}
    u = {
        "target_resolution": {"target_url": "https://example.com"},
        "execution_strategy": {"web_first": True},
        "goal": "open it",
    }
    out = router._web_preflight("convPF", "幫我開 example", u, trace)

    assert out["stop"] is False
    assert out["note_addition"].strip(), "preflight failure must add a context note (not silent)"
    assert "未確認" in out["note_addition"] or "前置" in out["note_addition"]
    assert trace["web_preflight_result"] == "error"
    assert "web_preflight_error" in trace


def test_web_preflight_skipped_when_not_web_first():
    # Not a degrade: when web-first isn't requested there is simply nothing to note.
    out = router._web_preflight("convPF2", "嗨", {"execution_strategy": {}}, {})
    assert out == {"stop": False, "note_addition": ""}
