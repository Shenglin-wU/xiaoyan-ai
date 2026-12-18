"""B0 after the 15:41 run (2026-12-02): the page must say it is ready, the pointer must be seen over
the button before it is pressed, and what came of a click is told apart - offline.

At 15:41 the session clicked about one second after Chrome started; no dialog of its window came
within 6 s, and nothing recorded why. These tests hold the rules that replace the guess:

  * the test page's server keeps a report only from this session's page (secret, origin, path,
    client, size, shape) - a running server, or another page, cannot make the session click;
  * the click point is the button's middle through the content area that matches the page's
    viewport x pixel ratio (DPI), and must lie inside the button, not merely inside the window;
  * no press before the page is ready, without the pointer seen over the button, or when the
    window, the content area or the page's layout moved;
  * after a press: B (click not on the button), C (button activated, no dialog), D (a dialog the
    strict detector does not take) are ATTEMPTED_INCOMPLETE, never a pass, and nothing after B0 runs;
  * the 15:41 record is read again (clarify) without its own verdict changing.
"""

from __future__ import annotations

import hashlib
import json
import urllib.request
from pathlib import Path

import pytest

from tests.integration import p0f_live_operation as op
from tests.integration import p0f_live_verdict as verdict
from tests.integration import p0f_test_page as tp
from tests.unit.test_p0f_live_operation import CHROME, QUICK, FakeWorld

ROOT = Path(__file__).resolve().parents[2]


# ---- the page's server ------------------------------------------------------------------------
@pytest.fixture
def page():
    p = tp.TestPage().start()
    yield p
    p.stop()


def _post(page, body: dict, *, secret=None, origin=None, path=None) -> None:
    secret = page.nonce if secret is None else secret
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(page.origin + (path or f"/evt?s={secret}"), data=data, method="POST",
                                 headers={"Content-Type": "application/json", "Origin": origin or page.origin})
    urllib.request.urlopen(req, timeout=5).close()


READY = {"kind": "ready", "rect": [200, 150, 800, 450], "inner": [1000, 600], "dpr": 1.25, "visible": True,
         "complete": True, "shown": True, "focus": True}


def test_only_this_sessions_page_is_heard(page):
    _post(page, {"s": page.nonce, **READY})
    _post(page, {"s": "f" * 32, **READY}, secret="f" * 32)                       # another secret
    _post(page, {"s": page.nonce, **READY}, origin="http://127.0.0.1:1")         # another origin
    _post(page, {"s": page.nonce, **READY}, path=f"/elsewhere?s={page.nonce}")   # another path
    _post(page, {"s": page.nonce, "kind": "ready", "rect": [0, 0, 1, 1], "url": "x"})   # an unknown field
    _post(page, {"s": page.nonce, "kind": "file_chosen", "count": 1, "name": "secret.txt"})
    _post(page, {"s": page.nonce, "kind": "screenshot"})                         # an unknown kind
    _post(page, {"s": page.nonce, "kind": "hover", "x": "1", "y": 2, "on_pick": True})  # a number as text
    _post(page, {"s": page.nonce, "kind": "blur", "pad": "x" * 3000})             # too big
    events = page.events()
    assert len(events) == 1 and events[0]["kind"] == "ready" and "s" not in events[0]
    assert page.refused == {"secret": 1, "origin": 1, "path": 1, "shape": 4, "size": 1}


def test_the_page_is_served_only_at_its_own_address_with_a_strict_policy(page):
    with urllib.request.urlopen(page.url, timeout=5) as r:
        html = r.read().decode("utf-8")
        csp = r.headers["Content-Security-Policy"]
    assert page.nonce in html and "connect-src 'self'" in csp and f"'nonce-{page.nonce}'" in csp
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(page.origin + tp.PATH, timeout=5)                 # no secret: not this page
    assert page.page_requests == 1 and page.refused.get("get") == 1


def test_the_secret_must_be_in_both_the_address_and_the_report(page):
    _post(page, {"s": page.nonce, **READY}, secret="f" * 32)          # right in the report, wrong address
    _post(page, {"s": "f" * 32, **READY})                             # right address, wrong in the report
    _post(page, {**READY})                                            # none in the report
    assert page.events() == [] and page.refused == {"secret": 3}


def test_a_report_is_accepted_only_from_this_computer():
    p = tp.TestPage(nonce="a" * 32)
    p.server = type("S", (), {"server_address": ("127.0.0.1", 5555)})()
    body = json.dumps({"s": "a" * 32, "kind": "blur"}).encode("utf-8")
    assert not p.accept(path="/evt?s=" + "a" * 32, origin="http://127.0.0.1:5555", client="10.0.0.5", body=body)
    assert p.accept(path="/evt?s=" + "a" * 32, origin="http://127.0.0.1:5555", client="127.0.0.1", body=body)


# ---- readiness and the click point -------------------------------------------------------------
@pytest.mark.parametrize("change", [{"complete": False}, {"shown": False}, {"visible": False},
                                    {"rect": [200, 150, 220, 160]}, {"rect": [900, 150, 1100, 450]},
                                    {"dpr": 0}, {"kind": "hover"}])
def test_not_ready_until_the_page_says_all_of_it(change):
    assert op.page_is_ready(READY)
    assert not op.page_is_ready({**READY, **change})
    assert not op.page_is_ready(None)


def test_the_point_is_the_buttons_middle_under_the_actual_dpi():
    # 125 %: a viewport of 1000 x 600 CSS px is drawn in 1250 x 750 physical px.
    area = {"widgets": [[300, 200, 1550, 950]], "client": [290, 100, 1560, 960]}
    plan = op.click_plan(READY, area)
    assert plan["ok"] and plan["how"] == "render_window" and plan["dpr"] == 1.25
    assert plan["point"] == [300 + round(500 * 1.25), 200 + round(300 * 1.25)]
    assert plan["button"] == [550, 388, 1300, 762]
    assert plan["expect_css"] == [500.0, 300.0]


def test_a_content_area_that_is_not_the_pages_size_or_is_two_is_not_used():
    assert op.click_plan(READY, {"widgets": [[300, 200, 1300, 800]], "client": []})["why"] == "content_area_unknown"
    two = {"widgets": [[300, 200, 1550, 950], [0, 0, 1250, 750]], "client": []}
    assert op.click_plan(READY, two)["why"] == "content_area_ambiguous"
    # No matching render window: the client area's bottom of the same width is only a candidate
    # (the pointer must then be seen over the button before anything is pressed).
    plan = op.click_plan(READY, {"widgets": [], "client": [300, 80, 1550, 950]})
    assert plan["ok"] and plan["how"] == "client_area_bottom" and plan["viewport"] == [300, 200, 1550, 950]
    assert op.click_plan(READY, {"widgets": [], "client": [300, 80, 1700, 950]})["why"] == \
        "content_area_does_not_match_page"


def test_the_pointer_must_be_seen_on_the_button_where_it_was_put():
    want = [500.0, 300.0]
    assert op.pointer_at([], want) == "pointer_not_seen_by_page"
    assert op.pointer_at([{"kind": "hover", "x": 501, "y": 299, "on_pick": True}], want) == ""
    assert op.pointer_at([{"kind": "hover", "x": 540, "y": 300, "on_pick": True}], want) == "pointer_not_over_button"
    assert op.pointer_at([{"kind": "hover", "x": 500, "y": 300, "on_pick": False}], want) == "pointer_not_over_button"


@pytest.mark.parametrize("after, dialog, appeared, why, cat", [
    ([], "", [], "click_not_seen_by_page", "B"),
    ([{"kind": "pointerdown", "x": 10, "y": 10, "on_pick": False, "trusted": True}], "", [], "click_missed_button", "B"),
    ([{"kind": "pointerdown", "x": 500, "y": 300, "on_pick": True, "trusted": True}, {"kind": "pick_click"},
      {"kind": "picker_requested"}], "", [], "dialog_not_observed", "C"),
    ([{"kind": "pointerdown", "x": 500, "y": 300, "on_pick": True, "trusted": True}, {"kind": "picker_requested"},
      {"kind": "blur"}], "", [], "dialog_not_recognized", "D"),
    ([{"kind": "pointerdown", "x": 500, "y": 300, "on_pick": True, "trusted": True}, {"kind": "picker_requested"}], "",
     [{"class": "#32770", "process": "own_browser_child", "owned_by_own_window": True}], "dialog_not_recognized", "D"),
    ([], "900", [], "dialog_without_page_evidence", "D"),
])
def test_what_came_of_a_click_is_told_apart(after, dialog, appeared, why, cat):
    out = op.click_outcome(after, dialog=dialog, appeared=appeared, expect_css=[500.0, 300.0])
    assert out["result"] == "attempted_incomplete" and out["why"] == why and out["category"] == cat


def test_the_own_dialog_after_the_button_was_activated_is_e():
    after = [{"kind": "pointerdown", "x": 500, "y": 300, "on_pick": True, "trusted": True}, {"kind": "picker_requested"}]
    out = op.click_outcome(after, dialog="900", appeared=[], expect_css=[500.0, 300.0])
    assert out["result"] == "dialog_open" and out["category"] == "E" and out["pointer_down_matches_point"] is True


# ---- the session on the made-up World ----------------------------------------------------------
def _run(w, tmp_path):
    return op.Session(w, run_dir=tmp_path, timing=QUICK, plan="upload_dialog").run(sleep=lambda s: None)


def _b0(record):
    return next(s for s in record["steps"] if s["step"] == "B0_open_picker")


def _pressed(w):
    return [c for c in w.calls if c[0] == "click_at"]


def test_no_press_and_no_pointer_before_the_page_says_it_is_ready(tmp_path):
    w = FakeWorld()
    w.page_ready = False
    record = _run(w, tmp_path)
    assert _b0(record)["result"] == "not_run" and _b0(record)["why"] == "page_never_ready"
    assert not _pressed(w) and not [c for c in w.calls if c[0] == "hover_at"]
    assert not any(s["step"].startswith(("E1", "B1", "B5")) for s in record["steps"])
    assert record["cleanup"]["browser_window"] == "closed"


def test_no_press_without_the_pointer_seen_or_when_something_moved(tmp_path):
    w = FakeWorld()
    w.hover_seen = False
    (tmp_path / "a").mkdir()
    assert _b0(_run(w, tmp_path / "a"))["why"] == "pointer_not_seen_by_page" and not _pressed(w)
    w2 = FakeWorld()
    w2.move_after_hover = True
    (tmp_path / "b").mkdir()
    assert _b0(_run(w2, tmp_path / "b"))["why"] == "geometry_changed" and not _pressed(w2)


def test_no_press_when_ownership_is_lost_after_the_pointer(tmp_path):
    w = FakeWorld()
    orig = w.hover_at

    def and_then_not_ours(chrome, x, y):
        out = orig(chrome, x, y)
        w.chrome_ours = False
        return out

    w.hover_at = and_then_not_ours
    record = _run(w, tmp_path)
    assert record["stopped"] == {"reason": "isolated_window_ownership_lost"} and not _pressed(w)


@pytest.mark.parametrize("after, dialog, why", [
    ((), False, "click_not_seen_by_page"), (("pointerdown", "pick_click", "picker_requested"), False, "dialog_not_observed"),
    (("pointerdown", "picker_requested", "blur"), False, "dialog_not_recognized"),
    ((), True, "dialog_without_page_evidence")])
def test_a_press_that_did_not_open_the_own_dialog_stops_b0_there(tmp_path, after, dialog, why):
    w = FakeWorld()
    w.page_after_click, w.dialog_after_click = after, dialog
    record = _run(w, tmp_path)
    b0 = _b0(record)
    assert b0["result"] == "attempted_incomplete" and b0["why"] == why and b0["click_sent"] is True
    assert [s["step"] for s in record["steps"]][-1] == "B0_open_picker"          # nothing after it
    assert len(_pressed(w)) == 1 and record["ended"] == "completed"
    if dialog:
        assert record["cleanup"]["dialog"] == "closed"         # closed although never used
    v = verdict.classify("upload_dialog", record, [], {"completed": True, "owner_windows": {"complete": True, "unchanged": True}})
    assert v["tests"]["B0"]["result"] == "ATTEMPTED_INCOMPLETE" and not v["all_passed"]
    assert all(v["tests"][k]["result"] == "NOT_EXECUTED" for k in ("E1", "B1", "B2", "B3", "B4", "B5"))


def test_the_click_goes_only_into_the_own_window_and_only_after_the_pointer(tmp_path):
    w = FakeWorld()
    record = _run(w, tmp_path)
    assert _b0(record)["result"] == "dialog_open" and record["ended"] == "completed"
    order = [c[0] for c in w.calls if c[0] in ("bring_own_window_forward", "hover_at", "click_at")]
    assert order == ["bring_own_window_forward", "hover_at", "click_at"]
    hover = next(c for c in w.calls if c[0] == "hover_at")
    assert hover[1] == ((CHROME,), (), "222")        # input may reach the own Chrome only, now
    assert hover[2] == (600, 500)                    # the middle of the button through the render window
    assert w.targets[-1] == ((), (), "")             # and nothing anywhere afterwards


# ---- the 15:41 record, read again ------------------------------------------------------------------
RECORD = ROOT / "docs" / "Xiaoyan_P0f_Upload_Dialog_Live_Record_20261202.json"
CLARIFIED = ROOT / "docs" / "Xiaoyan_P0f_Upload_Dialog_Live_Clarification_20261202.json"


def test_the_1541_run_is_clarified_beside_its_unchanged_verdict():
    rec = json.loads(RECORD.read_text(encoding="utf-8"))
    assert rec["verdict"]["tests"]["B0"] == {"result": "NOT_EXECUTED", "why": "no_dialog_of_the_own_window"}
    out = verdict.clarify("upload_dialog", rec["record"], rec["guard_log"])
    assert out["tests"]["B0"]["result"] == "ATTEMPTED_INCOMPLETE" and out["tests"]["B0"]["cause"] == "undetermined"
    assert out["tests"]["B0"]["click_evidence"]["input:user32.mouse_event"] == 2
    assert out["dependent_steps_not_executed"] == ["E1", "B1", "B2", "B3", "B4", "B5"]
    saved = json.loads(CLARIFIED.read_text(encoding="utf-8"))
    assert saved["tests"] == out["tests"] and saved["historical_verdict_unchanged"] is True


def test_the_1541_record_file_is_the_committed_one():
    # Pinned at c995d47c: the record of the 15:41 run is never rewritten.
    assert hashlib.sha256(RECORD.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == RECORD_SHA256


RECORD_SHA256 = "7339ca999cf9b190645a4274eae50cc324f2496c6931161e1d2d0c744da9858d"
