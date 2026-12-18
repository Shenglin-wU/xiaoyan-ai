"""Tests for the low-resource local-first Browser Perception-Action Loop
(開發指令: 低資源本機瀏覽器執行迴圈).

Covers the pure/orchestration logic: the corrected UIA ControlType map (links!),
candidate_pool building (Shorts/ad exclusion, viewport, clickable points, ranking),
backend honesty, and the provider-free local media controller loop. Real-machine
accessibility extraction is verified separately against a live Chrome window.
"""

from __future__ import annotations

from app.browser import web_candidates as wc
from app.browser import windows_uia_bridge as uia


# --- the real bug: ControlType map had wrong ids so LINKS were never recognised --
def test_controltype_map_links_and_friends_correct():
    assert uia._CONTROLTYPE_ROLE[50005] == "link"        # Hyperlink (was "edit")
    assert uia._CONTROLTYPE_ROLE[50004] == "edit"
    assert uia._CONTROLTYPE_ROLE[50006] == "image"
    assert uia._CONTROLTYPE_ROLE[50007] == "listitem"
    assert uia._CONTROLTYPE_ROLE[50013] == "radio"
    assert uia._CONTROLTYPE_ROLE[50030] == "document"
    assert uia._CONTROLTYPE_ROLE[50000] == "button"


def test_clickable_point_centre_and_degenerate():
    assert uia.clickable_point([10, 20, 110, 220]) == [60, 120]
    assert uia.clickable_point([10, 20, 10, 20]) is None
    assert uia.clickable_point(None) is None


# --- candidate_pool building (pure) --------------------------------------------
def _link(name, *, href="", bounds=(100, 200, 400, 260), visible=True):
    pt = uia.clickable_point(list(bounds))
    return {"name": name, "href": href, "bounds": list(bounds), "clickable_point": pt,
            "visible": visible}


def test_links_to_candidates_excludes_shorts_flags_ads():
    links = [
        _link("熱血搖滾 Live"),
        _link("精選 Shorts 短片", href="https://www.youtube.com/shorts/abc"),
        _link("贊助 廣告影片"),
        _link("另一首熱血歌"),
    ]
    cands = wc.links_to_candidates(links, window_rect=[0, 0, 1920, 1080])
    names = [c["name"] for c in cands]
    assert "精選 Shorts 短片" not in names            # Shorts excluded up front
    assert all(c["clickable_point"] for c in cands)   # every candidate is clickable
    ad = next(c for c in cands if "廣告" in c["name"])
    assert ad["is_ad_like"] is True
    assert all(c["candidate_id"].startswith("wc") for c in cands)


def test_links_to_candidates_marks_viewport():
    links = [_link("可視", bounds=(100, 100, 300, 140)),
             _link("畫面外", bounds=(5000, 5000, 5200, 5040))]
    cands = wc.links_to_candidates(links, window_rect=[0, 0, 1920, 1080])
    inv = {c["name"]: c["in_viewport"] for c in cands}
    assert inv["可視"] is True and inv["畫面外"] is False


def test_build_pool_ranks_and_keeps_clickable_point(monkeypatch):
    fake = {"available": True, "source": "uia_document",
            "links": [_link("熱血搖滾現場 Live"), _link("登入"),
                      _link("另一首熱血歌曲")]}
    monkeypatch.setattr(wc, "_gather_links", lambda h: fake)
    monkeypatch.setattr(wc, "_window_rect", lambda h: [0, 0, 1920, 1080])
    pool = wc.build_pool("123", query="熱血搖滾")
    assert pool["available"] is True and pool["count"] >= 2
    assert pool["ranked"], "must produce a ranked candidate_pool"
    top = pool["ranked"][0]
    assert top["clickable_point"]                       # point survives ranking
    assert "熱血" in top["name"]                         # relevance ranked it on top


def test_build_pool_honest_when_no_backend(monkeypatch):
    monkeypatch.setattr(wc, "_gather_links",
                        lambda h: {"available": False, "links": [], "reason": "no_accessibility_links"})
    pool = wc.build_pool("123", query="x")
    assert pool["available"] is False and pool["count"] == 0
    assert pool["candidates"] == []                     # never a mock pool


# --- backend honesty -----------------------------------------------------------
def test_msaa_and_keyboard_honest_without_handle():
    from app.browser import keyboard_focus_nav as kbd
    from app.browser import msaa_reader as msaa

    assert msaa.web_content_links("")["available"] is False
    assert kbd.collect_focusable_links("")["available"] is False


# --- provider-free local controller façade (full loop tested in
#     test_local_browser_controller.py; here we assert the façade delegates) -------
def test_play_from_current_results_delegates_to_controller(monkeypatch):
    from app.browser import local_controller
    from app.browser import local_media_controller as lmc

    monkeypatch.setattr(local_controller, "run",
                        lambda **k: {"success": True, "stage": "completed",
                                     "candidate_id": "wc2", "name": "歌二",
                                     "record": {"verification_evidence": ["sustained_frame_motion"],
                                                "local_action_count": 2, "candidate_source": "uia_document"}})
    out = lmc.play_from_current_results(handle="123", query="熱血")
    assert out["success"] is True and out["candidate_id"] == "wc2"
    assert out["searches"] == 0 and out["tabs_created"] == 0
    assert out["candidates_tried"] == 2


def test_play_media_tool_registered_but_not_exposed():
    from app.tools import registry

    registry.ensure_loaded()
    assert registry.get("browser_play_media") is not None      # wired + executable
    assert "browser_play_media" not in registry.exposed_tool_names()  # staged
