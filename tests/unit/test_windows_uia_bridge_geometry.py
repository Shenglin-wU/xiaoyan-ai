from __future__ import annotations

from app.browser import windows_uia_bridge as bridge


def test_visible_intersection_clips_partially_visible_element():
    assert bridge._visible_intersection(
        [100, 900, 500, 1300], [0, 0, 1920, 1048]
    ) == [100, 900, 500, 1048]


def test_visible_intersection_rejects_element_below_window():
    assert bridge._visible_intersection(
        [100, 1500, 500, 1600], [0, 0, 1920, 1048]
    ) is None


def test_clipped_click_point_stays_inside_visible_window():
    clipped = bridge._visible_intersection(
        [-200, -100, 200, 100], [0, 0, 1920, 1048]
    )

    assert clipped == [0, 0, 200, 100]
    assert bridge.clickable_point(clipped) == [100, 50]
