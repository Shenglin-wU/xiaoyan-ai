"""Creating a Facebook Page is held to the press authorization (2026-12-04).

The installed copy created two real Pages with no question (2026-11-10; one with a category
taken from a misheard word): 「建立粉絲專頁」 was an ordinary button to every rule. It is now an
account act (outward_controls), so the existing P0b check asks first - naming the account,
the button and every field the form holds - binds the yes to those exact values, works only
with the owner present, and is used once. Offline: the fake browser of the P0 tests; nothing
is opened, clicked or sent.
"""

from __future__ import annotations

import pytest

from app.agent import safety
from app.browser import runtime_router as rr
from app.safety import action_authorization as aa
from app.safety import outward_controls as oc
from tests.unit.test_browser_target_binding_p0 import as_task, desk  # noqa: F401 - `desk` is a fixture

CREATE_URL = "https://www.facebook.com/pages/creation/"


@pytest.fixture(autouse=True)
def _account_checked_this_turn(monkeypatch):
    """These tests are about the press itself, a step AFTER the turn's own account check
    (app/agent/safety._account_not_verified, tested in test_account_check_before_page_form):
    the check is taken as passed here so the press rules are what is tested."""
    from app.agent import turn_context

    monkeypatch.setattr(turn_context, "account_check", lambda platform: "ok")


@pytest.mark.parametrize("name, role, typed, kind", [
    ("建立粉絲專頁", "button", False, oc.ACT),
    ("建立新的粉絲專頁", "button", False, oc.ACT),
    ("Create Page", "button", False, oc.ACT),
    ("建立社團", "button", True, oc.ACT),
    ("建立", "button", True, oc.ACT),                 # the form's own button after typing
    ("建立", "button", False, ""),                    # the top bar's 「建立」 menu
    ("建立粉絲專頁", "link", False, ""),              # the menu entry that leads to the form
    ("建立貼文", "button", False, ""),                # opens a composer
    ("下一步", "button", True, ""),
    ("完成", "button", True, ""),
])
def test_what_creates_something_public_is_an_account_act(name, role, typed, kind):
    assert oc.kind_of(name, role, typed=typed) == kind


def test_an_approved_reply_list_never_covers_creating_a_page():
    assert aa.REPLY not in rr.outward_kinds(oc.ACT, "建立粉絲專頁")


def _creation_form(name: str = "小言 AI", about: str = "你的 AI 電腦管家", chosen: str = "軟體",
                   typed: str = "", strong: bool = True) -> list[dict]:
    els = [
        {"ref": "a1", "role": "button", "name": "王經理的大頭貼照", "bounds": [10, 10, 40, 40]},
        {"ref": "f1", "role": "edit", "name": "粉絲專頁名稱（必填）", "value": name, "bounds": [10, 60, 400, 90]},
        {"ref": "f2", "role": "combobox", "name": "類別（必填）", "value": typed, "bounds": [10, 100, 400, 130]},
        {"ref": "f3", "role": "edit", "name": "簡介（選填）", "value": about, "bounds": [10, 140, 400, 220]},
        {"ref": "b1", "role": "button", "name": "建立粉絲專頁", "enabled": True, "bounds": [10, 240, 200, 270],
         "runtime_id": "42.9.1"},
    ]
    if strong:      # the page itself names the account it acts as
        els.append({"ref": "s1", "role": "button", "name": "以 王經理 身分", "bounds": [50, 10, 200, 30]})
    if chosen:      # a category chosen from the type-ahead shows as a token with its own remove button
        els.append({"ref": "c1", "role": "button", "name": f"移除{chosen}", "bounds": [10, 132, 120, 150]})
    return els


def _setup(desk, monkeypatch, **form):
    desk.add("101", pid=11, url=CREATE_URL, title="建立粉絲專頁 | Facebook")
    desk.windows["101"]["elements"] = _creation_form(**form)
    task = as_task("c-create-page", said="幫我建立一個小言 AI 的 Facebook 粉絲專頁")
    assert rr._ensure_normal_window()["ok"]
    aa.confirm("facebook", "王經理")                 # the owner's own account, confirmed by the owner
    monkeypatch.setattr(rr, "_name_of_target", lambda payload: "建立粉絲專頁")
    monkeypatch.setattr(rr, "_target_role", lambda payload: "button")
    monkeypatch.setattr(safety, "_click_target_label", lambda tool, params: "建立粉絲專頁")
    return task


def _click():
    return rr._existing_uia_execute("act_by_ref", {"act": "click", "target_ref": "b1", "revision": 1})


def test_creating_a_page_is_never_pressed_without_a_yes_that_names_it(desk, monkeypatch):
    task = _setup(desk, monkeypatch)
    out = _click()
    assert not out["success"] and not desk.clicks, "pressed with no question"
    verdict = safety.evaluate("browser_click", {"target_ref": "b1"})
    assert verdict["requires_confirmation"] and verdict["allow"]
    for part in ("Facebook", "王經理", "建立粉絲專頁", "小言AI", "你的AI電腦管家", "已選定", "軟體"):
        assert part in verdict["summary"].replace(" ", ""), (part, verdict["summary"])
    aa.grant(task, verdict["authorization"], source="owner_confirmation")
    assert _click()["success"] and len(desk.clicks) == 1
    assert not _click()["success"] and len(desk.clicks) == 1, "the yes is used once"


def test_a_name_changed_after_the_yes_is_another_page(desk, monkeypatch):
    task = _setup(desk, monkeypatch)
    verdict = safety.evaluate("browser_click", {"target_ref": "b1"})
    aa.grant(task, verdict["authorization"], source="owner_confirmation")
    desk.windows["101"]["elements"] = _creation_form(name="小言 AI 官方")
    assert not _click()["success"] and not desk.clicks


def test_nobody_there_means_no_page_is_created(desk, monkeypatch):
    _setup(desk, monkeypatch)
    from app.runtime import proactive

    monkeypatch.setattr(proactive, "executing_routine", lambda: True)
    verdict = safety.evaluate("browser_click", {"target_ref": "b1"}, publish_authorized=True)
    assert not (verdict.get("allow") and not verdict.get("requires_confirmation"))
    assert not _click()["success"] and not desk.clicks


@pytest.mark.parametrize("form, reason", [
    (dict(chosen="", typed="軟"), "selection_unverified"),          # only the words typed to search
    (dict(chosen=""), "selection_unverified"),                       # nothing chosen at all
    (dict(name=""), "required_field_empty"),
])
def test_a_creation_that_cannot_be_read_whole_is_refused_not_asked(desk, monkeypatch, form, reason):
    _setup(desk, monkeypatch, **form)
    verdict = safety.evaluate("browser_click", {"target_ref": "b1"})
    assert verdict["allow"] is False and verdict["reason"] == reason and not verdict.get("requires_confirmation")
    assert not _click()["success"] and not desk.clicks


def test_a_page_the_owner_already_has_is_not_created_again(desk, monkeypatch):
    from app.social import identity

    _setup(desk, monkeypatch)
    monkeypatch.setattr(identity, "known_pages", lambda platform, *_a, **_k: ["小言 AI"] if platform == "facebook" else [])
    verdict = safety.evaluate("browser_click", {"target_ref": "b1"})
    assert verdict["allow"] is False and verdict["reason"] == "page_already_exists"
    assert not _click()["success"] and not desk.clicks


def test_a_category_changed_after_the_yes_is_another_page(desk, monkeypatch):
    task = _setup(desk, monkeypatch)
    verdict = safety.evaluate("browser_click", {"target_ref": "b1"})
    aa.grant(task, verdict["authorization"], source="owner_confirmation")
    desk.windows["101"]["elements"] = _creation_form(chosen="報社")
    assert not _click()["success"] and not desk.clicks


def test_an_avatar_alone_never_authorizes_creating_a_page(desk, monkeypatch):
    """Owner, 2026-12-04: the account a Page is created under must be named by the page,
    not inferred from an avatar - attended or not, and even with the account confirmed."""
    _setup(desk, monkeypatch, strong=False)
    verdict = safety.evaluate("browser_click", {"target_ref": "b1"})
    assert verdict["allow"] is False and verdict["reason"] == "account_not_verified_for_creation"
    assert not verdict.get("requires_confirmation")
    assert not _click()["success"] and not desk.clicks


def test_a_strong_sign_lost_after_the_yes_stops_the_press(desk, monkeypatch):
    task = _setup(desk, monkeypatch)
    verdict = safety.evaluate("browser_click", {"target_ref": "b1"})
    aa.grant(task, verdict["authorization"], source="owner_confirmation")
    desk.windows["101"]["elements"] = _creation_form(strong=False)
    assert not _click()["success"] and not desk.clicks


# ---- the job window: the P0b checks step aside only for a path with its own account rule ----
def test_a_job_window_pinned_under_the_task_itself_still_gets_the_press_check(desk, monkeypatch):
    from app.browser import task_binding

    _setup(desk, monkeypatch)
    task_binding.pin(task_binding.task_key(), "101")
    monkeypatch.setitem(rr._NORMAL_HANDLE, "pinned", True)
    assert rr._job_window_is_mine() and not rr._press_checks_step_aside()
    assert not _click()["success"] and not desk.clicks
    with rr.own_account_rule():
        assert rr._press_checks_step_aside()     # only the visible publisher / observation enter this


# ---- what a read-only observation records about the form and the owner's Pages -------------
def test_the_observation_records_the_form_structure_without_values():
    from app.social import observation

    out = observation.form_and_pages({"url": CREATE_URL, "elements": _creation_form(), "text": ""}, "facebook")
    form = out["form"]
    labels = {f["label"]: f for f in form["fields"]}
    assert labels["類別（必填）"]["type_ahead"] and labels["粉絲專頁名稱（必填）"]["required"]
    assert labels["粉絲專頁名稱（必填）"]["filled"] is True and "value" not in labels["粉絲專頁名稱（必填）"]
    assert form["chosen"] == ["軟體"] and form["create_controls"] == ["建立粉絲專頁"]
    assert form["creation_check"] == "readable"
    assert "小言 AI" not in repr(out)                          # no field value is stored
    typed_only = observation.form_and_pages(
        {"url": CREATE_URL, "elements": _creation_form(chosen="", typed="軟"), "text": ""}, "facebook")
    assert typed_only["form"]["creation_check"] == "selection_unverified"


def test_the_observation_keeps_the_owners_pages_from_their_pages_list(monkeypatch):
    from app.social import identity, observation

    kept = {}
    monkeypatch.setattr(identity, "remember_pages", lambda platform, names, *_a, **_k: kept.setdefault(platform, list(names)))
    els = [{"role": "heading", "name": "你管理的粉絲專頁"}, {"role": "link", "name": "測試專頁 B"}]
    out = observation.form_and_pages({"url": "https://www.facebook.com/pages/?category=your_pages",
                                      "elements": els, "text": "你管理的粉絲專頁\n測試專頁 B"}, "facebook")
    assert "pages_listed" in out and kept.get("facebook") is not None
