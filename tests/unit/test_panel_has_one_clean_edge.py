"""「邊框有些地方有線，有些地方沒線」: the panel's 1px outline was cut by its
rounded window region at the corners and kept along the edges. The outline is gone;
a layered window under the panel paints a soft shadow and smooth corners.
"""
from __future__ import annotations

import pathlib

from app.orb import panel_shadow

SOURCE = pathlib.Path("app/orb/app.py").read_text(encoding="utf-8")


def test_the_panel_draws_no_outline():
    assert "self.config(bg=P_BG, highlightthickness=1" not in SOURCE
    assert "panel_shadow.PanelShadow(self" in SOURCE


def test_the_region_cuts_outside_the_smooth_corner():
    # CreateRoundRectRgn takes a diameter; the panel's stair-stepped corner must lie
    # inside the anti-aliased body painted underneath, or the jaggies show.
    assert panel_shadow.REGION_DIAMETER / 2 > panel_shadow.BODY_RADIUS
    assert "_round_corners(self, 20)" not in SOURCE


def test_shadow_image_is_panel_plus_margin_with_an_opaque_body():
    img = panel_shadow.render(120, 80)
    m = panel_shadow.MARGIN
    assert img.size == (120 + 2 * m, 80 + 2 * m)
    assert img.getpixel((m + 60, m + 40))[3] == 255, "body centre is opaque"
    assert img.getpixel((0, 0))[3] == 0, "far corner is clear"
    below = img.getpixel((m + 60, m + 80 + 4))[3]
    assert 0 < below < 255, "a soft shadow under the panel"


def test_corners_are_anti_aliased():
    mask = panel_shadow.body_mask(60, 40, radius=14)
    assert mask.getpixel((0, 0)) == 0
    assert mask.getpixel((30, 20)) == 255
    edge = {mask.getpixel((x, 3)) for x in range(0, 14)}
    assert any(0 < v < 255 for v in edge), "partial alpha along the curve"


def test_every_bubble_has_a_tucked_corner_on_its_speakers_side():
    from app.orb import app as orb

    right = orb._bubble_pts(0, 0, 100, 50, 15, "e")
    left = orb._bubble_pts(0, 0, 100, 50, 15, "w")
    # index 9 = y of (x2, y2 - br); index 19 = y of (x1, y2 - bl)
    assert right[9] == 50 - 4 and left[9] == 50 - 15
    assert left[19] == 50 - 4 and right[19] == 50 - 15


def test_the_panel_still_knows_its_size():
    # The header rewrite dropped `self.W, self.H = 350, 520`; every click on the
    # orb then failed with 'ChatPanel' object has no attribute 'W'.
    init = SOURCE[SOURCE.index("class ChatPanel(tk.Toplevel):"):]
    init = init[:init.index("    def _draw_field(self):")]
    assert "self.W, self.H = 350, 520" in init
