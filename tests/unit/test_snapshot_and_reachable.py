"""§七 reachability gate + §十 model-facing snapshot payload tests."""

import json

from app.browser import service
from app.tools import browser as browser_tools
from app.tools.results import ToolResult


# --- §十: full elements stay LOCAL; the model only receives relevant groups ---
def test_private_keys_hidden_from_llm_but_kept_in_data():
    res = ToolResult(success=True, summary="ok",
                     data={"groups": {"forms": [{"ref": "e1"}]}, "relevant_elements_count": 1,
                           "elements": [{"ref": f"e{i}"} for i in range(200)]},
                     private_keys=["elements"])
    payload = json.loads(res.content_for_llm())
    assert "groups" in payload["data"]
    assert "elements" not in payload["data"]       # 200 nodes never reach the model
    assert res.data["elements"]                     # but still available locally


def test_snapshot_marks_elements_private(monkeypatch):
    monkeypatch.setattr(service, "execute",
                        lambda *a, **k: {"success": True, "url": "x", "title": "t", "revision": 3,
                                         "elements": [{"ref": "e1", "role": "button", "name": "送出"},
                                                      {"ref": "e2", "role": "textbox", "name": "搜尋"}],
                                         "element_count": 2, "total_operable": 2})
    res = browser_tools._snapshot({})
    assert "elements" in res.private_keys
    payload = json.loads(res.content_for_llm())
    assert "groups" in payload["data"] and "elements" not in payload["data"]
    # no "200 個元素 / max_elements" wording in the model-facing summary
    for bad in ("200", "max_elements", "個可操作元素"):
        assert bad not in payload.get("summary", "")


# --- §七: real reachability check before opening a research source ---
def test_unreachable_source_not_opened(monkeypatch):
    opened = {"v": False}
    monkeypatch.setattr(service, "execute",
                        lambda *a, **k: opened.__setitem__("v", True) or {"success": True})
    from app.agent import source_validator
    monkeypatch.setattr(source_validator, "reachable",
                        lambda *a, **k: {"ok": False, "status": 404, "reason": "http_404"})
    r = browser_tools._navigate({"url": "https://data.gov.tw/missing"})
    assert r.success is False and r.error_type == "source_unreachable"
    assert opened["v"] is False                     # never navigated
    assert "404" not in r.error_message             # raw 404 not surfaced


def test_reachable_source_is_opened(monkeypatch):
    monkeypatch.setattr(service, "execute",
                        lambda *a, **k: {"success": True, "actual_url": "https://data.gov.tw/ok",
                                         "title": "不動產實價登錄"})
    from app.agent import source_validator
    monkeypatch.setattr(source_validator, "reachable", lambda *a, **k: {"ok": True, "status": 200})
    r = browser_tools._navigate({"url": "https://data.gov.tw/ok"})
    assert r.success is True


def test_local_fixture_bypasses_reachability(monkeypatch):
    # file:// fixtures must not be blocked by a network check
    monkeypatch.setattr(service, "execute",
                        lambda *a, **k: {"success": True, "actual_url": "file:///x.html", "title": "fix"})
    called = {"reach": False}
    from app.agent import source_validator
    monkeypatch.setattr(source_validator, "reachable",
                        lambda *a, **k: called.__setitem__("reach", True) or {"ok": True})
    r = browser_tools._navigate({"url": "file:///C:/tmp/x.html"})
    assert r.success is True and called["reach"] is False
