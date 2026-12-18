"""A press is confirmed only by evidence that belongs to the pressed target (2026-11-30, v4).

Pure page views (role / name / bounds / runtime_id) stand for what UIA reads before and after a
press; the press itself is a stand-in. Expected words in an unrelated notification, in another
record's row, in a clock or inside a failure message never prove success; a success taken back a
moment later is a failure; a result that shows late is waited for by reading only.
"""

from __future__ import annotations

import pytest

from app.browser import action_outcome as ao
from app.browser import existing_browser_executor as ebx
from app.browser import press_attribution as pa
from app.browser import runtime_router as rr
from app.browser import windows_uia_bridge as bridge

# A record list: two rows with a 「儲存」 button each, a page status line, a clock.
SAVE_1 = {"role": "button", "name": "儲存", "bounds": [400, 100, 460, 130], "runtime_id": "s1"}
SAVE_2 = {"role": "button", "name": "儲存", "bounds": [400, 200, 460, 230], "runtime_id": "s2"}
NAME_1 = {"role": "text", "name": "王小明", "bounds": [10, 100, 90, 130], "runtime_id": "n1"}
NAME_2 = {"role": "text", "name": "李大華", "bounds": [10, 200, 90, 230], "runtime_id": "n2"}
STATUS = {"role": "text", "name": "就緒", "bounds": [10, 400, 300, 420], "runtime_id": "st"}
CLOCK = {"role": "text", "name": "14:05:01", "bounds": [600, 10, 700, 30], "runtime_id": "ck"}
PAGE = [SAVE_1, NAME_1, SAVE_2, NAME_2, STATUS, CLOCK]


def _with(view, *changes, drop=()):
    out = [dict(e) for e in view if e["runtime_id"] not in drop]
    for c in changes:
        for e in out:
            if e["runtime_id"] == c.get("runtime_id"):
                e.update(c)
                break
        else:
            out.append(dict(c))
    return out


def _decide(after, expect="已儲存", before=PAGE, volatile=()):
    ch = pa.changes(before, after, target=SAVE_1, volatile=volatile)
    ev = {**pa.evidence(ch, expect, target_role="button"), "views_available": True}
    return rr.click_outcome(changed=True, cursor_in=False, added=[], expect_text=expect, attribution=ev)


def test_the_status_line_changing_for_the_press_confirms_it():
    assert _decide(_with(PAGE, {"runtime_id": "st", "name": "王小明 已儲存"}))["state"] == ao.CONFIRMED_SUCCESS


def test_a_result_in_the_target_row_confirms_it():
    row = {"role": "text", "name": "已儲存", "bounds": [470, 105, 540, 125], "runtime_id": "ok1"}
    assert _decide(_with(PAGE, row))["state"] == ao.CONFIRMED_SUCCESS


def test_a_notification_that_pops_up_elsewhere_is_not_proof():
    toast = {"role": "text", "name": "已儲存", "bounds": [800, 600, 990, 640], "runtime_id": "toast"}
    out = _decide(_with(PAGE, toast))
    assert out["state"] == ao.STATE_CHANGED and out["why"] == "expected_text_not_attributable"


def test_another_records_row_is_not_proof():
    other = {"role": "text", "name": "已儲存", "bounds": [470, 205, 540, 225], "runtime_id": "ok2"}
    out = _decide(_with(PAGE, other))
    assert out["state"] != ao.CONFIRMED_SUCCESS and out["why"] == "expected_text_not_attributable"


def test_a_clock_updating_is_not_a_change_the_press_made():
    out = _decide(_with(PAGE, {"runtime_id": "ck", "name": "14:05:04"}), expect="")
    assert out["state"] == ao.INPUT_SENT_NO_CHANGE and out["why"] == "only_volatile_regions_changed"


def test_what_changed_by_itself_before_the_press_is_ignored():
    ticker = {"role": "text", "name": "今日公告：系統維護", "bounds": [10, 450, 300, 470], "runtime_id": "tk"}
    first, second = PAGE + [ticker], PAGE + [{**ticker, "name": "今日公告：新功能上線"}]
    vol = pa.volatile_boxes(first, second)
    after = second[:-1] + [{**ticker, "name": "今日公告：已儲存所有變更"}]
    out = _decide(after, before=second, volatile=vol)
    assert out["state"] == ao.INPUT_SENT_NO_CHANGE                    # the ticker is not the press's result


def test_the_expected_words_inside_a_failure_message_are_a_failure():
    out = _decide(_with(PAGE, {"runtime_id": "st", "name": "無法儲存：已儲存的版本被鎖定"}), expect="已儲存")
    assert out["state"] == ao.CONFIRMED_FAILED and out["why"] == "expected_text_inside_failure_message"


def test_a_failure_elsewhere_makes_a_success_uncertain():
    toast = {"role": "text", "name": "同步失敗", "bounds": [800, 600, 990, 640], "runtime_id": "toast"}
    out = _decide(_with(PAGE, {"runtime_id": "st", "name": "王小明 已儲存"}, toast))
    assert out["state"] == ao.UNCERTAIN and out["why"] == "failure_shown_elsewhere"


def test_the_target_disappearing_is_a_change_not_a_success():
    out = _decide(_with(PAGE, drop=("s1",)))
    assert out["state"] == ao.STATE_CHANGED and out["change_scope"] == "target"


def test_another_record_changing_only_is_a_change_elsewhere():
    out = _decide(_with(PAGE, {"runtime_id": "n2", "name": "李大華（已修改）"}), expect="")
    assert out["state"] == ao.STATE_CHANGED and out["change_scope"] == "page"


def test_a_link_is_confirmed_by_the_title_it_brings():
    ch = {"changed": [], "gone": [], "target_gone": False}
    ev = {**pa.evidence(ch, "首頁 - 維基百科", title_before="貓", title_after="首頁 - 維基百科", target_role="link"),
          "views_available": False}
    assert rr.click_outcome(changed=True, cursor_in=False, added=None, expect_text="首頁 - 維基百科",
                            attribution=ev)["state"] == ao.CONFIRMED_SUCCESS
    ev_button = pa.evidence(ch, "首頁", title_before="貓", title_after="首頁", target_role="button")
    assert not ev_button["matches"]                                   # a title is not a button's result


# ---- through the press: waiting reads only, a delayed rejection is a failure ----------------
@pytest.fixture
def press(monkeypatch):
    views: list = []
    pressed = []
    # The names the change-polling loop reads: the page before the press, then changed.
    names = {"n": 0}

    def page_names(h):
        names["n"] += 1
        return frozenset() if names["n"] == 1 else frozenset({("text", "狀態已變", 1)})

    monkeypatch.setattr(rr, "_page_names", page_names)
    monkeypatch.setattr(rr, "_page_view", lambda h: views.pop(0) if len(views) > 1 else views[0])
    monkeypatch.setattr(bridge, "invoke_page_element", lambda *a, **k: pressed.append(1) or {"success": True})
    monkeypatch.setattr(rr, "_action_gate_error", lambda *a, **k: None)
    monkeypatch.setattr(ebx, "focus", lambda h: {"foreground": True})
    monkeypatch.setattr(ebx, "verify_foreground", lambda h: {"window_title": "記錄"})
    clock = {"t": 0.0}
    monkeypatch.setattr(rr.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(rr.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + float(s)))
    monkeypatch.setattr(rr, "EXPECT_WAIT_S", 4.0)
    monkeypatch.setattr(rr, "SETTLE_AFTER_MATCH_S", 0.8)
    monkeypatch.setattr(rr, "BASELINE_GAP_S", 0.3)
    cand = {**SAVE_1, "source": "uia", "ref": "page:0:3#1", "clickable_point": [430, 115]}

    def run(sequence, expect="王小明 已儲存"):
        views[:] = list(sequence)
        return rr._click_accessibility_candidate("900", cand, {"target_ref": "page:0:3#1", "expect_text": expect})

    run.pressed = pressed
    return run


def test_a_result_that_shows_late_is_waited_for_without_pressing_again(press):
    saving = _with(PAGE, {"runtime_id": "st", "name": "儲存中…"})
    done = _with(PAGE, {"runtime_id": "st", "name": "王小明 已儲存"})
    r = press([PAGE, PAGE] + [saving] * 6 + [done] * 4)
    assert r["outcome"]["state"] == ao.CONFIRMED_SUCCESS and r["verified"] is True
    assert len(press.pressed) == 1


def test_a_success_taken_back_a_moment_later_is_a_failure(press):
    done = _with(PAGE, {"runtime_id": "st", "name": "王小明 已儲存"})
    revoked = _with(PAGE, {"runtime_id": "st", "name": "儲存失敗：伺服器拒絕"})
    r = press([PAGE, PAGE, done, revoked, revoked])
    assert r["outcome"]["state"] == ao.CONFIRMED_FAILED and not r["verified"]
    assert len(press.pressed) == 1


def test_a_result_that_never_comes_is_not_success_and_not_pressed_again(press):
    saving = _with(PAGE, {"runtime_id": "st", "name": "儲存中…"})
    r = press([PAGE, PAGE] + [saving] * 40)
    assert r["outcome"]["state"] == ao.STATE_CHANGED and not r["verified"]
    assert len(press.pressed) == 1
