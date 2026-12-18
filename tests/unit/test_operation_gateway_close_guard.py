from app.browser import operation_gateway as gw


def test_gateway_blocks_close_shortcut_before_runtime(monkeypatch):
    called = {"runtime": False}

    def fake_execute(_op, _payload):
        called["runtime"] = True
        return {"success": True}

    from app.browser import runtime_router
    monkeypatch.setattr(runtime_router, "execute", fake_execute)

    r = gw.execute("press_key", {"key": "Ctrl+W"}, task_id="t1", task_type="social_post")
    assert r["success"] is False
    assert r["error_type"] == "close_page_shortcut_forbidden"
    assert called["runtime"] is False


def test_gateway_blocks_close_page_operations(monkeypatch):
    called = {"runtime": False}

    def fake_execute(_op, _payload):
        called["runtime"] = True
        return {"success": True}

    from app.browser import runtime_router
    monkeypatch.setattr(runtime_router, "execute", fake_execute)

    r = gw.execute("close_tab", {}, task_id="t1", task_type="social_post")

    assert r["success"] is False
    assert r["status"] == gw.BLOCKED
    assert r["error_type"] == "close_page_operation_forbidden"
    assert called["runtime"] is False
