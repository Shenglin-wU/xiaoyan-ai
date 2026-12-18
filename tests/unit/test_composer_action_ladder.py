"""通用 Web Agent §四: the composer action ladder actually reaches the editor by trying
bounds → visual → keyboard (→ scroll), verifying after each, and emits the §4.1
per-attempt trace. It never gives up to "you click it" while a method remains; bounded
by max_ladder_attempts. Site-agnostic; ops injected."""

from __future__ import annotations

from app.browser import composer_action_ladder as cal
from app.browser import site_profiles as sp


def _editable():
    return {"candidate_id": "box", "semantic_type": "editable_area", "label": "",
            "clickable_point": [50, 60], "bounds": [40, 50, 60, 70]}


def _trigger():
    return {"candidate_id": "trig", "semantic_type": "composer_trigger",
            "label": "在想什麼？", "role": "button", "clickable_point": [10, 10],
            "bounds": [5, 5, 15, 15]}


def _obs(editable=None, trigger=None, dialog=False):
    classified = []
    if trigger:
        classified.append(trigger)
    if editable:
        classified.append(editable)
    return {"editable": editable, "trigger": trigger, "classified": classified,
            "composer_dialog_visible": dialog, "commit_visible": False}


class Ops:
    def __init__(self, observations, vision=None, top_available=True):
        self.observations = list(observations)
        self.vision_result = vision
        self.clicks = []
        self.keys = []
        self.topped = False
        self.top_available = top_available
        if not top_available:
            self.top = None

    def observe(self):
        return self.observations.pop(0) if len(self.observations) > 1 else self.observations[0]

    def click(self, point):
        self.clicks.append(list(point))

    def dom_click(self, candidate):
        self.clicks.append(["dom", candidate.get("candidate_id")])
        return {"success": True}

    def focus(self):
        pass

    def vision(self, goal):
        return self.vision_result or {"available": False, "targets": []}

    def key(self, k):
        self.keys.append(k)

    def top(self):
        if not self.top_available:
            raise AttributeError("top unavailable")
        self.topped = True

    def metrics(self):
        return {"device_pixel_ratio": 1.25, "browser_content_offset": {"x": 0, "y": 80}}


def test_already_open_records_trace():
    r = cal.locate(Ops([_obs(editable=_editable())]), sp.FACEBOOK)
    assert r["found"] and r["method"] == cal.ALREADY_OPEN
    assert r["ladder"][0]["click_method"] == cal.ALREADY_OPEN


def test_bounds_center_click_opens_and_traces():
    ops = Ops([_obs(trigger=_trigger()), _obs(editable=_editable(), dialog=True)])
    r = cal.locate(ops, sp.FACEBOOK)
    assert r["found"] and r["method"] == cal.BOUNDS_CENTER_CLICK
    assert ops.clicks == [[10, 10]]
    a = r["ladder"][-1]
    # §4.1 trace schema present
    for key in ("attempt_no", "candidate_text", "candidate_role", "candidate_semantic_type",
                "candidate_bounds", "click_method", "click_coordinates", "device_pixel_ratio",
                "browser_content_offset", "click_effect", "dialog_opened",
                "editable_area_found", "why_failed"):
        assert key in a, key
    assert a["click_method"] == cal.BOUNDS_CENTER_CLICK
    assert a["device_pixel_ratio"] == 1.25
    assert a["editable_area_found"] is True


def test_dialog_opened_without_exposed_textbox_uses_focused_editor_fallback():
    ops = Ops([_obs(trigger=_trigger()), _obs(editable=None, trigger=None, dialog=True)])
    r = cal.locate(ops, sp.FACEBOOK)
    assert r["found"] and r["method"] == cal.BOUNDS_CENTER_CLICK
    assert r["editable"]["candidate_id"] == "focused_dialog_editor"
    assert r["editable"]["source"] == "focused_dialog"
    assert r["ladder"][-1]["dialog_opened"] is True
    assert r["ladder"][-1]["editable_area_found"] is True


def test_dom_trigger_uses_dom_click_not_screen_coordinates():
    trig = {**_trigger(), "candidate_id": "dom:0:1", "source": "dom",
            "clickable_point": None, "bounds": [600, 80, 1100, 120]}
    ops = Ops([_obs(trigger=trig), _obs(editable=_editable(), dialog=True)])
    r = cal.locate(ops, sp.FACEBOOK)
    assert r["found"] and r["method"] == cal.DOM_CLICK
    assert ops.clicks == [["dom", "dom:0:1"]]
    assert r["ladder"][-1]["click_method"] == cal.DOM_CLICK
    assert r["ladder"][-1]["click_coordinates"] == {"x": 0, "y": 0}


def test_visual_fallback_when_no_uia_trigger():
    ops = Ops([_obs(), _obs(editable=_editable())],
              vision={"available": True, "targets": [{"label": "在想什麼？", "point": [33, 44]}]},
              top_available=False)
    r = cal.locate(ops, sp.FACEBOOK)
    assert r["found"] and r["method"] == cal.VISUAL_TEXT_CLICK
    assert [33, 44] in ops.clicks


def test_goes_to_top_before_fallbacks_when_trigger_offscreen():
    ops = Ops([_obs(), _obs(trigger=_trigger()), _obs(editable=_editable(), dialog=True)],
              vision={"available": False, "targets": []})
    r = cal.locate(ops, sp.FACEBOOK)
    assert ops.topped is True
    assert r["found"] and r["method"] == cal.BOUNDS_CENTER_CLICK
    assert r["ladder"][0]["click_method"] == cal.TOP_REOBSERVE
    assert ops.clicks == [[10, 10]]


def test_keyboard_ladder_last_resort():
    ops = Ops([_obs(), _obs(), _obs(editable=_editable())],
              vision={"available": False, "targets": []})
    r = cal.locate(ops, sp.FACEBOOK)
    assert r["found"] and r["method"] == cal.KEYBOARD_FOCUS
    assert "Tab" in ops.keys


def test_all_fail_partial_with_full_ladder_and_bounded():
    ops = Ops([_obs()], vision={"available": False, "targets": []})
    r = cal.locate(ops, sp.FACEBOOK)
    assert r["found"] is False
    assert r["attempts_count"] <= cal.MAX_LADDER_ATTEMPTS
    methods = [s["click_method"] for s in r["ladder"]]
    assert cal.KEYBOARD_FOCUS in methods          # ladder fully tried, not just candidates


def test_photo_viewer_is_not_esc_closed():
    # a photo viewer (no trigger) → Esc, then the editor appears.
    viewer = {"editable": None, "trigger": None, "classified": [],
              "composer_dialog_visible": False, "commit_visible": False,
              "photo_viewer": True}
    ops = Ops([viewer, _obs(editable=_editable())])
    r = cal.locate(ops, sp.FACEBOOK)
    assert "Escape" not in ops.keys
    assert r["found"] is False
    assert r["reason"] == "photo_or_reel_viewer_close_forbidden"
    assert r["ladder"][0]["click_method"] == cal.PHOTO_VIEWER_GUARD


def test_candidate_classification_in_result():
    ops = Ops([_obs(trigger=_trigger()), _obs(editable=_editable())])
    r = cal.locate(ops, sp.FACEBOOK)
    assert r["candidate_count"] >= 1
    assert any(c["semantic_type"] == "composer_trigger" for c in r["compose_trigger_candidates"])


def test_cancelled_ladder_performs_no_action():
    ops = Ops([_obs(trigger=_trigger())])
    r = cal.locate(ops, sp.FACEBOOK, is_cancelled=lambda: True)
    assert r["found"] is False
    assert r["reason"] == "task_cancelled"
    assert r["cancelled"] is True
    assert ops.clicks == []
    assert ops.keys == []
