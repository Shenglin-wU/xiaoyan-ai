"""The read-only covered-option probe (2026-12-08), offline: what it judges, how it maps the
page's own layout onto the screen, and the arithmetic behind round 2's and round 3's boxes.
Nothing here opens a browser."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.acceptance import covered_option_probe as probe  # noqa: E402
from scripts.acceptance import p1_checked_click_live as p1  # noqa: E402


def _ask(rid, name="x"):
    return {"chain": [{"rid": rid, "name": name}]}


def _look(state, rid="R1", found=True, asks=None, cover_shown=True, check_ok=False, by=None):
    return {"found": found, "rid": rid, "cover_shown": cover_shown,
            "what_is_on_top": {"state": state, **({"by": by} if by else {})},
            "interaction_check": {"ok": check_ok}, "asks": asks or [_ask("C1"), _ask("C1"), _ask("C1")]}


def _rec(**over):
    rec = {"readable": {"all_found": True, "first_attempt_missed": True},
           "without_cover": {"西瓜": _look("clear", asks=[_ask("R1")] * 3), "蘋果": _look("clear", "A1")},
           "with_cover": {"西瓜": _look("covered", by={"name": "廣告"},
                                      asks=[_ask("R1"), _ask("C1"), _ask("C1"), _ask("C1")]),
                         "蘋果": _look("clear", "A1")},
           "cover_rids": ["C1", "C0"],
           "coordinates": {"page_vs_screen": {"西瓜": {"error_px": 0}, "蘋果": {"error_px": 1}}}}
    rec.update(over)
    return rec


def test_a_run_that_saw_the_cover_passes():
    v = probe.judge(_rec())
    assert v["page_readable"] == "pass" and v["first_contact_missed_targets"] is True
    assert v["before_cover_clear"] == "pass" and v["covered_detected"] == "pass"
    assert v["same_identity_across_cover"] is True and v["uncovered_still_clear"] == "pass"
    assert v["cover_in_hit_chain"] is True and v["first_answer_differed"] is True
    assert v["page_layout_maps_onto_screen"] == "pass" and v["interaction_check_refused"] is True


def test_the_round3_run_is_not_measured_not_passed():
    """What the first probe produced: 西瓜 never found."""
    rec = {"readable": {"all_found": False, "first_attempt_missed": True}, "stopped": "targets_never_found"}
    v = probe.judge(rec)
    assert v["page_readable"] == "not_measured:targets_never_found"
    assert v["covered_detected"].startswith("not_measured")
    assert v["before_cover_clear"].startswith("not_measured")


def test_a_cover_read_as_clear_is_a_failure():
    rec = _rec()
    rec["with_cover"]["西瓜"] = _look("clear", asks=[_ask("R1")] * 4)
    v = probe.judge(rec)
    assert v["covered_detected"] == "fail:clear"
    assert v["cover_in_hit_chain"] is False


def test_not_knowing_is_a_refusal_reported_as_such():
    rec = _rec()
    rec["with_cover"]["西瓜"] = _look("unknown")
    assert probe.judge(rec)["covered_detected"] == "refused_not_known"


def test_a_cover_that_never_showed_proves_nothing():
    rec = _rec()
    rec["with_cover"]["西瓜"]["cover_shown"] = False
    assert probe.judge(rec)["covered_detected"] == "not_measured:cover_not_shown"


def test_a_cover_missing_from_the_tree_is_said():
    assert probe.judge(_rec(cover_rids=[]))["cover_in_hit_chain"] == "not_measured:cover_not_in_tree"


def test_the_page_layout_mapped_onto_the_screen():
    # The page document at screen (38,117), 蘋果 at CSS (7,55)-(195,79), devicePixelRatio 1:
    # exactly the box accessibility gave in round 3.
    assert probe.predicted_screen_box([38, 117, 1882, 1012], [7, 55, 195, 79], 1.0) == [45, 172, 233, 196]
    # At 1.5 the CSS box is scaled before it is placed.
    assert probe.predicted_screen_box([0, 0, 10, 10], [10, 20, 30, 40], 1.5) == [15, 30, 45, 60]
    assert probe.predicted_screen_box(None, [1, 2, 3, 4], 1.0) is None
    assert probe.box_error([45, 172, 233, 196], [45, 172, 233, 199]) == 3
    v = probe.judge(_rec(coordinates={"page_vs_screen": {"x": {"error_px": 9}}}))
    assert v["page_layout_maps_onto_screen"] == "fail:max_9px"


def test_the_38_and_30_pixels_are_one_window_in_two_places():
    """Round 2's 蘋果 [7,142,195,166] and round 3's [45,172,233,196] are both screen pixels.
    Round 3 left its window at (30,30): page document at (38,117). Round 2's harness worked
    through the runtime, which maximizes the window it works in (_maximize_normal_window):
    a maximized window's client area starts at (0,0), so the page document sits at (0,87) -
    the same 87 px of tab strip and toolbar, and no 8 px frame at the side."""
    css = [7, 55, 195, 79]
    assert probe.predicted_screen_box([38, 117, 0, 0], css, 1.0) == [45, 172, 233, 196]   # round 3
    assert probe.predicted_screen_box([0, 87, 0, 0], css, 1.0) == [7, 142, 195, 166]      # round 2
    # 38 = the window's 30 px from the screen's edge + Chrome's 8 px side frame; 30 = 30 px down.


def test_first_answer_differs():
    assert probe.first_answer_differs([_ask("A"), _ask("B"), _ask("B")]) is True
    assert probe.first_answer_differs([_ask("B"), _ask("B"), _ask("B")]) is False
    assert probe.first_answer_differs([_ask("A"), _ask("B")]) is False      # too few to say


def test_a_probe_folder_with_a_result_is_never_run_into_again(tmp_path):
    (tmp_path / "probe_1_0.json").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit):
        probe.refuse_used_folder(tmp_path)
    probe.refuse_used_folder(tmp_path / "new")          # an empty folder is fine


def test_the_page_can_hold_the_cover_back_and_reports_its_own_layout():
    """Phase 1 never sets `cover`, so for it the cover is always there, as before."""
    assert "document.getElementById('cover').hidden = S.cover === false;" in p1.PAGE
    assert "'/geom?epoch='" in p1.PAGE and "devicePixelRatio" in p1.PAGE
    assert p1.Page.__init__.__code__.co_names  # the page server keeps what /geom sent
    import inspect

    assert '"/geom"' in inspect.getsource(p1.Page)
