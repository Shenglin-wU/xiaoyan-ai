from app.agent import cancellation, router


def test_direct_fill_route_finishes_registered_task(monkeypatch):
    seen = {}

    def fake_impl(conversation_id, *_args, **_kwargs):
        seen["state"] = cancellation.status(conversation_id)["state"]
        seen["active"] = cancellation.active()
        return {"status": "done"}

    monkeypatch.setattr(router, "_run_fill_with_open_impl", fake_impl)

    result = router._run_fill_with_open(
        "direct-fill-life", {}, "draft", "facebook", object(), reason="test")

    assert result["status"] == "done"
    assert seen == {"state": cancellation.RUNNING, "active": "direct-fill-life"}
    assert cancellation.status("direct-fill-life")["state"] == cancellation.COMPLETED
    assert cancellation.active() is None


def test_direct_fill_route_marks_exception_failed(monkeypatch):
    def fail(*_args, **_kwargs):
        raise RuntimeError("fill failed")

    monkeypatch.setattr(router, "_run_fill_with_open_impl", fail)

    try:
        router._run_fill_with_open(
            "direct-fill-fail", {}, "draft", "facebook", object(), reason="test")
    except RuntimeError:
        pass
    else:
        raise AssertionError("expected direct route failure")

    assert cancellation.status("direct-fill-fail")["state"] == cancellation.FAILED
    assert cancellation.active() is None
