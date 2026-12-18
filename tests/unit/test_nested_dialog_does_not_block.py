"""Option A of the dialog rule (owner's go-ahead 2026-12-13, after the real diagnostic look):
a dialog nested inside the dialog that holds the control does not block it. Everything else the
rule refused is still refused. Offline: a stand-in accessibility tree walked by the REAL
`_within`, `_blocking_dialog`, `interaction_check_live` and `why_not_actable`."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.browser import windows_uia_bridge as bridge


class Node(SimpleNamespace):
    pass


def tree():
    """The real composer of 2026-12-13: page document → composer (501x429, holds the field and
    its own 501x61 header dialog); a button of the page behind it."""
    doc = Node(name="doc", parent=None, CurrentName="")
    composer = Node(name="composer", parent=doc, CurrentName="建立貼文")
    header = Node(name="header", parent=composer, CurrentName="建立貼文")
    group = Node(name="group", parent=composer, CurrentName="")
    field = Node(name="field", parent=group, CurrentName="在想些什麼？",
                 CurrentIsEnabled=True, CurrentIsOffscreen=False)
    behind = Node(name="behind", parent=doc, CurrentName="相片／影片",
                  CurrentIsEnabled=True, CurrentIsOffscreen=False)
    return SimpleNamespace(doc=doc, composer=composer, header=header, field=field, behind=behind)


def fake_uia(t):
    walker = SimpleNamespace(GetParentElement=lambda n: n.parent)
    return SimpleNamespace(RawViewWalker=walker, CompareElements=lambda a, b: a is b,
                           ElementFromHandle=lambda h: t.doc)


@pytest.fixture
def page(monkeypatch):
    t = tree()
    monkeypatch.setattr(bridge, "_element_bounds", lambda e: [100, 100, 400, 140])
    monkeypatch.setattr(bridge, "what_is_on_top", lambda *a, **k: {"state": "clear"})
    return t


def test_the_composers_own_header_does_not_block_its_field(page, monkeypatch):
    monkeypatch.setattr(bridge, "_open_dialogs", lambda iuia, root: [page.composer, page.header])
    iuia = fake_uia(page)
    assert bridge._blocking_dialog(iuia, page.field, [page.composer, page.header]) is None
    assert bridge.interaction_check_live(iuia, page.field, "900")["ok"]
    # the same, whatever order the dialogs are listed in
    monkeypatch.setattr(bridge, "_open_dialogs", lambda iuia, root: [page.header, page.composer])
    assert bridge.interaction_check_live(iuia, page.field, "900")["ok"]


def test_the_page_behind_an_open_composer_is_still_blocked(page, monkeypatch):
    monkeypatch.setattr(bridge, "_open_dialogs", lambda iuia, root: [page.composer, page.header])
    v = bridge.interaction_check_live(fake_uia(page), page.behind, "900")
    assert not v["ok"] and v["reason"] == "blocked_by_dialog"


def test_two_dialogs_side_by_side_still_block_each_other(page, monkeypatch):
    other = Node(name="other", parent=page.doc, CurrentName="提醒")
    monkeypatch.setattr(bridge, "_open_dialogs", lambda iuia, root: [page.composer, other])
    v = bridge.interaction_check_live(fake_uia(page), page.field, "900")
    assert not v["ok"] and v["reason"] == "blocked_by_dialog" and v["by"]["name"] == "提醒"


def test_a_dialog_that_merely_lies_inside_another_one_not_holding_the_field_still_blocks(page, monkeypatch):
    """A confirmation inside a SECOND dialog the field is not in: nested, but not in one that holds it."""
    other = Node(name="other", parent=page.doc, CurrentName="另一個")
    inner = Node(name="inner", parent=other, CurrentName="確認")
    monkeypatch.setattr(bridge, "_open_dialogs", lambda iuia, root: [page.composer, inner])
    v = bridge.interaction_check_live(fake_uia(page), page.field, "900")
    assert not v["ok"] and v["reason"] == "blocked_by_dialog" and v["by"]["name"] == "確認"


def test_a_confirmation_inside_the_composer_lying_over_the_field_is_caught_by_the_hit_test(page, monkeypatch):
    confirm = Node(name="confirm", parent=page.composer, CurrentName="要捨棄嗎？")
    monkeypatch.setattr(bridge, "_open_dialogs", lambda iuia, root: [page.composer, confirm])
    monkeypatch.setattr(bridge, "what_is_on_top", lambda *a, **k: {"state": "covered", "covered_by": {"role": "window"}})
    v = bridge.interaction_check_live(fake_uia(page), page.field, "900")
    assert not v["ok"] and v["reason"] == "target_covered"


def test_not_knowing_whether_it_is_nested_keeps_it_a_blocker(page, monkeypatch):
    """`_within` that cannot walk the tree answers False: the header is then not known to be nested."""
    monkeypatch.setattr(bridge, "_open_dialogs", lambda iuia, root: [page.composer, page.header])
    real = bridge._within

    def within(iuia, element, container):
        if element is page.header:
            return False      # the header's parents could not be read
        return real(iuia, element, container)

    monkeypatch.setattr(bridge, "_within", within)
    v = bridge.interaction_check_live(fake_uia(page), page.field, "900")
    assert not v["ok"] and v["reason"] == "blocked_by_dialog"


def test_a_control_with_no_dialog_holding_it_is_blocked_by_any_open_dialog(page, monkeypatch):
    monkeypatch.setattr(bridge, "_open_dialogs", lambda iuia, root: [page.header])
    v = bridge.interaction_check_live(fake_uia(page), page.behind, "900")
    assert not v["ok"] and v["reason"] == "blocked_by_dialog"


def test_the_diagnostic_names_the_same_blocker_as_the_rule(page, monkeypatch):
    monkeypatch.setattr(bridge, "full_tree_available", lambda: True)
    monkeypatch.setattr(bridge, "_uia", lambda: fake_uia(page))
    monkeypatch.setattr(bridge, "_locate", lambda *a, **k: {"ok": True, "element": page.field})
    monkeypatch.setattr(bridge, "_ancestor_chain", lambda *a, **k: [])
    monkeypatch.setattr(bridge, "interaction_check", bridge.interaction_check_live)
    other = Node(name="other", parent=page.doc, CurrentName="提醒")
    monkeypatch.setattr(bridge, "_open_dialogs", lambda iuia, root: [page.composer, page.header, other])
    r = bridge.why_not_actable("900", {"name": "在想些什麼？", "role": "edit"})
    assert r["reason"] == "blocked_by_dialog"
    assert [d["is_the_blocker"] for d in r["dialogs"]] == [False, False, True]
    monkeypatch.setattr(bridge, "_open_dialogs", lambda iuia, root: [page.composer, page.header])
    r = bridge.why_not_actable("900", {"name": "在想些什麼？", "role": "edit"})
    assert r["ok"] and not any(d["is_the_blocker"] for d in r["dialogs"])
    assert r["dialogs"][1]["inside_one_that_contains_it"]
