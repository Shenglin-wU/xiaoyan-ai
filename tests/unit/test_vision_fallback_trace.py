"""通用 Web Agent §五: when UIA misses the trigger and vision is unavailable, the ladder
records a visual attempt with a reason (no fabricated target); when vision IS available
it coordinate-clicks the located text. Ops injected."""

from __future__ import annotations

from app.browser import composer_action_ladder as cal
from app.browser import site_profiles as sp


def _editable():
    return {"candidate_id": "box", "semantic_type": "editable_area", "label": "",
            "clickable_point": [50, 60], "bounds": [40, 50, 60, 70]}


def _obs(editable=None):
    cls = [editable] if editable else []
    return {"editable": editable, "trigger": None, "classified": cls,
            "composer_dialog_visible": editable is not None, "commit_visible": False}


class Ops:
    def __init__(self, observations, vision):
        self.observations = list(observations)
        self._vision = vision
        self.clicks = []
        self.keys = []

    def observe(self):
        return self.observations.pop(0) if len(self.observations) > 1 else self.observations[0]

    def vision(self, goal):
        return self._vision

    def click(self, p):
        self.clicks.append(list(p))

    def focus(self):
        pass

    def key(self, k):
        self.keys.append(k)


def test_vision_unavailable_records_no_target_and_continues():
    ops = Ops([_obs(), _obs(), _obs()], vision={"available": False, "targets": []})
    r = cal.locate(ops, sp.FACEBOOK)
    methods = [a["click_method"] for a in r["ladder"]]
    assert cal.VISUAL_TEXT_CLICK in methods            # a visual attempt was recorded
    assert ops.clicks == []                            # no fabricated click
    assert r["found"] is False                         # fell through honestly


def test_vision_available_clicks_located_text():
    ops = Ops([_obs(), _obs(editable=_editable())],
              vision={"available": True, "targets": [{"label": "建立貼文", "point": [120, 240]}]})
    r = cal.locate(ops, sp.FACEBOOK)
    assert r["found"] and r["method"] == cal.VISUAL_TEXT_CLICK
    assert ops.clicks == [[120, 240]]                  # clicked the located coordinates
