"""One empty read was taken as 「UIA cannot see this page」.

Chrome builds its accessibility tree lazily, on being asked, so the first query
returns an empty document while it is still being constructed. Measured on a live
window: 0 elements, then 106 on the next call with nothing happening in between.

That first empty answer decided the whole turn — the perception hub fell through
to Vision, which is slower, less precise, and costs a model call per look. It is
the same shape as everything else this week: an absence of evidence read as
evidence of absence.
"""

from __future__ import annotations

from app.browser import windows_uia_bridge as bridge


def _reads(sequence, monkeypatch):
    """Make the document reader return each result in turn."""
    calls = {"n": 0}

    def fake(handle, *, max_elements=400):
        index = min(calls["n"], len(sequence) - 1)
        calls["n"] += 1
        return sequence[index]

    monkeypatch.setattr(bridge, "_read_uia_document_tree", fake)
    monkeypatch.setattr(bridge, "full_tree_available", lambda: True)
    return calls


def test_a_tree_that_arrives_late_is_still_found(monkeypatch):
    calls = _reads([
        {"available": True, "elements": [], "reason": "uia_document_tree"},
        {"available": True, "elements": [{"role": "button"}] * 106,
         "reason": "uia_document_tree"},
    ], monkeypatch)

    result = bridge.page_elements_for_window("1234", settle_s=0)

    assert len(result["elements"]) == 106
    assert result["attempts"] == 2, "the first answer was not the final answer"
    assert calls["n"] == 2


def test_a_tree_found_immediately_costs_no_extra_wait(monkeypatch):
    calls = _reads([{"available": True, "elements": [{"role": "edit"}],
                     "reason": "uia_document_tree"}], monkeypatch)

    result = bridge.page_elements_for_window("1234", settle_s=0)

    assert result["attempts"] == 1
    assert calls["n"] == 1, "no retry when the first read already had the page"


def test_a_page_that_really_is_empty_gives_up_and_says_so(monkeypatch):
    _reads([{"available": True, "elements": [], "reason": ""}], monkeypatch)

    result = bridge.page_elements_for_window("1234", attempts=3, settle_s=0)

    assert result["elements"] == []
    assert result["attempts"] == 3
    assert result["reason"] == "page_document_empty", "an empty page is a fact, not a failure"


def test_without_the_com_backend_it_still_defers_to_vision(monkeypatch):
    monkeypatch.setattr(bridge, "full_tree_available", lambda: False)
    result = bridge.page_elements_for_window("1234")
    assert result["available"] is False
    assert result["reason"] == "page_document_backend_unavailable"
