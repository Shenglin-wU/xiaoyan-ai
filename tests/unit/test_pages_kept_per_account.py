"""A Pages list belongs to the account it was read under (2026-12-04).

One list per platform let account A's Pages be offered as 「your Pages」 while account B was
signed in, and every read overwrote the other account's list. Names are made up.
"""

from __future__ import annotations

import pytest

from app.safety import action_authorization as aa
from app.social import identity


@pytest.fixture(autouse=True)
def _store(monkeypatch):
    kept: dict = {}
    from app.db import database

    real_get, real_set = database.get_setting, database.set_setting
    monkeypatch.setattr(database, "get_setting",
                        lambda k, d=None: kept.get(k, d) if k == identity._SETTING else real_get(k, d))
    monkeypatch.setattr(database, "set_setting",
                        lambda k, v: kept.__setitem__(k, v) if k == identity._SETTING else real_set(k, v))
    monkeypatch.setattr(aa, "confirmed", lambda p: [])
    return kept


def test_two_accounts_keep_their_own_lists():
    identity.remember_pages("facebook", ["甲的小店"], "王小明")
    identity.remember_pages("facebook", ["乙的工作室"], "陳小華")
    assert identity.known_pages("facebook", "王小明") == ["甲的小店"]
    assert identity.known_pages("facebook", "陳 小華") == ["乙的工作室"]
    # Nothing says whose: neither list is offered as 「the」 Pages.
    assert identity.known_pages("facebook") == []
    assert identity.resolve("facebook", {"as": identity.PAGE, "name": ""}) == {"as": identity.PAGE, "name": ""}
    # A duplicate of any of the owner's Pages is still refused when creating.
    assert set(identity.known_pages("facebook", every=True)) == {"甲的小店", "乙的工作室"}


def test_the_one_confirmed_account_names_whose_list(monkeypatch):
    identity.remember_pages("facebook", ["甲的小店"], "王小明")
    identity.remember_pages("facebook", ["乙的工作室"], "陳小華")
    monkeypatch.setattr(aa, "confirmed", lambda p: [{"name": "陳小華", "kind": "person"}])
    assert identity.known_pages("facebook") == ["乙的工作室"]


def test_a_list_whose_account_is_not_known_is_never_the_current_accounts(_store, monkeypatch):
    """(2026-12-05) A list kept before accounts were told apart, or a list read under another
    account that happens to be the only one kept, is never offered as the Pages of whoever is
    signed in now."""
    _store[identity._SETTING] = {"facebook": {"pages": ["舊清單專頁"]}}
    assert identity.known_pages("facebook") == []
    monkeypatch.setattr(aa, "confirmed", lambda p: [{"name": "陳小華", "kind": "person"}])
    assert identity.known_pages("facebook") == []
    assert identity.known_pages("facebook", "陳小華") == []
    assert identity.known_pages("facebook", "") == []
    assert identity.resolve("facebook", {"as": identity.PAGE, "name": ""}) == {"as": identity.PAGE, "name": ""}
    # A list read under another account, the only one kept, is still not 陳小華's.
    identity.remember_pages("facebook", ["甲的小店"], "王小明")
    assert identity.known_pages("facebook") == []
    assert aa.intended_account("facebook", "用粉專發一篇")["name"] == ""
    # The old list is kept (not lost), only never handed out as someone's.
    assert "舊清單專頁" in identity.known_pages("facebook", every=True)
    assert "pages" not in _store[identity._SETTING]["facebook"]


def test_a_page_another_account_has_does_not_stop_creating_one_of_that_name():
    identity.remember_pages("facebook", ["甲的小店"], "王小明")
    identity.remember_pages("facebook", ["乙的工作室"], "陳小華")
    form = [{"role": "edit", "name": "粉絲專頁名稱（必填）", "value": "甲的小店"}]
    # The account creating it already has one of that name: refused.
    assert aa.creation_problem(form, "facebook", "王小明")[0] == "page_already_exists"
    # Another account's Page of that name is not this account's: not refused, nothing told.
    assert aa.creation_problem(form, "facebook", "陳小華") is None
    # No account named: every list is checked (the cautious side).
    assert aa.creation_problem(form, "facebook")[0] == "page_already_exists"
