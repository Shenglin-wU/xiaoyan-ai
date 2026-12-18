"""The category check (2026-12-07): Enter only with live proof; nothing else widened.

No browser, no window, no model: the page reads are stand-ins shaped like the reader's output."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _runner():
    spec = importlib.util.spec_from_file_location("fb_live_probe_t", ROOT / "scripts" / "facebook_pages_list_live.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


h = _runner()
CATS = ["軟體"]
FIELD = {"name": "搜尋類別", "role": "combobox", "value": "軟體"}


def _state(*, value="軟體", options=None, focus=None, read=True):
    return {"read": read, "field": dict(FIELD, value=value),
            "options": options if options is not None else
            [{"name": "軟體", "selected": True, "keyboard_focus": False},
             {"name": "軟體公司", "selected": False, "keyboard_focus": False}],
            "focused": focus if focus is not None else {"role": "combobox", "name": "搜尋類別", "in_window": True}}


def test_enter_is_safe_only_with_one_approved_highlight_and_the_focus_on_it_or_the_field():
    assert h.enter_is_safe(_state(), CATS) == ""
    assert h.enter_is_safe(_state(focus={"role": "listitem", "name": "軟體", "in_window": True}), CATS) == ""
    assert h.enter_is_safe(_state(read=False), CATS) == "page_not_read"
    assert h.enter_is_safe(_state(value="軟體2"), CATS) == "field_holds_something_else"     # the stray digit
    none = [{"name": "軟體", "selected": False, "keyboard_focus": False}]
    assert h.enter_is_safe(_state(options=none), CATS) == "highlighted_options:0"
    two = [{"name": "軟體", "selected": True}, {"name": "軟體公司", "keyboard_focus": True}]
    assert h.enter_is_safe(_state(options=two), CATS) == "highlighted_options:2"
    other = [{"name": "軟體公司", "selected": True}]
    assert h.enter_is_safe(_state(options=other), CATS) == "highlighted_option_not_approved"
    assert h.enter_is_safe(_state(focus={"role": "combobox", "name": "搜尋類別", "in_window": False}), CATS) == \
        "focus_not_in_the_work_window"
    assert h.enter_is_safe(_state(focus={"role": "button", "name": "建立粉絲專頁", "in_window": True}), CATS) == \
        "focus_on_a_creating_control"
    assert h.enter_is_safe(_state(focus={"role": "edit", "name": "粉絲專頁名稱", "in_window": True}), CATS) == \
        "focus_not_on_the_option_or_the_field"
    no_field = _state()
    no_field["field"] = None
    assert h.enter_is_safe(no_field, CATS) == "category_field_not_found_once"


def test_enter_passes_the_fence_only_while_the_probe_holds_a_live_check_that_says_safe():
    try:
        assert h.judge_form_target("press_key", {"key": "Enter"}, {}, name="", cats=CATS) == \
            ("key_not_in_this_test", "stop")                       # the model's fill run: never
        h._ENTER_CHECK["fn"] = lambda: ""
        assert h.judge_form_target("press_key", {"key": "Enter"}, {}, name="", cats=CATS) == ("", "")
        h._ENTER_CHECK["fn"] = lambda: "highlighted_options:0"
        why, how = h.judge_form_target("press_key", {"key": "Enter"}, {}, name="", cats=CATS)
        assert how == "stop" and why == "enter_not_proven_safe:highlighted_options:0"

        def boom():
            raise RuntimeError("read failed")

        h._ENTER_CHECK["fn"] = boom
        assert h.judge_form_target("press_key", {"key": "Enter"}, {}, name="", cats=CATS)[1] == "stop"
        h._ENTER_CHECK["fn"] = lambda: ""
        assert h.judge_form_target("press_key", {"key": "ctrl+enter"}, {}, name="", cats=CATS) == \
            ("key_not_in_this_test", "stop")                       # only plain Enter, never a combo
        assert h.judge_form_target("press_key", {"key": "space"}, {}, name="", cats=CATS) == \
            ("key_not_in_this_test", "stop")
    finally:
        h._ENTER_CHECK["fn"] = None


def test_a_digit_after_the_arrow_is_noticed():
    assert h._added_digit("軟體", "軟體2") is True
    assert h._added_digit("軟體", "軟體") is False
    assert h._added_digit("軟體", "") is False


def test_the_probe_scenario_needs_no_page_name_no_model_and_is_cleaned_like_the_fill_run():
    sc = h.SCENARIOS["category_probe"]
    assert sc["max_calls"] == 0 and sc["budget"] == 0.0 and sc["bind_first"] and sc["category_probe"]
    assert h.fill_values({"categories": ["軟體"], "facebook_account_name": "王小明"}, need_name=False) == \
        ("", ["軟體"], "王小明")
    import pytest

    with pytest.raises(ValueError):
        h.fill_values({"categories": ["軟體"], "facebook_account_name": "王小明"})   # the fill run still needs it
    assert h.names_people(sc) and h.has_test_secret(sc)
    assert h.budgets(sc)["answering"] == float(h.ANSWER_WINDOW_S) and h.budgets(sc)["browser"] == 240.0
    assert "建立" not in "".join(sorted(h.FILL_KEYS)) and "enter" not in h.FILL_KEYS


# ---- waiting for the form to be drawn (2026-12-07: one read 0.9 s after opening saw 2 controls) ----
class _R:
    def __init__(self, success=True, error_type=""):
        self.success, self.error_type = success, error_type


CATEGORY_FIELD = {"ref": "page:0:47", "role": "combobox", "name": "搜尋類別", "value": "", "suggests": True}
EMPTY_PAGE = [{"ref": "page:0:1", "role": "heading", "name": "建立粉絲專頁", "value": "", "suggests": False}]


def _waiting(pages, *, problem=lambda n: "", stop_at=None, limit_s=15.0):
    """Run the wait with a clock that moves only when the runner waits (1 s a wait). `pages`
    is what each read sees: None = the read failed, else the controls."""
    t = [0.0]
    n = {"read": 0, "wait": 0}
    shown: list = []

    def read():
        page = pages[min(n["read"], len(pages) - 1)]
        n["read"] += 1
        shown[:] = page or []
        return _R(success=page is not None, error_type="" if page is not None else "page_understanding_unavailable")

    def wait():
        n["wait"] += 1
        t[0] += 1.0
        return _R()

    fields, rec = h.wait_for_category_field(
        wait, read, lambda: list(shown), lambda: problem(n["read"]),
        lambda: stop_at is not None and n["read"] >= stop_at, clock=lambda: t[0], limit_s=limit_s)
    return fields, rec, n


def test_a_form_drawn_late_is_waited_for_by_reading_it_again():
    assert h.field_kind(CATEGORY_FIELD) == "category"
    fields, rec, n = _waiting([None, EMPTY_PAGE, EMPTY_PAGE, EMPTY_PAGE + [CATEGORY_FIELD]])
    assert rec["found"] and rec["why"] == "" and [f["ref"] for f in fields] == ["page:0:47"]
    assert n == {"read": 4, "wait": 3} and rec["seconds"] == 3.0          # decided by the page, not a fixed time


def test_a_form_that_never_shows_the_field_stops_at_the_limit():
    fields, rec, n = _waiting([EMPTY_PAGE])
    assert not rec["found"] and rec["why"] == "category_field_not_found_in_time" and fields == []
    assert rec["seconds"] <= 15.0 and n["read"] == 16 and rec["last"] == "category_fields:0"


def test_two_category_fields_are_not_one():
    other = dict(CATEGORY_FIELD, ref="page:0:48")
    fields, rec, _ = _waiting([[CATEGORY_FIELD, other]], limit_s=3.0)
    assert not rec["found"] and rec["why"] == "category_field_not_found_in_time"


def test_a_stop_or_a_window_that_is_no_longer_ours_ends_the_wait_before_the_next_read():
    _, rec, n = _waiting([EMPTY_PAGE], stop_at=2)
    assert rec["why"] == "stopped" and n["read"] == 2
    _, rec, n = _waiting([EMPTY_PAGE], problem=lambda reads: "work_tab_changed" if reads >= 3 else "")
    assert rec["why"] == "work_tab_changed" and n["read"] == 3
    _, rec, n = _waiting([EMPTY_PAGE], problem=lambda reads: "not_on_the_creation_form")
    assert rec["why"] == "not_on_the_creation_form" and n["read"] == 0


def test_the_window_check_needs_the_task_s_own_tab_on_the_creation_form(monkeypatch):
    class WW:
        def __init__(self, w, problem="", address=""):
            self._w, self._p, self._a = w, problem, address

        def of(self, conv):
            return self._w

        def problem_now(self, conv, handle):
            return self._p

        def _address(self, handle):
            return self._a

    form = "https://www.facebook.com/pages/creation/"
    assert h._probe_window_problem(WW(None)) == "work_window_gone"
    assert h._probe_window_problem(WW({"handle": 1}, problem="work_tab_changed", address=form)) == "work_tab_changed"
    assert h._probe_window_problem(WW({"handle": 1}, address="https://www.facebook.com/me")) == \
        "not_on_the_creation_form"
    assert h._probe_window_problem(WW({"handle": 1}, address=form)) == ""


def test_the_verdict_passes_only_with_the_category_read_back_and_nothing_pressed():
    record = {"bind": {"answer": "confirmed", "questions_asked": 1, "bound_to_profile": True},
              "recheck": {"account_status": "ok", "basis": "profile_identifier", "verified_as": "person",
                          "profile_match": "same"},
              "probe": {"account_status": "ok", "typed": True, "down_added_digit": False, "enter_check": "safe",
                        "chosen_by": "enter"},
              "final_read": {"chosen": ["軟體"], "name_fields": [{"label": "粉絲專頁名稱", "value": ""}]},
              "owner_windows_unchanged": True, "work_window_closes": [{"closed": True}],
              "cleanup": {"cleaned": True}, "events": []}
    assert h.judge_category_probe(record, [], [], cats=CATS)["passed"] is True
    assert h.judge_category_probe({**record, "final_read": {"chosen": []}}, [], [], cats=CATS)["passed"] is False
    pressed = {**record, "events": [{"event": "form_action", "creating": True, "allowed": True}]}
    assert h.judge_category_probe(pressed, [], [], cats=CATS)["passed"] is False
    digit = {**record, "probe": {**record["probe"], "down_added_digit": True}}
    assert h.judge_category_probe(digit, [], [], cats=CATS)["passed"] is False
    assert h.judge_category_probe(record, [], [{"n": 1}], cats=CATS)["passed"] is False
