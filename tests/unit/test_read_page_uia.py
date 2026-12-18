"""browser_read_page 在正常瀏覽器(existing_uia,無 CDP)也能讀到頁面正文——
改用 Windows UIA Document 子樹本地擷取文字(不截圖、不上雲、不點擊),
讀不到時誠實 fall-through(needs_richer_page_access),絕不假造頁面內容。"""
from __future__ import annotations

from app.browser import runtime_router as rr
from app.browser import windows_uia_bridge as bridge


def test_clean_run_collapses_whitespace():
    assert bridge._clean_run("  hello   world \n foo ") == "hello world foo"
    assert bridge._clean_run("") == ""


def test_read_page_text_honest_without_handle():
    r = bridge.read_page_text("")
    assert r["available"] is False and not r["text"]


def test_read_page_uia_builds_success_from_bridge(monkeypatch):
    monkeypatch.setattr(bridge, "read_page_text", lambda h, **k: {
        "available": True, "source": "uia_document_text", "text": "第一段\n第二段",
        "text_len": 6, "truncated": False, "reason": "uia_document_text"})
    from app.browser import existing_browser_executor as ebx
    monkeypatch.setattr(ebx, "verify_foreground", lambda h: {"window_title": "測試頁 - Chrome"})
    res = rr._read_page_uia("12345", {})
    assert res is not None
    assert res["success"] and res["executed"] and res["verified"]
    assert res["active_backend"] == "existing_uia"
    assert res["text"] == "第一段\n第二段"
    assert res["title"] == "測試頁 - Chrome"
    assert "uia_document_text" in res["verification_evidence"]


def test_read_page_uia_none_falls_through(monkeypatch):
    # UIA exposed nothing → return None so the caller degrades honestly (never fake text)
    monkeypatch.setattr(bridge, "read_page_text",
                        lambda h, **k: {"available": False, "text": "", "reason": "no_text_in_document"})
    assert rr._read_page_uia("12345", {}) is None
    assert rr._read_page_uia("", {}) is None


def test_execute_read_page_routes_to_uia_text(monkeypatch):
    """execute('read_page') in existing_uia mode returns the UIA-read prose."""
    tok = rr.set_mode_override(rr.EXISTING_UIA)
    try:
        monkeypatch.setattr(rr.uia, "available", lambda: True)
        monkeypatch.setattr(rr, "_ensure_normal_window",
                            lambda: {"ok": True, "handle": "999", "browser": "chrome"})
        monkeypatch.setattr(bridge, "read_page_text", lambda h, **k: {
            "available": True, "source": "uia_document_text",
            "text": "小言瀏覽器工具本地測試頁\n這是內文。", "text_len": 18,
            "truncated": False, "reason": "uia_document_text"})
        from app.browser import existing_browser_executor as ebx
        monkeypatch.setattr(ebx, "verify_foreground", lambda h: {"window_title": "測試頁"})
        r = rr.execute("read_page", {})
        assert r["success"] and r["action"] == "read_page"
        assert "小言瀏覽器工具本地測試頁" in r["text"]
        assert r["active_backend"] == "existing_uia"
    finally:
        rr.reset_mode_override(tok)


def test_execute_read_page_degrades_honestly_when_uia_empty(monkeypatch):
    """No UIA text + no CDP + no extension → honest needs_richer_page_access, not fake."""
    tok = rr.set_mode_override(rr.EXISTING_UIA)
    try:
        monkeypatch.setattr(rr.uia, "available", lambda: True)
        monkeypatch.setattr(rr, "_ensure_normal_window",
                            lambda: {"ok": True, "handle": "999", "browser": "chrome"})
        monkeypatch.setattr(bridge, "read_page_text",
                            lambda h, **k: {"available": False, "text": "", "reason": "no_text_in_document"})
        monkeypatch.setattr(rr, "_cdp_available", lambda: False)
        monkeypatch.setattr(rr, "_use_extension", lambda: False)
        r = rr.execute("read_page", {})
        assert r["success"] is False
        assert r["error_type"] == "needs_richer_page_access"
    finally:
        rr.reset_mode_override(tok)
