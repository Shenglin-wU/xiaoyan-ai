"""URL-validation-before-navigate + honest source failures (開發指令 §八/§十二).

These exercise the tool handler's pre-navigate gate without a real browser (an
invalid URL is rejected before service.execute is ever called)."""

from app.browser import service
from app.tools import browser as browser_tools


def test_invalid_url_rejected_before_navigation(monkeypatch):
    called = {"navigated": False}

    def _fake_execute(action, payload=None, timeout=30):
        called["navigated"] = True
        return {"success": True, "title": "ok"}

    monkeypatch.setattr(service, "execute", _fake_execute)
    # a guessed / malformed RESEARCH source must never reach the browser (§一: only
    # research sources are validated; normal user navigation is just opened)
    r = browser_tools._navigate({"url": "htp:/not-a-real-url", "source_role": "research_source"})
    assert r.success is False
    assert r.error_type == "invalid_source_url"
    assert called["navigated"] is False
    assert r.data.get("skip_source") is True


def test_punycode_host_rejected(monkeypatch):
    monkeypatch.setattr(service, "execute",
                        lambda *a, **k: {"success": True, "title": "ok"})
    r = browser_tools._navigate({"url": "https://xn--bad.example/path",
                                 "source_role": "research_source"})
    assert r.success is False and r.error_type == "invalid_source_url"


def _stub_reachable(monkeypatch, ok=True):
    from app.agent import source_validator
    monkeypatch.setattr(source_validator, "reachable",
                        lambda *a, **k: {"ok": ok, "status": 200 if ok else 404})


def test_404_page_is_reported_as_unusable_not_success(monkeypatch):
    # host is reachable, but the PAGE is a 404 (title) -> source_unusable
    _stub_reachable(monkeypatch, ok=True)
    monkeypatch.setattr(service, "execute",
                        lambda *a, **k: {"success": True, "actual_url": "https://data.gov.tw/x",
                                         "title": "404 Not Found"})
    r = browser_tools._navigate({"url": "https://data.gov.tw/x"})
    assert r.success is False and r.error_type == "source_unusable"
    assert r.data.get("skip_source") is True
    assert "404" not in r.error_message  # never surface raw 404 to the user


def test_valid_real_page_succeeds(monkeypatch):
    _stub_reachable(monkeypatch, ok=True)
    monkeypatch.setattr(service, "execute",
                        lambda *a, **k: {"success": True, "actual_url": "https://data.gov.tw/dataset/1",
                                         "title": "不動產成交案件"})
    r = browser_tools._navigate({"url": "https://data.gov.tw/dataset/1"})
    assert r.success is True and r.verified is True
