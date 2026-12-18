"""The second acceptance round's covered option (2026-12-08), offline.

Round 2 (runtime/acceptance_round2_20261208/p1/record.json): 「西瓜」 [211,118,399,142] lay
under an 「廣告」 layer spread over its list (absolute, inset 0, over a list with a 1 px
border: [210,117,400,143]). The hit test's chain held a nameless node one pixel larger than
the option, `top_verdict` read 「a nameless node of the same box」 as the option, and UIA
Invoke pressed it. Now the option must BE in the chain (UIA identity), the first hit-test
answer is never used, the control must not move while it is looked at, and the tool layer
records what was sent - not what the page received.

Nothing here touches the real desktop: UIA is a fake.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from app.browser import windows_uia_bridge as bridge
from app.runtime import input_gate
from app.tools import browser as browser_tool

# Taken before conftest replaces them for every test (it makes the hit test answer 「not known」).
REAL_WHAT_IS_ON_TOP = bridge.what_is_on_top
REAL_CHECK_LIVE = bridge.interaction_check_live

OPTION = [211, 118, 399, 142]          # 西瓜, as read in round 2
COVER = [210, 117, 400, 143]           # the 「廣告」 layer over its list
COVER_TEXT = [287, 122, 323, 138]      # the word 廣告 in the middle of the layer


class Node:
    def __init__(self, name, bounds, rid, role="", parent=None):
        self.CurrentName = name
        self._b = bounds
        self._rid = rid
        self.CurrentLocalizedControlType = role
        self.parent = parent
        self.CurrentIsEnabled = True
        self.CurrentIsOffscreen = False

    @property
    def CurrentBoundingRectangle(self):  # noqa: N802
        if self._b is None:
            raise RuntimeError("gone")
        left, top, right, bottom = self._b
        return SimpleNamespace(left=left, top=top, right=right, bottom=bottom)

    def GetRuntimeId(self):  # noqa: N802
        return list(self._rid)


class FakeUIA:
    """ElementFromPoint answers from `answers` (one per ask, the last repeated)."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.asked = 0
        self.ControlViewWalker = SimpleNamespace(GetParentElement=lambda n: n.parent)

    def ElementFromPoint(self, pt):  # noqa: N802
        a = self.answers[min(self.asked, len(self.answers) - 1)]
        self.asked += 1
        return a

    def ElementFromHandle(self, h):  # noqa: N802
        return object()


def _page():
    doc = Node("點擊驗收測試頁", [0, 0, 1900, 1000], (42, 1), "文件")
    wrap = Node("", COVER, (42, 2), "群組", doc)
    ul = Node("被蓋住的清單", COVER, (42, 3), "清單", wrap)
    option = Node("西瓜", OPTION, (42, 4), "清單項目", ul)
    option_text = Node("西瓜", [215, 121, 245, 139], (42, 5), "文字", option)
    cover = Node("", COVER, (42, 6), "群組", wrap)            # a div with no role
    cover_text = Node("廣告", COVER_TEXT, (42, 7), "文字", cover)
    return SimpleNamespace(doc=doc, wrap=wrap, ul=ul, option=option, option_text=option_text,
                           cover=cover, cover_text=cover_text)


@pytest.fixture
def uia(monkeypatch):
    from app.desktop import input_controller

    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(input_controller, "window_at", lambda x, y: 777)
    holder = {}

    def use(answers):
        fake = FakeUIA(answers)
        holder["uia"] = fake
        monkeypatch.setattr(bridge, "_uia", lambda: fake)
        return fake
    return use


# ── 1. the round-2 miss, and why ──────────────────────────────────────────────────
def test_the_round_two_chain_read_as_clear_by_box_and_is_covered_now():
    """The chain at the option's middle in round 2's layout: the word 廣告, the nameless
    layer (one pixel larger than the option), the list's box, the page."""
    p = _page()
    chain = [{"name": n.CurrentName, "bounds": n._b} for n in (p.cover_text, p.cover, p.wrap, p.doc)]
    assert bridge._same_box(COVER, OPTION)                   # why the old rule took it
    v = bridge.top_verdict(OPTION, "西瓜", chain)
    assert v["state"] == "covered" and v["by"]["name"] == "廣告"
    # The control itself in the chain is still clear.
    mine = [{"name": n.CurrentName, "bounds": n._b} for n in (p.option_text, p.option, p.ul)]
    assert bridge.top_verdict(OPTION, "西瓜", mine)["state"] == "clear"


def test_identity_decides_when_it_is_known():
    p = _page()
    over = [{"name": "", "bounds": COVER, "is_target": False}, {"name": "西瓜", "bounds": OPTION, "is_target": False}]
    # Same box AND same name, but not the control itself (a twin drawn over it): covered.
    assert bridge.top_verdict(OPTION, "西瓜", over)["state"] == "covered"
    on = [{"name": "西瓜", "bounds": p.option_text._b, "is_target": False},
          {"name": "西瓜", "bounds": OPTION, "is_target": True}]
    assert bridge.top_verdict(OPTION, "西瓜", on)["state"] == "clear"


def test_a_nameless_control_with_no_identity_cannot_be_confirmed():
    v = bridge.top_verdict(OPTION, "", [{"name": "", "bounds": OPTION}])
    assert v == {"state": "unknown", "reason": "no_identity_to_confirm"}


# ── 2. covered by a layer with a role, and by one with none ────────────────────────
@pytest.mark.parametrize("hit", ["cover_text", "cover"])
def test_an_option_under_a_layer_with_no_role_is_covered(uia, hit):
    p = _page()
    uia([getattr(p, hit)])
    top = REAL_WHAT_IS_ON_TOP(777, OPTION, "西瓜", element=p.option)
    assert top["state"] == "covered" and top["identity"] == "runtime_id"


def test_an_option_under_a_dialog_like_layer_with_a_role_is_covered(uia):
    p = _page()
    banner = Node("訂閱通知", COVER, (42, 9), "對話方塊", p.doc)
    uia([Node("立即訂閱", [280, 120, 330, 140], (42, 10), "按鈕", banner)])
    top = REAL_WHAT_IS_ON_TOP(777, OPTION, "西瓜", element=p.option)
    assert top["state"] == "covered" and top["by"]["name"] == "立即訂閱"


def test_a_layer_the_tree_ignores_hits_its_ancestor_not_the_option(uia):
    """A layer Chrome leaves out of the tree answers with its nearest exposed ancestor -
    the box around the list, never the option beside it."""
    p = _page()
    uia([p.wrap])
    assert REAL_WHAT_IS_ON_TOP(777, OPTION, "西瓜", element=p.option)["state"] == "covered"


# ── 1/8. an uncovered option, anywhere on any screen ───────────────────────────────
@pytest.mark.parametrize("dx,dy", [(0, 0), (-1920, 0), (640, 300)])
def test_an_uncovered_option_is_clear_wherever_it_is(uia, dx, dy):
    """No fixed point: the place asked is the control's own middle, on a left monitor
    (negative x) or anywhere else."""
    box = [OPTION[0] + dx, OPTION[1] + dy, OPTION[2] + dx, OPTION[3] + dy]
    ul = Node("被蓋住的清單", None, (1, 3), "清單")
    option = Node("西瓜", box, (1, 4), "清單項目", ul)
    text = Node("西瓜", [box[0] + 4, box[1] + 3, box[0] + 34, box[3] - 3], (1, 5), "文字", option)
    fake = uia([text])
    top = REAL_WHAT_IS_ON_TOP(777, box, "西瓜", element=option)
    assert top["state"] == "clear"
    assert top["point"] == [(box[0] + box[2]) // 2, (box[1] + box[3]) // 2]
    assert fake.asked == 3                                   # the first answer is never used


# ── 3. the cached first answer is not evidence ─────────────────────────────────────
def test_a_cached_first_answer_naming_the_option_is_not_used(uia):
    """Chrome's first answer can be the option itself (blind to what is drawn over it);
    the exact answer that follows is the layer."""
    p = _page()
    uia([p.option, p.cover_text, p.cover_text])
    assert REAL_WHAT_IS_ON_TOP(777, OPTION, "西瓜", element=p.option)["state"] == "covered"


def test_two_equal_answers_including_the_first_do_not_count():
    assert bridge.settled_answer([("a",), ("a",)]) is None
    assert bridge.settled_answer([("a",), ("a",), ("a",)]) == 2
    assert bridge.settled_answer([("a",), ("b",), ("a",), ("a",)]) == 3
    assert bridge.settled_answer([("a",), (), ()]) is None


def test_answers_that_never_settle_are_a_refusal(uia):
    p = _page()
    uia([p.option, p.cover_text, p.option, p.cover_text, p.option, p.cover_text])
    top = REAL_WHAT_IS_ON_TOP(777, OPTION, "西瓜", element=p.option)
    assert top["state"] == "unknown" and top["reason"] == "hit_test_unsettled"
    v = bridge.interaction_verdict(enabled=True, offscreen=False, bounds=OPTION, blocking_dialog=None, on_top=top)
    assert v == {"ok": False, "reason": "visibility_uncertain", "on_top": top}


# ── 3. moved, renamed, gone ────────────────────────────────────────────────────────
def test_a_control_that_moves_while_it_is_looked_at_is_refused():
    v = bridge.interaction_verdict(enabled=True, offscreen=False, bounds=OPTION, blocking_dialog=None,
                                   on_top={"state": "clear"}, bounds_after=[211, 160, 399, 184])
    assert v == {"ok": False, "reason": "target_moving"}
    gone = bridge.interaction_verdict(enabled=True, offscreen=False, bounds=OPTION, blocking_dialog=None,
                                      on_top={"state": "clear"}, bounds_after=None)
    assert gone == {"ok": False, "reason": "target_gone"}
    still = bridge.interaction_verdict(enabled=True, offscreen=False, bounds=OPTION, blocking_dialog=None,
                                       on_top={"state": "clear"}, bounds_after=[212, 118, 400, 142])
    assert still["ok"]


def test_the_live_check_reads_the_box_again_after_the_hit_test(uia, monkeypatch):
    p = _page()
    text = p.option_text
    uia([text])
    monkeypatch.setattr(bridge, "_open_dialogs", lambda iuia, root: [])
    real_hit = REAL_WHAT_IS_ON_TOP

    def hit_then_move(*a, **k):
        out = real_hit(*a, **k)
        p.option._b = [211, 170, 399, 194]                  # the list scrolled meanwhile
        return out
    monkeypatch.setattr(bridge, "what_is_on_top", hit_then_move)
    v = REAL_CHECK_LIVE(bridge._uia(), p.option, 777, "西瓜")
    assert v == {"ok": False, "reason": "target_moving"}


def test_the_live_check_refuses_the_covered_option(uia, monkeypatch):
    p = _page()
    uia([p.cover_text])
    monkeypatch.setattr(bridge, "_open_dialogs", lambda iuia, root: [])
    monkeypatch.setattr(bridge, "what_is_on_top", REAL_WHAT_IS_ON_TOP)
    v = REAL_CHECK_LIVE(bridge._uia(), p.option, 777, "西瓜")
    assert v["ok"] is False and v["reason"] == "target_covered"
    assert v["on_top"]["by"]["name"] == "廣告"


def test_a_renamed_control_is_not_confirmed_by_box_and_old_name():
    """A read whose name no longer matches (renamed after the read), with no identity:
    the control at that box now carries another name - not confirmed."""
    chain = [{"name": "芒果（已下架）", "bounds": OPTION}]
    assert bridge.top_verdict(OPTION, "芒果", chain)["state"] == "covered"


# ── 5/6/7 recorded from what was SENT ──────────────────────────────────────────────
def test_the_gate_counts_what_went_out_armed_or_not():
    before = input_gate.counts()
    input_gate.dispatch("uia_invoke", "test", lambda: None)
    input_gate.dispatch("mouse_button", "test", lambda: None)
    input_gate.dispatch("mouse_button", "test", lambda: None)
    assert input_gate.sent_between(before, input_gate.counts()) == {"mouse_button": 2, "uia_invoke": 1}


def test_an_invoke_that_changed_the_page_is_recorded_as_such():
    rec = browser_tool.press_record({"success": True, "page_changed": True},
                                    {"path": "uia_invoke", "state": "confirmed_success", "confirmed": True},
                                    {"uia_invoke": 1})
    assert rec["uia_invokes_sent"] == 1 and rec["mouse_clicks_sent"] == 0
    assert rec["invoke"] == "changed_the_page" and rec["changed_by"] == "uia_invoke"


def test_an_invoke_taken_without_effect_then_one_real_click():
    rec = browser_tool.press_record({"success": True, "page_changed": True},
                                    {"path": "mouse_after_invoke", "state": "state_changed_unconfirmed"},
                                    {"uia_invoke": 1, "mouse_button": 1})
    assert rec["invoke"] == "taken_no_change" and rec["changed_by"] == "mouse_click"
    assert rec["uia_invokes_sent"] == 1 and rec["mouse_clicks_sent"] == 1


def test_an_invoke_without_effect_and_no_second_way_says_so():
    rec = browser_tool.press_record({"success": True, "page_changed": False},
                                    {"path": "uia_invoke", "state": "input_sent_no_change"}, {"uia_invoke": 1})
    assert rec["invoke"] == "taken_no_change" and rec["changed_by"] is None
    assert rec["mouse_clicks_sent"] == 0


def test_a_refused_press_sends_nothing_and_says_why():
    rec = browser_tool.press_record({"success": False, "reason": "target_covered"}, {}, {})
    assert rec == {"uia_invokes_sent": 0, "mouse_clicks_sent": 0, "other_inputs_sent": {},
                   "changed_by": None, "refused": "target_covered"}


def test_the_click_tool_reports_what_was_sent(monkeypatch):
    def execute(action, payload, timeout=0):
        input_gate.dispatch("uia_invoke", "test", lambda: None)
        return {"success": True, "page_changed": True,
                "outcome": {"path": "uia_invoke", "state": "confirmed_success", "confirmed": True,
                            "dispatched": True}, "verified": True}
    monkeypatch.setattr(browser_tool.runtime_router, "execute", execute)
    r = browser_tool._click({"target_ref": "x"})
    assert r.data["press_record"]["uia_invokes_sent"] == 1
    assert r.data["press_record"]["changed_by"] == "uia_invoke"


def test_the_click_tool_reports_a_refusal_with_its_reason(monkeypatch):
    monkeypatch.setattr(browser_tool.runtime_router, "execute", lambda *a, **k: {
        "success": False, "error_type": "target_not_reachable", "reason": "target_covered",
        "on_top": {"state": "covered", "by": {"name": "廣告", "role": "文字"}}})
    r = browser_tool._click({"target_ref": "x"})
    assert not r.success
    assert r.data["reason"] == "target_covered" and r.data["on_top"]["by_name"] == "廣告"
    assert r.data["press_record"]["uia_invokes_sent"] == 0
    assert r.data["press_record"]["mouse_clicks_sent"] == 0
