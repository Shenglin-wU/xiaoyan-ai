"""§6/§16.4: candidate_extractor produces the §6 schema from real-shaped backend
output, and falls through to the lightweight CPU visual locator when accessibility +
focus yield nothing."""

from __future__ import annotations

from app.browser import candidate_extractor as ce
from app.browser import lightweight_visual_locator as visual
from app.browser import web_candidates


def test_extract_schema_fields(monkeypatch):
    pool = {"available": True, "source": "uia_document", "count": 2,
            "candidates": [
                {"candidate_id": "wc1", "name": "熱血直播現場 LIVE", "clickable_point": [10, 20],
                 "bounds": [0, 0, 100, 40], "is_ad_like": False, "is_shorts": False},
                {"candidate_id": "wc2", "name": "普通熱血歌", "clickable_point": [10, 60],
                 "bounds": [0, 50, 100, 90], "is_ad_like": False, "is_shorts": False}],
            "ranked": [
                {"candidate_id": "wc1", "name": "熱血直播現場 LIVE", "score": 0.8,
                 "clickable_point": [10, 20], "bounds": [0, 0, 100, 40]},
                {"candidate_id": "wc2", "name": "普通熱血歌", "score": 0.6,
                 "clickable_point": [10, 60], "bounds": [0, 50, 100, 90]}]}
    monkeypatch.setattr(web_candidates, "build_pool", lambda *a, **k: pool)
    out = ce.extract("123", query="熱血")
    assert out["available"] and out["page_state"] == "results_visible"
    c = out["ranked"][0]
    for f in ("candidate_id", "source", "role", "label", "bounds", "clickable_point",
              "is_ad", "is_shorts", "is_live", "attempted", "rejected", "confidence"):
        assert f in c
    assert c["is_live"] is True            # "LIVE" detected
    assert c["attempted"] is False and c["rejected"] is False
    assert c["clickable_point"] == [10, 20]


def test_extract_visual_fallback(monkeypatch):
    monkeypatch.setattr(web_candidates, "build_pool",
                        lambda *a, **k: {"available": False, "ranked": [], "candidates": [],
                                         "reason": "no_accessibility_links"})
    monkeypatch.setattr(visual, "locate_clickable_regions",
                        lambda *a, **k: {"available": True, "regions": [
                            {"bounds": [0, 0, 200, 120], "clickable_point": [100, 60], "confidence": 0.4},
                            {"bounds": [0, 130, 200, 250], "clickable_point": [100, 190], "confidence": 0.3}]})
    out = ce.extract("123", query="x")
    assert out["available"] and out["source"] == "visual"
    assert out["count"] == 2 and out["ranked"][0]["clickable_point"] == [100, 60]
    assert out["ranked"][0]["role"] == "video_result"


def test_extract_honest_when_everything_empty(monkeypatch):
    monkeypatch.setattr(web_candidates, "build_pool",
                        lambda *a, **k: {"available": False, "ranked": [], "candidates": [],
                                         "reason": "no_accessibility_links"})
    monkeypatch.setattr(visual, "locate_clickable_regions",
                        lambda *a, **k: {"available": False, "regions": []})
    out = ce.extract("123", query="x")
    assert out["available"] is False and out["candidates"] == []


def test_visual_cluster_regions_pure():
    # a synthetic detail grid with one high-contrast block -> one region
    grid = [[0.0] * 10 for _ in range(10)]
    for r in range(2, 6):
        for c in range(2, 6):
            grid[r][c] = 0.0 if (r + c) % 2 else 255.0   # checkerboard => high local contrast
    detail = visual.detail_map(grid)
    regions = visual.cluster_regions(detail, 1000, 1000)
    assert regions and regions[0]["clickable_point"]
