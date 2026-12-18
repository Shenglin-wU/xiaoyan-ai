"""通用 Web Agent §四: the ladder calls invoke (or records invoke_unavailable), and the
keyboard stage presses Space to activate (not only Tab). Ops injected."""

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


def _obs(editable=None, trigger=None):
    cls = []
    if trigger:
        cls.append(trigger)
    if editable:
        cls.append(editable)
    return {"editable": editable, "trigger": trigger, "classified": cls,
            "composer_dialog_visible": editable is not None, "commit_visible": False}


class Ops:
    def __init__(self, observations, invoke_result=None):
        self.observations = list(observations)
        self.invoke_result = invoke_result
        self.invoked = []
        self.keys = []
        self.clicks = []

    def observe(self):
        return self.observations.pop(0) if len(self.observations) > 1 else self.observations[0]

    def invoke(self, cand):
        self.invoked.append(cand.get("candidate_id"))
        return self.invoke_result if self.invoke_result is not None else {"available": False, "ok": False}

    def click(self, p):
        self.clicks.append(list(p))

    def focus(self):
        pass

    def key(self, k):
        self.keys.append(k)


def test_invoke_is_called_and_recorded_unavailable():
    # trigger present; invoke unavailable → recorded; then bounds click opens editor.
    ops = Ops([_obs(trigger=_trigger()), _obs(trigger=_trigger()), _obs(editable=_editable())])
    r = cal.locate(ops, sp.FACEBOOK)
    assert ops.invoked == ["trig"]                      # invoke WAS attempted
    invoke_attempt = next(a for a in r["ladder"] if a["click_method"] == cal.UIA_INVOKE)
    assert invoke_attempt["why_failed"] == "invoke_unavailable"
    assert r["found"] and r["method"] == cal.BOUNDS_CENTER_CLICK


def test_invoke_success_opens_editor():
    ops = Ops([_obs(trigger=_trigger()), _obs(editable=_editable())],
              invoke_result={"available": True, "ok": True})
    r = cal.locate(ops, sp.FACEBOOK)
    assert r["found"] and r["method"] == cal.UIA_INVOKE


def test_keyboard_stage_presses_space():
    # no trigger, no visual → keyboard stage; Space activates a focused trigger.
    ops = Ops([_obs(), _obs(), _obs(editable=_editable())])
    ops.vision = lambda goal: {"available": False, "targets": []}
    r = cal.locate(ops, sp.FACEBOOK)
    assert "Tab" in ops.keys and "Space" in ops.keys     # not only Tab
    assert r["found"] and r["method"] == cal.KEYBOARD_FOCUS
