"""§16.2/16.3: UIA empty -> MSAA/IA2 -> focus. The multi-backend chain must fall
through honestly, never stop, never fabricate links."""

from __future__ import annotations

from app.browser import accessibility_backends as ab
from app.browser.accessibility_backends import ia2_backend, msaa_backend, uia_backend


def test_backend_order():
    assert [b.source for b in ab.ordered_backends()] == ["uia", "msaa", "ia2"]


def test_uia_empty_falls_to_msaa(monkeypatch):
    monkeypatch.setattr(uia_backend, "available", lambda: True)
    monkeypatch.setattr(uia_backend, "links",
                        lambda h: {"available": False, "source": "uia", "links": []})
    monkeypatch.setattr(msaa_backend, "available", lambda: True)
    monkeypatch.setattr(msaa_backend, "links",
                        lambda h: {"available": True, "source": "msaa",
                                   "links": [{"name": "影片A", "clickable_point": [1, 2]},
                                             {"name": "影片B", "clickable_point": [3, 4]}]})
    r = ab.read_links("123")
    assert r["available"] is True and r["source"] == "msaa" and len(r["links"]) == 2


def test_all_backends_empty_is_honest(monkeypatch):
    for be in (uia_backend, msaa_backend, ia2_backend):
        monkeypatch.setattr(be, "available", lambda: True)
        monkeypatch.setattr(be, "links",
                            lambda h: {"available": False, "source": "x", "links": []})
    r = ab.read_links("123")
    assert r["available"] is False and r["links"] == []


def test_ia2_honest_when_typelib_absent():
    # On a machine without the IA2 typelib registered, IA2 must report unavailable
    # honestly (UIA/MSAA cover Chrome) — never a fabricated link.
    d = ia2_backend.links("0")
    assert d["available"] is False
