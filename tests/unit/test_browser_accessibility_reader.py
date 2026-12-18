from __future__ import annotations

from app.browser import browser_accessibility_reader as reader


def test_reader_uses_page_document_scope(monkeypatch):
    calls = []
    monkeypatch.setattr(
        reader.uia,
        "page_elements_for_window",
        lambda handle: calls.append(handle) or {
            "available": True,
            "full_tree": True,
            "elements": [{
                "ref": "page:0:1",
                "role": "button",
                "name": "送出",
                "bounds": [10, 20, 80, 50],
                "visible": True,
            }],
        },
    )
    monkeypatch.setattr(
        reader.uia,
        "elements_for_window",
        lambda _handle: (_ for _ in ()).throw(AssertionError("window chrome was read")),
    )

    result = reader.read_page("77")

    assert calls == ["77"]
    assert result["available"] is True
    # A ref names the read it belongs to (UIA identity fix, 2026-11-28).
    assert result["elements"][0]["ref"] == f"page:0:1#{result['revision']}"


def test_reader_does_not_treat_browser_chrome_as_page(monkeypatch):
    monkeypatch.setattr(
        reader.uia,
        "page_elements_for_window",
        lambda _handle: {
            "available": False,
            "full_tree": True,
            "elements": [],
            "reason": "no_document_subtree",
        },
    )

    result = reader.read_page("77")

    assert result == {
        "available": False,
        "reason": "no_document_subtree",
        "full_tree": True,
    }
