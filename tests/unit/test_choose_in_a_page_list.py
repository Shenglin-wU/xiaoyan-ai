"""A list / dropdown in the owner's browser can be chosen from (2026-10-17).

browser_select_option had no implementation in the existing-browser runtime: every
「選簡答」 answered needs_richer_page_access, and a Google Form's questions kept the
default multiple-choice type. Idea from microsoft/UFO's use of UIA control patterns
(MIT): choose by NAME through SelectionItem / ExpandCollapse, read the selection back.
"""

from __future__ import annotations

from app.browser import page_accessibility_service as pas
from app.browser import runtime_router as rr
from app.browser import windows_uia_bridge as bridge


def test_a_named_list_is_offered_as_a_chooser_and_an_unnamed_one_is_not():
    groups, _ = pas.group_elements([
        {"ref": "page:0:79", "role": "list", "name": "問題類型"},
        {"ref": "page:0:12", "role": "list", "name": ""},
        {"ref": "page:0:52", "role": "edit", "name": "問題", "value": "社區名稱"}])
    names = [(f["role"], f["name"]) for f in groups["forms"]]
    assert ("list", "問題類型") in names and ("list", "") not in names
    assert next(f for f in groups["forms"] if f["role"] == "list")["choose_with"] == "browser_select_option"


def _obs(monkeypatch, role="list"):
    monkeypatch.setattr(rr, "_OBS", {"revision": 9, "fused_elements": [
        {"source": "uia", "ref": "page:0:79", "role": role, "name": "問題類型", "bounds": [1, 2, 3, 4]}]})
    monkeypatch.setattr(rr, "_SEEN", {"revision": 9})
    monkeypatch.setattr(rr.uia, "focus", lambda h: {"foreground": True})


def test_choosing_reads_the_selection_back(monkeypatch):
    _obs(monkeypatch)
    seen = {}
    monkeypatch.setattr(bridge, "select_in_page_list",
                        lambda h, target, label: seen.update(target=target, label=label)
                        or {"success": True, "verified": True, "selected": label})
    r = rr._select_target("123", {"target_ref": "page:0:79", "label": "簡答"})
    assert r["success"] and r["verified"] and r["selected"] == "簡答"
    assert seen["target"]["name"] == "問題類型" and seen["label"] == "簡答"


def test_a_stale_read_or_a_non_list_is_refused(monkeypatch):
    _obs(monkeypatch)
    monkeypatch.setattr(rr, "_SEEN", {"revision": 8})
    assert rr._select_target("123", {"target_ref": "page:0:79", "label": "簡答"})["error_type"] == "stale_element_ref"
    _obs(monkeypatch, role="button")
    assert rr._select_target("123", {"target_ref": "page:0:79", "label": "簡答"})["error_type"] == "wrong_interaction_type"


def test_an_option_that_is_not_there_is_said(monkeypatch):
    _obs(monkeypatch)
    monkeypatch.setattr(bridge, "select_in_page_list",
                        lambda h, target, label: {"success": False, "error": "option_not_found"})
    r = rr._select_target("123", {"target_ref": "page:0:79", "label": "不存在的題型"})
    assert not r["success"] and "不存在的題型" in r["error_message"]


def test_the_runtime_routes_select_option_to_it():
    import inspect

    src = inspect.getsource(rr)
    # Routed inside the step's declared inputs (input_gate.CHOOSE, 2026-11-30).
    assert 'if action == "select_option":' in src
    assert 'lambda: _select_target(handle, payload))' in src


def test_a_list_says_what_it_shows_now():
    groups, _ = pas.group_elements([{"ref": "page:0:89", "role": "list", "name": "問題類型", "value": "簡答"}])
    assert groups["forms"][0]["value"] == "簡答"
