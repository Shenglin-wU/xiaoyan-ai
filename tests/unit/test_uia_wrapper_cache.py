"""A broken comtypes wrapper cache is rebuilt once instead of blinding every page read.

Another person's computer logged uia_tree_error:ModuleNotFoundError on every read since
July 2026: no tab, address bar or page was ever seen there."""

from __future__ import annotations

import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows UIA")


def test_a_missing_wrapper_module_is_regenerated_once(monkeypatch):
    from app.browser import windows_uia_bridge as bridge

    calls, cleared = [], []

    def create():
        calls.append(1)
        if len(calls) == 1:
            raise ModuleNotFoundError("No module named 'comtypes.gen._MISSING'")
        return "uia"

    monkeypatch.setattr(bridge, "_create_uia", create)
    monkeypatch.setattr(bridge, "_forget_generated_wrappers", lambda: cleared.append(1))
    assert bridge._uia() == "uia"
    assert len(calls) == 2 and cleared == [1]


def test_a_second_failure_is_not_retried_forever(monkeypatch):
    from app.browser import windows_uia_bridge as bridge

    def create():
        raise ModuleNotFoundError("still missing")

    monkeypatch.setattr(bridge, "_create_uia", create)
    monkeypatch.setattr(bridge, "_forget_generated_wrappers", lambda: None)
    with pytest.raises(ModuleNotFoundError):
        bridge._uia()
