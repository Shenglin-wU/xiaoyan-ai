from __future__ import annotations

from app.agent import capability_catalog, capability_overview


def test_capability_catalog_has_unique_stable_keys():
    keys = [c["key"] for c in capability_catalog.STABLE_CAPABILITIES]
    assert len(keys) == len(set(keys))
    assert {"browser_operation", "voice_input", "personal_environment"} <= set(keys)


def test_capability_overview_exposes_catalog_for_frontends():
    ov = capability_overview.overview()
    assert "catalog" in ov
    assert ov["catalog"]["stable"]
    assert ov["catalog"]["staged"]
