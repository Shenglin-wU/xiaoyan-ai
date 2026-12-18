"""P0c (2026-12-01): what the P0b independent held-out evaluation found, and the review of
checkboxes / radio buttons - unsupported reply-list platforms fail before asking, a specific
refusal is not hidden by the generic one, a window lost after editing fails closed, nothing is
asked on a window that cannot be verified, toggles are part of what a publish covers.

Acceptance cases C42-C76 of docs/Xiaoyan_Browser_P0c_Criteria_20261201.md (C77 is in
tests/unit/test_p0c_heldout_harness.py). Offline: fake windows, processes and pages. No browser
is started, no input is sent.
"""

from __future__ import annotations

import hashlib

import pytest

from app.agent import safety
from app.browser import runtime_router as rr
from app.browser import task_binding
from app.browser import windows_uia_bridge as bridge
from app.safety import action_authorization as aa
from tests.unit.test_browser_target_binding_p0 import (  # noqa: F401 - `desk`, `unattended` are fixtures
    FB, POST, as_task, ask_and_say_yes, composer, desk, find_button, press, unattended)

OTHER_EXE = r"c:\tools\other.exe"


@pytest.fixture
def launches(monkeypatch):
    """Every attempt to start a program, instead of starting one."""
    started: list = []

    def popen(args, **_kw):
        started.append(list(args))
        raise PermissionError("the test starts no program")

    monkeypatch.setattr(rr.subprocess, "Popen", popen)
    monkeypatch.setattr(rr.time, "sleep", lambda s: None)
    return started


# ---- T1: a list of replies for a platform it does not exist for (C42-C45) -------------------
@pytest.mark.parametrize("platform", ["youtube", "YouTube", "tiktok", "", "mastodon"])
def test_C42_C43_an_unsupported_reply_list_is_refused_before_anything_is_asked(desk, platform):
    from app.social import replies

    desk.add("101", pid=11, url="https://www.youtube.com/watch?v=x")
    task = as_task("r-unsupported", "幫我回覆這支影片底下的留言")
    assert rr.execute("snapshot", {})["success"]
    verdict = safety.evaluate("social_reply_plan", {"platform": platform, "replies": [{"to": "a", "text": "謝謝收看"}]})
    assert not verdict["allow"] and not verdict["requires_confirmation"]
    assert verdict["reason"] == "reply_list_platform_unsupported"
    for part in ("Facebook", "Threads", "Instagram", "沒有問你", "沒有核准"):
        assert part in verdict["explanation"], (part, verdict["explanation"])
    if platform.strip():
        assert platform.lower() in verdict["explanation"].lower()
    assert replies.named_in_question(task, platform.lower()) == "" and aa.granted(task) == []


def test_C44_the_tool_itself_says_the_same_and_an_empty_list_is_still_an_empty_list(desk):
    from app.tools import social

    as_task("r-direct")
    out = social._reply_plan({"platform": "youtube", "replies": [{"text": "謝謝收看"}]})
    assert not out.success and out.error_type == "reply_list_platform_unsupported"
    assert "要回哪幾則" not in (out.error_message or "")
    empty = social._reply_plan({"platform": "facebook", "replies": []})
    assert not empty.success and empty.error_type == "missing_replies"


@pytest.mark.parametrize("platform,url", [("facebook", FB), ("threads", "https://www.threads.com/"),
                                          ("instagram", "https://www.instagram.com/")])
def test_C45_the_three_supported_platforms_ask_as_before(desk, platform, url):
    desk.add("101", pid=11, url=url)
    as_task("r-supported", "幫我回覆留言")
    assert rr.execute("snapshot", {})["success"]
    verdict = safety.evaluate("social_reply_plan", {"platform": platform, "replies": [{"to": "a", "text": "謝謝你來逛市集，下次見！"}]})
    assert verdict["allow"] and verdict["requires_confirmation"] and "王經理" in verdict["summary"]


# ---- T2: the specific cause is not hidden by 「not authorized」 (C46-C54) -----------------------
def _two_accounts(desk) -> None:
    desk.windows["101"]["elements"].insert(1, {"ref": "g2", "role": "button", "name": "在想些什麼，公司粉專？",
                                              "bounds": [10, 45, 300, 70]})


def test_C46_C52_C53_another_account_on_the_page_is_the_reason_every_time(desk):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11, account="公司粉專")
    task = as_task("c-46")
    ref = find_button()
    asked = safety.evaluate("browser_commit_action", {"target_ref": ref})
    assert not asked["allow"] and asked["reason"] == "wrong_account"
    for _ in range(3):                                   # C46 / T2.2: the same reason, however often
        out = press(ref)
        assert not out["success"] and out["error_type"] == "wrong_account" and "公司粉專" in out["error_message"]
    # C52: the owner said something in between (a new request) - still the same reason.
    task_binding.new_request(task)
    aa.new_request(task)
    ref = find_button()
    assert press(ref)["error_type"] == "wrong_account"
    # C53: the account is the right one again - now asking would help, and only now it is 「not authorized」.
    desk.page("101", account="王經理")
    assert press(ref)["error_type"] == "not_authorized"
    assert not desk.clicks and aa.granted(task) == [], "C54: nothing granted, nothing pressed"


def test_C47_two_accounts_on_the_page(desk):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11)
    as_task("c-47")
    ref = find_button()
    _two_accounts(desk)
    out = press(ref)
    assert out["error_type"] == "account_conflict" and not desk.clicks


def test_C48_no_account_to_be_seen(desk):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11, account="")
    as_task("c-48")
    ref = find_button()
    assert press(ref)["error_type"] == "account_not_verified" and not desk.clicks


def test_C49_a_window_whose_identity_cannot_be_read(desk):
    desk.add("101", pid=11, created=0)
    as_task("c-49")
    ref = find_button()
    assert press(ref)["error_type"] == "window_identity_unverifiable" and not desk.clicks


def test_C50_with_nobody_there_content_nobody_approved_is_the_reason(desk, unattended):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11)
    task = as_task("routine-50", "每天早上九點在 Facebook 發一篇房地產新聞")
    ref = find_button()
    out = press(ref)
    assert out["error_type"] == "content_not_approved" and not desk.clicks
    assert aa.granted(task) == [], "T2.4: looking for the reason grants nothing, attended or not"


def test_C51_when_asking_would_help_the_reason_is_that_nobody_was_asked(desk):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11)
    task = as_task("c-51")
    ref = find_button()
    assert press(ref)["error_type"] == "not_authorized" and not desk.clicks
    ask_and_say_yes(task, ref)
    assert press(ref)["success"] and len(desk.clicks) == 1


def test_T2_5_reasons_that_were_specific_already_stay(desk):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11)
    task = as_task("c-t25")
    ref = find_button()
    ask_and_say_yes(task, ref)
    rr._note_task_input(task, "type", {"text": "x"})
    assert press(ref)["error_type"] == "authorization_void"
    ask_and_say_yes(task, ref)
    desk.page("101", text=POST + "！")
    assert press(ref)["error_type"] == "content_changed" and not desk.clicks


# ---- T3: a window lost after editing (C55-C62) --------------------------------------------------
def _typed_then_replaced(desk) -> str:
    desk.add("101", pid=11)
    task = as_task("c-55")
    assert rr._ensure_normal_window()["ok"]
    rr._note_task_input(task, "type", {"text": "週日籃球場缺兩個人"})
    assert not task_binding.is_consequential(task) and task_binding.at_stake(task)
    desk.windows["101"].update(pid=99, exe=OTHER_EXE)
    return task


def test_C55_C56_a_task_that_typed_stays_lost_and_starts_no_browser(desk, launches):
    task = _typed_then_replaced(desk)
    for _ in range(3):
        out = rr._ensure_normal_window()
        assert not out["ok"] and out["reason"] == "bound_window_lost" and out.get("stays_lost")
        assert "重新交代" in out["error_message"]
    assert task_binding.get(task).lost and task_binding.get(task).identity.hwnd == "101"
    assert rr.execute("snapshot", {})["error_type"] == "bound_window_lost"
    assert launches == [], "no browser is started for a task whose page is gone"


@pytest.mark.parametrize("action,payload", [("type", {"text": "x"}), ("act_by_ref", {"act": "click", "target_ref": "b1"}),
                                            ("select_option", {"label": "a"}), ("set_field", {"value": "a"}),
                                            ("press_key", {"key": "Tab"}), ("upload_file", {"local_path": "a.png"})])
def test_T3_what_counts_as_editing(desk, action, payload):
    desk.add("101", pid=11)
    task = as_task("c-edit")
    assert rr._ensure_normal_window()["ok"]
    for harmless in ("open_url", "open_url_new_tab", "switch_tab", "scroll"):
        rr._note_task_input(task, harmless, {"url": FB})
    assert not task_binding.at_stake(task), "looking around is not editing"
    rr._note_task_input(task, action, payload)
    assert task_binding.at_stake(task)


def test_C57_the_other_open_window_is_not_used(desk, launches):
    task = _typed_then_replaced(desk)
    desk.add("202", pid=22, created=2000)
    for _ in range(2):
        assert rr._ensure_normal_window()["reason"] == "bound_window_lost"
    assert task_binding.get(task).identity.hwnd == "101" and not desk.clicks and launches == []


def test_C58_an_authorization_dies_with_its_window(desk, launches):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11)
    desk.add("202", pid=22, created=2000)
    task = as_task("c-58")
    ref = find_button()
    ask_and_say_yes(task, ref)
    assert aa.holds_anything(task)
    del desk.windows["101"]
    assert rr._ensure_normal_window()["reason"] == "bound_window_lost"
    assert aa.usable(task, aa.PUBLISH) is None and not aa.holds_anything(task)
    # Even bound to the other window in a later request, the old yes is nothing there.
    task_binding.new_request(task)
    assert rr._ensure_normal_window()["handle"] == "202"
    assert press(find_button())["error_type"] in ("not_authorized", "bound_window_lost") and not desk.clicks


def test_T3_2_a_waiting_question_is_withdrawn_with_the_window(desk):
    desk.add("101", pid=11)
    task = as_task("c-offer")
    ref = find_button()
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref})
    aa.offer(task, verdict["authorization"], task_binding.request_no(task))
    assert aa.holds_anything(task)
    del desk.windows["101"]
    assert rr._ensure_normal_window()["reason"] == "bound_window_lost"
    assert not aa.holds_anything(task)


def test_C59_a_task_that_only_looked_may_go_on_in_another_open_window(desk, launches):
    desk.add("101", pid=11)
    desk.add("202", pid=22, created=2000)
    task = as_task("c-59", "打開 YouTube")
    assert rr._ensure_normal_window()["handle"] == "101"
    rr._note_task_input(task, "open_url", {"url": "https://www.youtube.com/"})
    rr._note_task_input(task, "scroll", {})
    del desk.windows["101"]
    lost = rr._ensure_normal_window()
    assert lost["reason"] == "bound_window_lost" and not lost.get("stays_lost")
    assert rr._ensure_normal_window()["handle"] == "202" and launches == []


def test_C60_it_starts_no_browser_when_no_other_window_is_open(desk, launches):
    desk.add("101", pid=11)
    as_task("c-60", "打開 YouTube")
    assert rr._ensure_normal_window()["ok"]
    del desk.windows["101"]
    for _ in range(3):
        out = rr._ensure_normal_window()
        assert not out["ok"] and out["reason"] == "bound_window_lost"
    assert launches == []


def test_C61_a_task_that_never_had_a_window_still_starts_the_browser(desk, launches, monkeypatch):
    from app.browser import system_browser_discovery as disc

    monkeypatch.setattr(disc, "discover_all", lambda: {"default_browser": "chrome", "installed": [
        {"browser": "chrome", "executable_path": r"C:\Program Files\Google\Chrome\Application\chrome.exe"}]})
    as_task("c-61", "打開 YouTube")
    out = rr._ensure_normal_window()
    assert len(launches) == 1 and launches[0][0].lower().endswith("chrome.exe")
    assert out["reason"].startswith("launch_failed")           # the fake refuses; the attempt is the point


def test_C62_the_next_request_may_bind_again(desk, launches):
    task = _typed_then_replaced(desk)
    assert rr._ensure_normal_window()["reason"] == "bound_window_lost"
    task_binding.new_request(task)
    aa.new_request(task)
    assert not task_binding.lost_before(task)
    desk.add("202", pid=22, created=2000)
    del desk.windows["101"]
    assert rr._ensure_normal_window()["handle"] == "202"


# ---- T4: nothing is asked on a window that cannot be verified (C63-C67) -------------------------
def test_C63_no_question_for_a_window_that_became_another_program(desk, launches):
    task = _typed_then_replaced(desk)
    verdict = safety.evaluate("browser_commit_action", {"target_ref": "b1"})
    assert not verdict["allow"] and not verdict["requires_confirmation"]
    assert verdict["reason"] == "bound_window_lost" and "重新交代" in verdict["explanation"]
    assert task_binding.get(task).lost, "T4.2: the task stays lost"
    out = rr.execute("commit_action", {"target_ref": "b1"})
    assert out["error_type"] == "bound_window_lost" and not desk.clicks and launches == []


def test_C64_no_question_after_the_browser_restarted(desk):
    desk.add("101", pid=11, created=1000)
    as_task("c-64")
    ref = find_button()
    desk.windows["101"]["created"] = 5000
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref})
    assert not verdict["allow"] and not verdict["requires_confirmation"] and verdict["reason"] == "bound_window_lost"
    click = safety.evaluate("browser_click", {"target_ref": ref})
    assert not click.get("requires_confirmation")


def test_C65_no_question_when_the_identity_cannot_be_read(desk):
    desk.add("101", pid=11, created=0)
    as_task("c-65")
    ref = find_button()
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref})
    assert not verdict["allow"] and not verdict["requires_confirmation"]
    assert verdict["reason"] == "window_identity_unverifiable"


def test_C66_no_general_question_before_any_page_was_read(desk, tmp_path):
    desk.add("101", pid=11)
    task = as_task("c-66")
    assert task_binding.get(task) is None
    verdict = safety.evaluate("browser_commit_action", {"target_ref": "b1"})
    assert not verdict["allow"] and not verdict["requires_confirmation"] and verdict["reason"] == "no_bound_window"
    assert "先讀取頁面" in verdict["explanation"]
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"0" * 64)
    upload = safety.evaluate("browser_upload_file", {"local_path": str(clip)}, upload_task={"platform": "youtube", "audience": "不公開"})
    assert not upload["allow"] and not upload["requires_confirmation"] and upload["reason"] == "no_bound_window"
    # Once the page was read, the question is the bound one.
    ref = find_button()
    asked = safety.evaluate("browser_commit_action", {"target_ref": ref})
    assert asked["requires_confirmation"] and "王經理" in asked["summary"]


def test_C67_the_test_browser_is_judged_as_before(monkeypatch):
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "isolated")
    as_task("c-67")
    assert not rr.works_in_the_owners_browser()
    verdict = safety.evaluate("browser_commit_action", {"target_ref": "b1"})
    assert verdict["allow"] and verdict["requires_confirmation"] and verdict["reason"] != "no_bound_window"


# ---- T6: checkboxes, radio buttons, switches (C68-C76) ------------------------------------------
def _toggles(private=True, also_ig=False, extra=None) -> list[dict]:
    out = [{"ref": "r1", "role": "radio", "name": "私人", "checked": private},
           {"ref": "r2", "role": "radio", "name": "公開", "checked": (None if private is None else not private)},
           {"ref": "k1", "role": "checkbox", "name": "同時分享到 Instagram", "checked": also_ig}]
    return out + list(extra or [])


def _set_toggles(desk, **kw) -> None:
    w = desk.windows["101"]
    w["elements"] = [e for e in w["elements"] if e.get("role") not in ("radio", "checkbox")] + _toggles(**kw)


def _approved_with_toggles(desk, **kw):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11)
    _set_toggles(desk, **kw)
    task = as_task("c-toggle")
    ref = find_button()
    verdict = ask_and_say_yes(task, ref)
    return task, ref, verdict


def test_B18_on_the_frozen_rule_the_state_of_a_toggle_was_in_no_hash():
    """The review's finding, kept as a test: the same fields, another audience."""
    private, public = composer() + _toggles(private=True), composer() + _toggles(private=False, also_ig=True)
    assert aa.fields_of(private) == aa.fields_of(public), "the fields alone cannot tell them apart"
    assert aa.fields_digest(private) != aa.fields_digest(public), "the authorization's hash now does"


def test_C68_the_audience_changed_after_the_yes(desk):
    _task, ref, _ = _approved_with_toggles(desk, private=True)
    _set_toggles(desk, private=False)                    # not through 小言: the page, or someone else
    out = press(ref)
    assert not out["success"] and out["error_type"] == "content_changed" and not desk.clicks


def test_C69_another_destination_ticked_after_the_yes(desk):
    _task, ref, _ = _approved_with_toggles(desk, also_ig=False)
    _set_toggles(desk, also_ig=True)
    assert press(ref)["error_type"] == "content_changed" and not desk.clicks


def test_C70_one_toggle_more_or_less_than_at_the_yes(desk):
    _task, ref, _ = _approved_with_toggles(desk)
    _set_toggles(desk, extra=[{"ref": "k2", "role": "checkbox", "name": "排定時間", "checked": False}])
    assert press(ref)["error_type"] == "content_changed"
    desk.windows["101"]["elements"] = [e for e in desk.windows["101"]["elements"] if e.get("role") != "checkbox"]
    assert press(ref)["error_type"] == "content_changed" and not desk.clicks


def test_C71_the_question_names_what_is_ticked(desk):
    _task, _ref, verdict = _approved_with_toggles(desk, private=False, also_ig=True)
    assert "選取中的選項" in verdict["summary"]
    for name in ("公開", "同時分享到 Instagram"):
        assert f"「{name}」" in verdict["summary"]
    assert "「私人」" not in verdict["summary"]


def test_C71_many_ticked_ones_are_counted_not_dropped(desk):
    desk.add("101", pid=11)
    desk.windows["101"]["elements"] += [{"role": "checkbox", "name": f"選項{i}", "checked": True} for i in range(9)]
    as_task("c-many")
    verdict = safety.evaluate("browser_commit_action", {"target_ref": find_button()})
    assert "另外還有 3 個" in verdict["summary"]


def test_C72_C73_a_scope_toggle_that_cannot_be_read_stops_it(desk):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11)
    _set_toggles(desk, private=None)                     # 「私人」 and 「公開」: the browser did not say
    as_task("c-72")
    ref = find_button()
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref})
    assert not verdict["allow"] and not verdict["requires_confirmation"]
    assert verdict["reason"] == "publish_scope_unreadable" and "讀不到" in verdict["explanation"]
    for _ in range(2):                                   # C73: the same reason at the press (T2)
        assert press(ref)["error_type"] == "publish_scope_unreadable"
    assert not desk.clicks


def test_T6_5_an_unreadable_toggle_that_says_nothing_of_scope_is_hashed_not_refused(desk):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11)
    desk.windows["101"]["elements"].append({"role": "checkbox", "name": "記住我的選擇", "checked": None})
    task = as_task("c-other-toggle")
    ref = find_button()
    ask_and_say_yes(task, ref)
    desk.windows["101"]["elements"][-1]["checked"] = True          # now it can be read: not what was approved
    assert press(ref)["error_type"] == "content_changed" and not desk.clicks


def test_C74_nothing_changed_and_it_is_pressed_once(desk):
    _task, ref, _ = _approved_with_toggles(desk, private=False, also_ig=True)
    assert press(ref)["success"] and len(desk.clicks) == 1
    assert not press(ref)["success"] and len(desk.clicks) == 1


def test_C75_a_page_without_toggles_hashes_and_asks_exactly_as_before(desk):
    els = composer()
    assert aa.toggles_of(els) == []
    assert aa.fields_digest(els) == hashlib.sha256(repr(aa.fields_of(els)).encode("utf-8")).hexdigest()
    desk.add("101", pid=11)
    as_task("c-75")
    verdict = safety.evaluate("browser_commit_action", {"target_ref": find_button()})
    assert "選取中的選項" not in verdict["summary"] and "selected" not in verdict["authorization"]


def test_C76_a_toggle_clicked_by_the_task_itself_after_the_yes_voids_it(desk):
    task, ref, _ = _approved_with_toggles(desk)
    rr._note_task_input(task, "act_by_ref", {"act": "click", "target_ref": "r2"})
    _set_toggles(desk, private=False)
    assert press(ref)["error_type"] == "authorization_void" and not desk.clicks


def test_T6_7_a_reply_list_is_not_about_toggles():
    assert aa.is_toggle({"role": "checkbox", "name": "x"}) and aa.is_toggle({"role": "button", "name": "x", "checked": True})
    assert not aa.is_toggle({"role": "button", "name": "公開"})
    assert aa.scope_unreadable([{"role": "radio", "name": "公開", "checked": None},
                                {"role": "radio", "name": "記住我", "checked": None},
                                {"role": "radio", "name": "私人", "checked": True}]) == ["公開"]


# ---- T6.1: what the page reader says of a toggle ----------------------------------------------
class _Element:
    def __init__(self, values):
        self.values = values

    def GetCurrentPropertyValue(self, property_id):                     # noqa: N802 - the UIA name
        value = self.values.get(property_id)
        if isinstance(value, Exception):
            raise value
        return value


@pytest.mark.parametrize("values,expected", [
    ({30041: True, 30086: 1}, True), ({30041: True, 30086: 0}, False), ({30041: True, 30086: 2}, None),
    ({30041: False, 30036: True, 30079: True}, True), ({30041: False, 30036: True, 30079: False}, False),
    ({30041: False, 30036: False}, None), ({30041: OSError("gone")}, None), ({}, None),
])
def test_T6_1_the_state_a_toggle_gives_or_none(values, expected):
    assert bridge._toggle_state(_Element(values)) is expected


def test_T6_1_the_state_reaches_the_authorization_through_the_router(monkeypatch):
    monkeypatch.setitem(rr._OBS, "fused_elements", [
        {"source": "uia", "role": "radio", "name": "公開", "checked": True},
        {"source": "uia", "role": "edit", "name": "標題", "value": "年終特賣"},
        {"source": "vision", "role": "radio", "name": "x", "checked": True}])
    now = rr._controls_now()
    assert [c.get("checked") for c in now] == [True, None] and "checked" not in now[1]
    monkeypatch.setattr(bridge, "page_elements_for_window", lambda handle, **kw: {"elements": [
        {"role": "CheckBox", "name": "同時分享到 Instagram", "checked": None}, {"role": "edit", "name": "a", "value": "b"}]})
    again = rr._controls_read_again("101")
    assert again[0] == {"role": "checkbox", "name": "同時分享到 Instagram", "value": None, "checked": None}
    assert "checked" not in again[1]
