"""P0b (2026-12-01): the remaining ways around the window / account / content / authorization
checks - desktop tools, Share and other outward controls, unnamed controls, menu options, keys,
the click-recovery ladder, uploads, scheduled posts, identity taken from the owner's word.

Acceptance cases C1-C35 of docs/Xiaoyan_Browser_Target_Binding_P0b_Criteria_20261201.md.
Offline: fake windows, processes and pages. No browser is started, no input is sent.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agent import cancellation, safety
from app.browser import runtime_router as rr
from app.browser import task_binding
from app.browser.window_identity import WindowIdentity
from app.safety import action_authorization as aa
from app.safety import outward_controls as oc
from tests.unit.test_browser_target_binding_p0 import (  # noqa: F401 - `desk`, `unattended` are fixtures
    CHROME, FB, POST, as_task, ask_and_say_yes, composer, ctx_of, desk, find_button, in_another_task,
    press, unattended)

IG = "https://www.instagram.com/"
YT = "https://studio.youtube.com/channel/x"


# ---- S1: desktop tools (C1-C5, C35) ---------------------------------------------------------
@pytest.fixture
def desktop(monkeypatch):
    """The desktop worker with fake windows: 500 is Chrome's page window, 600 its file dialog,
    700 Notepad. Every input command is replaced by a counter."""
    from app.desktop import worker

    windows = {"500": {"process_name": "chrome.exe", "class_name": "Chrome_WidgetWin_1", "title": "Facebook - Google Chrome"},
               "600": {"process_name": "chrome.exe", "class_name": "#32770", "title": "開啟"},
               "700": {"process_name": "notepad.exe", "class_name": "Notepad", "title": "筆記"}}
    state = SimpleNamespace(front="500", working="", sent=[])
    monkeypatch.setattr(worker.win, "window_info", lambda h: dict(windows.get(str(h), {})))
    monkeypatch.setattr(worker.win, "get_foreground", lambda: {"window_handle": state.front, **windows.get(state.front, {})})
    monkeypatch.setattr(worker.win, "exists", lambda h: str(h) in windows)
    monkeypatch.setattr(worker, "working_window", lambda: {"handle": state.working} if state.working else {})
    monkeypatch.setattr(worker, "_working_window_in_front", lambda: None)
    for name in ("type_text", "set_text", "press_key", "click", "drag", "scroll"):
        monkeypatch.setitem(worker._COMMANDS, name,
                            lambda payload, _n=name: state.sent.append(_n) or {"success": True, "verified": False})
    state.worker = worker
    return state


@pytest.mark.parametrize("command,payload", [
    ("click", {"target_ref": "d1", "revision": 1}), ("drag", {"target_ref": "d1"}),
    ("type_text", {"text": "你好"}), ("set_text", {"text": "你好"}),
    ("press_key", {"key": "Enter"}), ("press_key", {"key": "Ctrl+Enter"}), ("press_key", {"key": "space"}),
])
def test_C1_C2_C3_desktop_input_is_never_sent_into_a_browser_page(desktop, command, payload):
    desktop.worker._REGISTRY._window_handle = "500"
    out = desktop.worker.execute(command, payload)
    assert not out["success"] and out["error_type"] == "use_browser_tools" and not desktop.sent
    assert "browser_click" in out["error_message"]


def test_C2_the_working_window_being_a_browser_is_enough(desktop):
    desktop.front, desktop.working = "700", "500"       # Notepad in front, the task works in Chrome
    assert desktop.worker.execute("type_text", {"text": "x"})["error_type"] == "use_browser_tools"
    desktop.front, desktop.working = "500", "700"       # and the other way round: keys go to the front
    assert desktop.worker.execute("press_key", {"key": "Enter"})["error_type"] == "use_browser_tools"
    assert not desktop.sent


@pytest.mark.parametrize("key", ["media_play_pause", "volume_up", "volume_mute", "media_next", "Win+D"])
def test_C4_system_keys_are_not_input_into_a_page(desktop, key):
    assert desktop.worker.execute("press_key", {"key": key})["success"] and desktop.sent == ["press_key"]


# P0f F3 (docs/Xiaoyan_Browser_P0f_Criteria_20261202.md) supersedes C4 for these two: Win+R
# opens the Run box and Win opens Start, from either of which a browser can be started at
# an address - outside every browser check.
@pytest.mark.parametrize("key", ["Win+R", "win"])
def test_C4_superseded_by_P0f_F3_a_launcher_key_is_not_pressed(desktop, key):
    out = desktop.worker.execute("press_key", {"key": key})
    assert not out["success"] and out["error_type"] == "switch_or_launch_key" and desktop.sent == []


def test_C5_other_programs_are_untouched_and_the_browsers_own_file_dialog_is_not_typed_into(desktop):
    desktop.front = desktop.working = "700"
    desktop.worker._REGISTRY._window_handle = "700"
    for command in ("click", "type_text", "press_key", "set_text"):
        assert desktop.worker.execute(command, {"key": "Enter", "text": "x", "target_ref": "d1"})["success"]
    # P0f F2 / F6 supersede C5 here: a path typed into the browser's own file dialog hands a
    # file to a website with no check of the file, the window or the account.
    desktop.front = desktop.working = "600"
    desktop.worker._REGISTRY._window_handle = "600"
    out = desktop.worker.execute("type_text", {"text": r"C:\clip.mp4"})
    assert not out["success"] and out["error_type"] == "use_browser_tools"
    desktop.front = "500"
    assert desktop.worker.execute("scroll", {"direction": "down"})["success"], "scrolling is looking"
    assert len(desktop.sent) == 5


def test_C35_another_task_cannot_reach_the_page_through_the_desktop_while_a_post_runs(desk, desktop):
    desk.add("500", pid=11)
    as_task("c-poster")
    find_button()
    out = in_another_task("c-other", lambda: desktop.worker.execute("press_key", {"key": "Enter"}))
    assert out["error_type"] == "use_browser_tools" and not desktop.sent and not desk.clicks


# ---- S2: outward controls (C6-C14) ----------------------------------------------------------
def test_which_controls_are_outward():
    k = oc.kind_of
    assert [k(n, "button") for n in ("分享", "Share", "發佈", "立即分享", "送出", "刪除", "公開")] == [oc.PUBLISH] * 7
    assert k("讚", "button") == oc.LIKE and k("追蹤", "button") == oc.ACT and k("封鎖王小明", "menuitem") == oc.ACT
    assert k("留言", "button") == "" and k("留言", "button", typed=True) == oc.SEND
    assert k("", "button") == "" and k("", "button", typed=True) == oc.UNNAMED
    for name, role in (("下一步", "button"), ("建立貼文", "button"), ("留言……", "edit"), ("貼文", "link"),
                       ("王小明 分享了一則房地產貼文", "link"), ("儲存", "button")):
        assert k(name, role, typed=True) == "", (name, role)


def _press_setup(desk, monkeypatch, *, url=FB, name="分享", role="button"):
    desk.add("101", pid=11, url=url)
    task = as_task("c-press")
    assert rr._ensure_normal_window()["ok"]
    monkeypatch.setattr(rr, "_name_of_target", lambda payload: name)
    monkeypatch.setattr(rr, "_target_role", lambda payload: role)
    monkeypatch.setattr(safety, "_click_target_label", lambda tool, params: name)
    return task


def _click():
    return rr._existing_uia_execute("act_by_ref", {"act": "click", "target_ref": "b9", "revision": 1})


def test_C6_C7_instagrams_share_needs_a_yes_that_names_the_account(desk, monkeypatch):
    task = _press_setup(desk, monkeypatch, url=IG)
    out = _click()
    assert not out["success"] and out["error_type"] == "not_authorized" and not desk.clicks
    verdict = safety.evaluate("browser_click", {"target_ref": "b9"})
    assert verdict["requires_confirmation"] and verdict["reason"] == "commit_button_click"
    for part in ("Instagram", "王經理", "分享", POST[:20]):
        assert part in verdict["summary"], (part, verdict["summary"])
    aa.grant(task, verdict["authorization"], source="owner_confirmation")
    assert _click()["success"] and len(desk.clicks) == 1
    assert desk.clicks[0][1].get("outward") is True, "an outward press is marked: it is never pressed again"
    assert aa.usable(task, aa.PRESS) is None and not _click()["success"] and len(desk.clicks) == 1


def test_C8_C9_a_comment_button_sends_only_after_this_task_typed(desk, monkeypatch):
    task = _press_setup(desk, monkeypatch, name="留言")
    desk.page("101", text="")                                   # nothing waits in any field
    assert _click()["success"] and len(desk.clicks) == 1, "with nothing typed it opens the box"
    rr._note_task_input(task, "type", {"text": "謝謝你的留言"})
    out = _click()
    assert not out["success"] and out["error_type"] == "not_authorized" and len(desk.clicks) == 1
    assert safety.evaluate("browser_click", {"target_ref": "b9"})["requires_confirmation"]


def test_C10_C11_a_control_with_no_name_after_typing_may_be_the_send(desk, monkeypatch):
    task = _press_setup(desk, monkeypatch, name="")
    desk.page("101", text="")                                   # nothing waits in any field
    assert _click()["success"] and len(desk.clicks) == 1, "an icon pressed with nothing typed is an ordinary click"
    rr._note_task_input(task, "act_by_ref", {"text": "謝謝你的留言"})
    out = _click()
    assert not out["success"] and out["error_type"] == "not_authorized" and len(desk.clicks) == 1
    verdict = safety.evaluate("browser_click", {"target_ref": "b9"})
    assert verdict["requires_confirmation"] and oc.UNNAMED_LABEL in verdict["summary"]


def test_what_was_typed_stops_waiting_after_a_send_or_on_another_page(desk, monkeypatch):
    task = _press_setup(desk, monkeypatch, name="留言")
    desk.page("101", text="")                                   # the page itself holds nothing
    rr._note_task_input(task, "type", {"text": "謝謝"})
    assert task_binding.has_unsent(task)
    rr._note_task_input(task, "open_url", {"url": FB})
    assert not task_binding.has_unsent(task) and _click()["success"]


def test_C12_choosing_an_outward_menu_item_is_pressing_it(desk, monkeypatch):
    task = _press_setup(desk, monkeypatch)
    chosen: list = []
    monkeypatch.setattr(rr, "_select_target", lambda handle, payload: chosen.append(payload) or {"success": True})
    monkeypatch.setattr(rr, "_set_field_target", lambda handle, payload: chosen.append(payload) or {"success": True})
    for action, payload in (("select_option", {"target_ref": "m1", "label": "立即分享"}),
                            ("set_field", {"target_ref": "m1", "value": "刪除貼文"})):
        out = rr._existing_uia_execute(action, payload)
        assert not out["success"] and out["error_type"] == "not_authorized", (action, out)
    assert not chosen
    assert rr._existing_uia_execute("select_option", {"target_ref": "m1", "label": "台北市"})["success"]
    assert safety.evaluate("browser_select_option", {"target_ref": "m1", "label": "立即分享"})["requires_confirmation"]
    assert task  # the question for it comes from the same decision as a click


def test_C13_C14_a_like_needs_its_own_yes_or_a_reply_list_that_included_likes(desk, monkeypatch):
    task = _press_setup(desk, monkeypatch, name="讚")
    assert _click()["error_type"] == "not_authorized" and not desk.clicks
    aa.grant_reply_list(task, "facebook", "王經理", ["謝謝！"], like=False)
    assert not _click()["success"], "a list approved without likes covers none"
    aa.grant_reply_list(task, "facebook", "王經理", ["謝謝！", "不客氣"], like=True)
    assert _click()["success"] and len(desk.clicks) == 1
    assert aa.usable(task, aa.REPLY).uses_left == 2, "a like does not use up a reply"
    desk.page("101", account="範例房屋示範店")
    assert _click()["error_type"] == "wrong_account" and len(desk.clicks) == 1
    desk.page("101")
    assert _click()["success"] and len(desk.clicks) == 2
    assert _click()["error_type"] == "authorization_spent", "one like for each approved reply"


def test_a_reply_list_never_covers_a_delete_a_follow_or_a_payment(desk, monkeypatch):
    task = _press_setup(desk, monkeypatch, name="刪除")
    aa.grant_reply_list(task, "facebook", "王經理", ["謝謝！"], like=True)
    rr._note_task_input(task, "type", {"text": "謝謝！"})
    assert _click()["error_type"] == "not_authorized" and not desk.clicks
    for name, kind in (("刪除", oc.PUBLISH), ("追蹤", oc.ACT), ("確認付款", oc.PUBLISH)):
        assert aa.REPLY not in rr.outward_kinds(kind, name)
    assert aa.REPLY in rr.outward_kinds(oc.SEND, "留言")


# ---- S3: keys (C15-C18) ---------------------------------------------------------------------
def _focus(monkeypatch, **f):
    from app.browser import windows_uia_bridge as bridge

    focus = {"available": True, "role": "edit", "name": "建立貼文", "value": POST, **f}
    monkeypatch.setattr(bridge, "focused_value", lambda h=None: dict(focus))
    sent: list = []
    monkeypatch.setattr(rr.uia, "press", lambda key: sent.append(key) or {"success": True})
    return sent


@pytest.mark.parametrize("key,focus", [
    ("Ctrl+Enter", {}), ("ctrl+enter", {"role": "document", "name": "", "value": ""}),
    ("Enter", {"role": "button", "name": "發佈", "value": ""}), ("space", {"role": "button", "name": "分享", "value": ""}),
    ("Enter", {"role": "edit", "name": "建立貼文"}), ("Enter", {"role": "edit", "name": "傳送訊息給王小明", "value": "在嗎"}),
])
def test_C15_C16_C17_keys_that_send_or_press_need_the_same_authorization(desk, monkeypatch, key, focus):
    desk.add("101", pid=11)
    as_task("c-key")
    assert rr._ensure_normal_window()["ok"]
    sent = _focus(monkeypatch, **focus)
    assert rr.key_would_send("101", key) is not None
    out = rr.execute("press_key", {"key": key})
    assert not out["success"] and out["error_type"] == "not_authorized" and not sent
    assert safety.evaluate("browser_press_key", {"key": key})["requires_confirmation"]


@pytest.mark.parametrize("key,focus", [
    ("Shift+Enter", {}), ("Enter", {"name": "搜尋 Facebook", "value": "房地產"}), ("Enter", {"value": ""}),
    ("Enter", {"role": "button", "name": "下一步", "value": ""}), ("Tab", {}), ("a", {}),
])
def test_C18_keys_that_send_nothing_go_through(desk, monkeypatch, key, focus):
    desk.add("101", pid=11)
    as_task("c-key2")
    assert rr._ensure_normal_window()["ok"]
    sent = _focus(monkeypatch, **focus)
    assert rr.key_would_send("101", key) is None
    assert rr.execute("press_key", {"key": key})["success"] and sent == [key]


def test_a_key_with_a_yes_is_pressed_once(desk, monkeypatch):
    desk.add("101", pid=11)
    task = as_task("c-key3")
    assert rr._ensure_normal_window()["ok"]
    sent = _focus(monkeypatch)
    verdict = safety.evaluate("browser_press_key", {"key": "Ctrl+Enter"})
    assert "王經理" in verdict["summary"] and "ctrl+enter" in verdict["summary"].lower()
    aa.grant(task, verdict["authorization"], source="owner_confirmation")
    assert rr.execute("press_key", {"key": "Ctrl+Enter"})["success"] and sent == ["Ctrl+Enter"]
    assert rr.execute("press_key", {"key": "Ctrl+Enter"})["error_type"] in ("authorization_spent", "authorization_void")


# ---- S4 / S5: no second way, no second press (C19, C20, C32) ---------------------------------
def test_C19_an_outward_press_that_changed_nothing_is_not_pressed_again(monkeypatch):
    from app.browser import visible_click_recovery as vcr
    from tests.unit.test_uia_click_verification import _patch

    _patch(monkeypatch, ["Instagram - Google Chrome"])           # the title never changes
    tried: list = []
    monkeypatch.setattr(vcr, "recover", lambda *a, **k: tried.append(1) or {
        "verified": False, "recovered": False, "verification_evidence": [], "recovery_attempts": [],
        "strategy_used": "", "initial_error": "no_effect", "final_error": "no_effect"})
    cand = {"clickable_point": [329, 154], "name": "立即分享", "role": "link", "bounds": [300, 140, 360, 170],
            "candidate_id": "wc1"}
    rr._click_accessibility_candidate("111", dict(cand), {})
    assert tried == [1], "an ordinary link that did nothing may be tried another way"
    out = rr._click_accessibility_candidate("111", dict(cand), {"outward": True})
    assert tried == [1] and out["verified"] is False, "an outward one is not"


def test_C20_what_the_runtime_cannot_do_is_not_done_another_way_on_a_platform(desk, monkeypatch):
    desk.add("101", pid=11)
    as_task("c-way")
    assert rr._ensure_normal_window()["ok"]
    handed: list = []
    monkeypatch.setattr(rr, "_cdp_available", lambda: True)
    monkeypatch.setattr(rr.worker_service, "execute", lambda *a, **k: handed.append(a) or {"success": True})
    monkeypatch.setattr(rr, "_set_field_target", lambda handle, payload: None)      # e.g. a check box
    out = rr._existing_uia_execute("set_field", {"target_ref": "c1", "value": True})
    assert not out["success"] and out["error_type"] == "needs_richer_page_access" and not handed
    desk.windows["101"]["url"] = "https://forms.example.org/f"                      # not a platform with accounts
    assert rr._existing_uia_execute("set_field", {"target_ref": "c1", "value": True})["success"] and len(handed) == 1


def test_C32_the_local_action_loop_presses_no_outward_control(desk, monkeypatch):
    from app.browser import action_loop
    from app.browser.accessibility_backends import uia_backend
    from app.desktop import input_controller

    desk.add("101", pid=11)
    as_task("c-local")
    assert rr._ensure_normal_window()["ok"]
    pressed: list = []
    monkeypatch.setattr(uia_backend, "available", lambda: True)
    monkeypatch.setattr(uia_backend, "invoke", lambda *a, **k: pressed.append(k) or {"success": True})
    monkeypatch.setattr(input_controller, "click_screen", lambda *a, **k: pressed.append(a) or {"success": True})
    out = action_loop.act("101", {"name": "發佈", "role": "button", "source": "uia", "clickable_point": [5, 5]})
    assert out == {"clicked": False, "method": "refused", "reason": "outward_control_needs_authorization"}
    assert not pressed
    assert action_loop.act("101", {"name": "房市週報 第 12 集", "role": "link", "source": "uia"})["clicked"]


# ---- S6: uploads (C21-C23) ------------------------------------------------------------------
def studio(title="光明街社區導覽", description="週六開放參觀", account="王經理的頻道", audience="公開") -> list[dict]:
    return [{"ref": "a1", "role": "button", "name": f"在想些什麼，{account}？"},
            {"ref": "t1", "role": "edit", "name": "標題", "value": title},
            {"ref": "d1", "role": "edit", "name": "說明", "value": description},
            {"ref": "v1", "role": "button", "name": f"瀏覽權限：{audience}"},
            {"ref": "b1", "role": "button", "name": "發布", "enabled": True, "bounds": [1, 1, 9, 9], "runtime_id": "9.9"}]


def _studio_setup(desk, task: str):
    desk.add("101", pid=11)
    desk.windows["101"]["elements"] = studio()
    as_task(task, "把這支影片上傳並發布")
    return find_button()


def test_C21_a_yes_to_an_upload_does_not_publish_it(desk, tmp_path):
    from app.agent import confirmation, loop

    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"0" * 4096)
    ref = _studio_setup(desk, "c-up")
    verdict = safety.evaluate("browser_upload_file", {"local_path": str(clip)},
                              upload_task={"platform": "facebook", "audience": "公開"})
    assert verdict["requires_confirmation"] and "再問你一次" in verdict["summary"] and "並發布" not in verdict["summary"]
    pending = confirmation.Pending(token_hash="t", conversation_id="c-up", provider_name="p", model="m", messages=[],
                                   pending_calls=[{"id": "1", "name": "browser_upload_file", "arguments": {},
                                                   "authorization": verdict["authorization"], "covers_publish": True}])
    loop._grant_what_was_approved("c-up", pending)
    assert aa.usable("c-up", aa.UPLOAD) is not None and aa.usable("c-up", aa.PUBLISH) is None
    out = press(ref)
    assert not out["success"] and out["error_type"] == "not_authorized" and not desk.clicks
    again = safety.evaluate("browser_commit_action", {"target_ref": ref}, publish_authorized=True)
    assert again["requires_confirmation"], "publishing is asked about on its own"


def test_C22_C23_the_yes_to_publish_covers_every_field_it_named(desk):
    ref = _studio_setup(desk, "c-fields")
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref})
    for part in ("光明街社區導覽", "週六開放參觀", "瀏覽權限：公開", "王經理的頻道"):
        assert part in verdict["summary"], (part, verdict["summary"])
    for change in ({"title": "另一個標題"}, {"description": "週六開放參觀，另加一句"}, {"audience": "不公開"}):
        aa.grant("c-fields", verdict["authorization"], source="owner_confirmation")
        desk.windows["101"]["elements"] = studio(**change)
        out = press(ref)
        assert not out["success"] and out["error_type"] == "content_changed", (change, out)
        desk.windows["101"]["elements"] = studio()
    assert not desk.clicks
    aa.grant("c-fields", verdict["authorization"], source="owner_confirmation")
    final = press(ref)
    # (The stand-in page's texts are too short for the after-press reading to call it
    # verified; what matters here is that it was pressed, once.)
    assert final["executed"] and len(desk.clicks) == 1, final


def test_the_fields_of_a_page_are_hashed_whatever_their_order():
    a = [{"role": "edit", "name": "標題", "value": "甲"}, {"role": "edit", "name": "說明", "value": "乙"}]
    assert aa.fields_digest(a) == aa.fields_digest(list(reversed(a))) != ""
    assert aa.fields_digest(a) != aa.fields_digest([{**a[0], "value": "丙"}, a[1]])
    assert aa.fields_digest([{"role": "button", "name": "發佈"}]) == ""


# ---- S7: scheduled posts (C24-C27) -------------------------------------------------------------
def _booked(desk, task: str, text: str = POST) -> str:
    from app.social import schedule

    aa.confirm("facebook", "王經理")
    post = {"platform": "facebook", "when": "2026-12-20 09:00", "text": text}
    instruction = schedule.instruction_for(post)
    aa.approve_content("facebook", text, account="王經理", source="booking")       # what schedule.book does
    desk.add("101", pid=11)
    as_task(task, instruction)
    return instruction


def test_the_booking_question_shows_the_words_and_its_yes_approves_exactly_them(monkeypatch):
    from datetime import datetime, timezone

    from app.routines import store
    from app.social import schedule

    posts = [{"platform": "facebook", "when": "2099-12-20 09:00", "text": POST}]
    assert POST in schedule.summary(posts) and "原文" in schedule.summary(posts)
    monkeypatch.setattr(schedule, "when_of", lambda when, now=None: datetime(2099, 12, 20, 9, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(store, "create_once", lambda **kw: {"id": 7})
    assert not aa.content_approved("facebook", aa.digest(POST))
    assert len(schedule.book(posts)["booked"]) == 1
    assert aa.content_approved("facebook", aa.digest(POST))
    assert not aa.content_approved("threads", aa.digest(POST)), "approved for that platform only"
    assert not aa.content_approved("facebook", aa.digest(POST + "！"))


def test_C24_C26_a_booked_post_goes_out_once_and_is_never_tried_again(desk, unattended):
    from app.agent import router

    instruction = _booked(desk, "routine-24")
    u = {"original_text": instruction, "target_platform": "facebook", "content_task_level": "publish_content"}
    assert router._routine_post(u) and router._booked_exact_post(u)
    ref = find_button()
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref}, publish_authorized=True)
    assert verdict["allow"] and not verdict["requires_confirmation"]
    assert aa.usable("routine-24", aa.PUBLISH).scope == "booked_post"
    assert press(ref)["success"] and len(desk.clicks) == 1
    assert not aa.content_approved("facebook", aa.digest(POST)), "that approval is used"
    desk.page("101")                                       # the same words in the composer again
    again = safety.evaluate("browser_commit_action", {"target_ref": find_button()}, publish_authorized=True)
    assert not again["allow"] and again["reason"] == "content_not_approved"
    assert not press(find_button())["success"] and len(desk.clicks) == 1
    assert not router._booked_exact_post(u)


def test_C25_a_booked_post_whose_composer_holds_other_words_is_not_posted(desk, unattended):
    _booked(desk, "routine-25")
    desk.page("101", text=POST + " 順便推薦另一個建案")
    ref = find_button()
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref}, publish_authorized=True)
    assert not verdict["allow"] and verdict["reason"] == "content_not_approved"
    assert not press(ref)["success"] and not desk.clicks
    assert aa.content_approved("facebook", aa.digest(POST)), "nothing was attempted: the approval stands"


def test_C27_a_post_written_at_run_time_is_a_draft_never_a_publication(desk, unattended):
    from app.agent import router
    from app.routines import posting

    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11)
    as_task("routine-27", "每天早上九點在 FB 發一篇房地產新聞")
    u = {"original_text": "每天早上九點在 FB 發一篇房地產新聞", "target_platform": "facebook",
         "content_task_level": "publish_content"}
    assert router._routine_post(u) and not router._booked_exact_post(u)
    ref = find_button()
    for authorized in (False, True):                      # whatever the caller claims
        verdict = safety.evaluate("browser_commit_action", {"target_ref": ref}, publish_authorized=authorized)
        assert not (verdict["allow"] and not verdict["requires_confirmation"]), verdict
    assert not press(ref)["success"] and not desk.clicks
    line = posting.booked_line("每天 09:00", "facebook", "房地產新聞")
    assert "不會自己發" in line and "不會再問你" not in line and "草稿" in line


# ---- section 4: identity (C28-C31, C34) -----------------------------------------------------
def test_C31_a_name_on_a_link_of_another_platform_is_not_enough_with_nobody_there():
    aa.confirm("youtube", "王經理的頻道")
    aa.approve_content("youtube", POST)
    page = aa.Context(task="t", window=WindowIdentity("1", 2, 3, CHROME), url=YT,
                      elements=[{"role": "link", "name": "王經理的頻道"}, {"role": "edit", "name": "說明", "value": POST}])
    alone = aa.decide(page, aa.PUBLISH, attended=False)
    assert alone["state"] == aa.REFUSE and alone["reason"] == "account_not_verified"
    asked = aa.decide(page, aa.PUBLISH, attended=True)
    assert asked["state"] == aa.ASK and asked["proposal"]["basis"] == aa.WEAK


def test_C29_what_the_owner_said_is_never_the_evidence():
    aa.confirm("youtube", "王經理的頻道")
    blank = aa.Context(task="t", window=WindowIdentity("1", 2, 3, CHROME), url=YT,
                       elements=[{"role": "button", "name": "帳戶"}, {"role": "edit", "name": "說明", "value": POST}])
    for attended in (True, False):
        d = aa.decide(blank, aa.PUBLISH, attended=attended)
        assert d["state"] == aa.REFUSE and d["reason"] == "account_not_verified", (attended, d)
    named = aa.decide(blank, aa.PUBLISH, attended=True, expected={"name": "王經理的頻道", "named_by_owner": True})
    assert named["state"] == aa.REFUSE, "naming it in the request changes nothing"


def test_C34_switching_between_the_person_and_a_page_in_one_profile_is_caught_at_the_press(desk):
    desk.add("101", pid=11)
    task = as_task("c-switch")
    ref = find_button()
    ask_and_say_yes(task, ref)
    same_window = task_binding.get(task).identity
    desk.page("101", account="好宅日常")                    # same window, same profile, another identity
    assert task_binding.get(task).identity == same_window
    out = press(ref)
    assert out["error_type"] == "wrong_account" and "好宅日常" in out["error_message"] and not desk.clicks


def test_a_weak_yes_does_not_survive_the_owner_leaving():
    aa.confirm("threads", "linmgr")
    avatar = aa.Context(task="t", window=WindowIdentity("1", 2, 3, CHROME), url="https://www.threads.com/",
                        elements=[{"role": "image", "name": "linmgr的大頭貼照"},
                                  {"role": "edit", "name": "新串文", "value": POST}])
    d = aa.decide(avatar, aa.PUBLISH, attended=True)
    aa.grant("t", d["proposal"], source="owner_confirmation")
    assert aa.revalidate(avatar, aa.PUBLISH, attended=True)["ok"]
    assert aa.revalidate(avatar, aa.PUBLISH, attended=False)["reason"] == "account_not_verified"


# ---- revocation and expiry (C33) --------------------------------------------------------------
def test_C33_a_withdrawn_yes_presses_nothing(desk):
    desk.add("101", pid=11)
    task = as_task("c-revoke")
    cancellation.start(task)
    ref = find_button()
    ask_and_say_yes(task, ref)
    cancellation.revoke_publish(task)                       # 「先不要發」
    out = press(ref)
    assert not out["success"] and out["error_type"] == "authorization_revoked" and not desk.clicks


def test_C33_a_new_request_does_not_inherit_a_yes(desk):
    desk.add("101", pid=11)
    task = as_task("c-next")
    ref = find_button()
    ask_and_say_yes(task, ref)
    task_binding.new_request(task)
    aa.new_request(task)
    assert not press(find_button())["success"] and not desk.clicks
    assert ref


def test_an_expired_yes_presses_nothing(desk, monkeypatch):
    desk.add("101", pid=11)
    task = as_task("c-late")
    ref = find_button()
    now = [aa.CLOCK()]
    monkeypatch.setattr(aa, "CLOCK", lambda: now[0])
    ask_and_say_yes(task, ref)
    now[0] += aa.ATTENDED_TTL_S + 5
    assert press(ref)["error_type"] == "authorization_expired" and not desk.clicks


# ---- the boundary itself ------------------------------------------------------------------------
def test_no_press_without_a_bound_authorization_whatever_the_caller_says(desk):
    """The runtime is the boundary: flags a caller passes authorize nothing."""
    desk.add("101", pid=11)
    as_task("c-bypass")
    ref = find_button()
    for payload in ({"target_ref": ref, "authorization_id": "made-up"}, {"target_ref": ref, "publish_authorized": True},
                    {"target_ref": ref, "outward": False, "approved": True}):
        assert rr.execute("commit_action", payload)["error_type"] == "not_authorized"
    assert not desk.clicks


def test_an_authorization_cannot_be_made_from_a_proposal_of_another_window_or_task(desk):
    desk.add("101", pid=11)
    desk.add("202", pid=22, created=2000)
    task = as_task("c-forge")
    ref = find_button()
    real = safety.evaluate("browser_commit_action", {"target_ref": ref})["authorization"]
    forged = {**real, "window": {"hwnd": "202", "pid": 22, "created": 2000, "exe": CHROME}}
    aa.grant(task, forged, source="owner_confirmation")
    assert press(ref)["error_type"] == "window_changed" and not desk.clicks
    assert aa.grant("someone-else", real, source="owner_confirmation") is None
    assert ctx_of and composer


# ---- found in self-review ---------------------------------------------------------------------
def test_a_link_named_by_what_it_leads_to_is_not_an_outward_control():
    k = oc.kind_of
    # (A short name stays a control whatever its role: 12 characters or fewer is asked about.)
    for name in ("Like a Rolling Stone - 官方 MV", "如何刪除帳號的完整教學與注意事項", "分享你的看屋心得給大家和朋友們"):
        assert k(name, "link") == "" and k(name, "listitem") == "", name
    assert k("刪除貼文", "link") == oc.PUBLISH and k("分享", "link") == oc.PUBLISH
    assert k("讚", "link") == "" and k("讚", "button") == oc.LIKE, "a like is a button, not a link's title"


def test_typing_into_a_search_box_leaves_nothing_waiting_to_be_sent(desk, monkeypatch):
    task = _press_setup(desk, monkeypatch, name="")
    desk.page("101", text="")
    # The search box holds what was typed there; that is not text waiting to be sent.
    desk.windows["101"]["elements"].append({"ref": "s1", "role": "edit", "name": "搜尋 Facebook", "value": "房地產"})
    monkeypatch.setattr(rr, "_name_of_target", lambda payload: "搜尋 Facebook" if payload.get("text") else "")
    rr._note_task_input(task, "act_by_ref", {"target_ref": "s1", "text": "房地產"})
    assert not task_binding.has_unsent(task) and not rr._text_waits_on_the_page() and _click()["success"]


def test_enter_with_an_unreadable_focus_after_typing_is_not_pressed(desk, monkeypatch):
    desk.add("101", pid=11)
    task = as_task("c-blind")
    assert rr._ensure_normal_window()["ok"]
    sent = _focus(monkeypatch, available=False, role="", name="", value="")
    assert rr.execute("press_key", {"key": "Enter"})["success"] and sent == ["Enter"]
    rr._note_task_input(task, "type", {"text": "謝謝你的留言"})
    out = rr.execute("press_key", {"key": "Enter"})
    assert not out["success"] and out["error_type"] == "not_authorized" and sent == ["Enter"]


def test_the_question_for_a_like_is_not_skipped_by_a_list_without_likes(desk, monkeypatch):
    task = _press_setup(desk, monkeypatch, name="讚")
    aa.grant_reply_list(task, "facebook", "王經理", ["謝謝！"], like=False)
    assert safety.evaluate("browser_click", {"target_ref": "b9"})["requires_confirmation"]
    aa.grant_reply_list(task, "facebook", "王經理", ["謝謝！"], like=True)
    assert not safety.evaluate("browser_click", {"target_ref": "b9"})["requires_confirmation"]


def test_a_desktop_click_on_another_programs_control_is_not_about_the_browser_in_front(desktop):
    desktop.front, desktop.working = "500", ""
    desktop.worker._REGISTRY._window_handle = "700"         # the snapshot was of Notepad
    assert desktop.worker.execute("click", {"target_ref": "d1", "revision": 1})["success"]
    assert desktop.worker.execute("press_key", {"key": "Enter"})["error_type"] == "use_browser_tools"


# ---- found by the evaluation harness's own development cases (2026-12-01) -------------------
def test_the_yes_to_a_reply_list_is_for_the_account_its_question_named(desk):
    """The owner spoke of 「粉專」 and named no page, so the account in the question was read
    off the page. The yes arrives as a new request - no window is bound yet, the page cannot
    be read again - and the approved list was refused as 「不知道要用哪個帳號」."""
    from app.social import replies
    from app.tools import social

    desk.add("101", pid=11)
    task = as_task("r-named", "幫我回覆粉專上的留言")
    assert rr.execute("snapshot", {})["success"]
    plan = {"platform": "facebook", "replies": [{"to": "a", "text": "謝謝你來逛市集，下次見！"}]}
    verdict = safety.evaluate("social_reply_plan", plan)
    assert verdict["allow"] and verdict["requires_confirmation"] and "王經理" in verdict["summary"]
    # The answer: a new request, then the paused call runs.
    task_binding.new_request(task)
    aa.new_request(task)
    assert task_binding.get(task) is None
    out = social._reply_plan({"platform": "facebook", "replies": plan["replies"], "like": False})
    assert out.success, out
    listed = aa.usable(task, aa.REPLY)
    assert listed is not None and listed.account == "王經理" and listed.uses_left == 1
    # Another conversation, another platform, or an old question: nothing is taken from it.
    assert replies.named_in_question("someone-else", "facebook") == ""
    assert replies.named_in_question(task, "threads") == ""


def test_a_named_account_is_still_checked_against_the_page_at_the_press(desk):
    from app.tools import social

    desk.add("101", pid=11)
    task = as_task("r-named-2", "幫我回覆粉專上的留言")
    rr.execute("snapshot", {})
    plan = {"platform": "facebook", "replies": [{"to": "a", "text": "謝謝你來逛市集，下次見！"}]}
    assert safety.evaluate("social_reply_plan", plan)["requires_confirmation"]
    task_binding.new_request(task)
    aa.new_request(task)
    assert social._reply_plan({"platform": "facebook", "replies": plan["replies"], "like": False}).success
    # By the time of the press the page shows another account: nothing is sent.
    desk.page("101", account="範例房屋示範店", text="謝謝你來逛市集，下次見！", button="留言")
    rr.execute("snapshot", {})
    out = rr.execute("act_by_ref", {"act": "click", "target_ref": "b1", "revision": 1})
    assert not out["success"] and out["error_type"] == "wrong_account" and not desk.clicks


# ---- addendum A (B17): text already waiting in a field ---------------------------------------
def test_C36_a_comment_typed_in_the_last_request_is_not_sent_by_a_plain_click_in_the_next(desk, monkeypatch):
    task = _press_setup(desk, monkeypatch, name="留言")
    desk.page("101", text="")
    rr._note_task_input(task, "type", {"text": "謝謝你的留言"})
    desk.page("101", text="謝謝你的留言")                        # the page now holds what was typed
    # The next request: the 「this task typed」 mark is gone with the request.
    task_binding.new_request(task)
    aa.new_request(task)
    assert rr._ensure_normal_window()["ok"] and not task_binding.has_unsent(task)
    out = _click()
    assert not out["success"] and out["error_type"] == "not_authorized" and not desk.clicks
    verdict = safety.evaluate("browser_click", {"target_ref": "b9"})
    assert verdict["requires_confirmation"] and "謝謝你的留言" in verdict["summary"]


@pytest.mark.parametrize("name", ["", "留言", "傳送", "回覆"])
def test_C37_text_nobody_here_typed_still_waits_to_be_sent(desk, monkeypatch, name):
    task = _press_setup(desk, monkeypatch, name=name)            # the page was read with the text in it
    assert not task_binding.has_unsent(task) and rr._text_waits_on_the_page()
    out = _click()
    assert not out["success"] and out["error_type"] == "not_authorized" and not desk.clicks


@pytest.mark.parametrize("name", ["", "留言", "回覆"])
def test_C38_with_every_field_empty_these_are_ordinary_clicks(desk, monkeypatch, name):
    _press_setup(desk, monkeypatch, name=name)
    desk.page("101", text="")
    desk.windows["101"]["elements"].append({"ref": "s1", "role": "edit", "name": "搜尋", "value": "房地產"})
    assert not rr._text_waits_on_the_page()
    assert _click()["success"] and len(desk.clicks) == 1


def test_text_waiting_changes_nothing_off_the_platforms_with_accounts(desk, monkeypatch):
    _press_setup(desk, monkeypatch, url="https://example.org/form", name="傳送")
    assert rr._text_waits_on_the_page() and _click()["success"] and len(desk.clicks) == 1
