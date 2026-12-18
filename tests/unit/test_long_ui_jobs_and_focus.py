"""A Google Form, measured live (2026-10-15).

- The six-question form used all 16 rounds one click or keystroke at a time and
  stopped half done: a job that keeps moving now gets more rounds (up to 16 more).
- Every focused page field read 「focus_outside_target」: the nearest UIA handle in
  Chrome is its page child window, never the browser window callers name.
- Ctrl+A with the cursor on the page itself selected the whole form.
"""

from __future__ import annotations

from app.agent import loop
from app.browser import existing_browser_executor as ex
from app.browser import windows_uia_bridge as bridge


def _st(tool, ok=True):
    return {"tool": tool, "success": ok}


def test_a_job_that_keeps_acting_keeps_going():
    steps = [_st("browser_click"), _st("browser_type"), _st("browser_snapshot"),
             _st("browser_click"), _st("browser_type"), _st("browser_press_key")]
    assert loop._keeps_making_progress(steps)


def test_only_looking_is_not_progress():
    steps = [_st("browser_snapshot"), _st("browser_read_page"), _st("browser_find_candidates"),
             _st("browser_snapshot"), _st("browser_observe_visual"), _st("browser_get_url")]
    assert not loop._keeps_making_progress(steps)


def test_failing_actions_are_not_progress():
    steps = [_st("browser_click", False), _st("browser_type", False), _st("browser_click"),
             _st("browser_type", False), _st("browser_click", False), _st("browser_type")]
    assert not loop._keeps_making_progress(steps)


def test_the_extension_is_bounded():
    assert loop.STEP_EXTENSION > 0
    assert loop.MAX_STEPS_DEFAULT + loop.STEP_EXTENSION_MAX <= 48


def test_the_owning_window_is_the_top_level_one(monkeypatch):
    class _El:
        CurrentNativeWindowHandle = 18354670      # Chrome_RenderWidgetHostHWND

    import ctypes

    class _U32:
        @staticmethod
        def GetAncestor(h, flag):
            assert flag == 2                      # GA_ROOT
            return 8259544

    monkeypatch.setattr(ctypes, "windll", type("W", (), {"user32": _U32})(), raising=False)
    assert bridge._owning_window(_El()) == 8259544


def test_typing_with_the_cursor_on_the_page_is_refused(monkeypatch):
    sent = []
    monkeypatch.setattr(bridge, "focused_value",
                        lambda w: {"available": True, "role": "document", "editable": False})
    monkeypatch.setattr(ex.keyboard, "press_key", lambda k: sent.append(k) or True)
    monkeypatch.setattr(ex.keyboard, "send_text", lambda t, interval=0.0, window=None: sent.append(t) or len(t))
    r = ex.type_text("2026 歲末聖誕派對報名表", window=123)
    assert r["success"] is False and r["error_type"] == "cursor_not_in_field"
    assert sent == [], "no Ctrl+A over the whole page, no stray text"


def _same_field(monkeypatch, sent, *, typed=None):
    """The focus stays in one field (R) the whole time; typing goes through the guarded send."""
    monkeypatch.setattr(bridge, "focused_identity", lambda w: {"available": True, "runtime_id": "R"})
    monkeypatch.setattr(bridge, "focus_is", lambda w, rid: "" if rid == "R" else "focus_moved")
    monkeypatch.setattr(bridge, "value_of", lambda h, rid: {"available": True, "value": ""})
    monkeypatch.setattr(ex.keyboard, "send_text_guarded",
                        lambda t, interval=0.0, window=None, guard=None:
                        (sent.append(t) or (len(t) if typed is None else typed),
                         "" if typed is None else "another_window_in_front"))


def test_a_rich_editor_with_an_unlisted_role_is_still_typed_into(monkeypatch):
    sent = []
    seen = iter([{"available": True, "role": "group", "editable": False},
                 {"available": True, "role": "group", "editable": False, "value": ""}])
    monkeypatch.setattr(bridge, "focused_value", lambda w: next(seen))
    monkeypatch.setattr(ex.keyboard, "press_key", lambda k: sent.append(k) or True)
    _same_field(monkeypatch, sent)
    r = ex.type_text("hello", window=123)
    assert r["success"] is True and "hello" in sent


def test_a_form_built_in_the_browser_is_not_a_file_claim():
    from app.agent import completion_claim as c

    assert not c.claims_a_file("BOSS，我已在瀏覽器建立好表單，並幫您陸續建立了題目")
    assert not c.claims_a_file("已經幫你建立好 Google 試算表了")
    assert c.claims_a_file("已經幫你做好報名表了，存在桌面")
    assert c.claims_a_file("已經幫你做成 Excel 檔了")


def test_a_gate_can_send_the_model_back_on_the_last_round_when_the_turn_grows():
    import inspect

    src = inspect.getsource(loop._drive)
    assert src.count("round_i < round_limit - 1") == 1 and src.count("_more_rounds()") >= 9


def test_a_reply_that_leaves_asked_work_undone_is_noticed():
    from app.agent import completion_claim as c

    assert c.admits_work_left("但因表單編輯器的題目格式切換受阻，剩下的「小朋友姓名、家長姓名」建議直接由您接續")
    assert c.admits_work_left("導致剩下的「家長電話」與「備註」卡住無法繼續自動輸入。")
    assert not c.admits_work_left("表單已經建好，六個欄位都在，網址如下。")
    assert not c.admits_work_left("剩下的需要你先登入 Google 帳號。")


def test_typing_with_the_focus_on_a_button_is_refused(monkeypatch):
    sent = []
    monkeypatch.setattr(bridge, "focused_value",
                        lambda w: {"available": True, "role": "button", "editable": False})
    monkeypatch.setattr(ex.keyboard, "press_key", lambda k: sent.append(k) or True)
    monkeypatch.setattr(ex.keyboard, "send_text", lambda t, interval=0.0, window=None: sent.append(t) or len(t))
    r = ex.type_text("家長電話", window=123)
    assert r["error_type"] == "cursor_not_in_field" and sent == []


def test_a_uia_text_field_reaches_the_model_with_what_it_holds():
    from app.browser import page_accessibility_service as pas

    groups, _ = pas.group_elements([
        {"ref": "page:0:31", "role": "edit", "name": "表單標題", "value": "未命名表單"},
        {"ref": "page:0:69", "role": "edit", "name": "問題", "value": ""},
        {"ref": "page:0:23", "role": "button", "name": "新增問題"}])
    forms = groups["forms"]
    assert [f["name"] for f in forms] == ["表單標題", "問題"]
    assert forms[0]["value"] == "未命名表單" and "value" not in forms[1]


def test_both_groupings_take_the_same_field_roles():
    from app.browser import page_accessibility_service as pas
    from app.tools import browser as tools

    assert tools._GROUP_ROLES["forms"] <= pas._GROUP_ROLES["forms"]


def test_a_key_pressed_between_edits_is_not_a_loop():
    import inspect

    src = inspect.getsource(loop._drive)
    assert "repeats_since_progress[sig] >= LOOP_REPEAT_LIMIT" in src
    assert "seen_signatures[sig] >= 2 * LOOP_REPEAT_LIMIT" in src


def test_the_wrap_up_never_hands_the_clicking_back():
    assert "不要教使用者自己點" in loop._WRAPUP_DIRECTIVE


def _fill(monkeypatch, typed, focus_on_target=True):
    from app.browser import runtime_router as rr

    monkeypatch.setattr(rr, "_OBS", {"revision": 4, "fused_elements": [
        {"source": "uia", "ref": "page:0:31", "role": "edit", "name": "表單標題"}]})
    monkeypatch.setattr(rr.uia, "focus", lambda h: {"foreground": True})
    monkeypatch.setattr(rr.uia, "verify_foreground", lambda h: {"foreground": True})
    monkeypatch.setattr(bridge, "set_page_element_value",
                        lambda h, t, text: {"success": False, "error": "value_verification_failed",
                                            "focus_on_target": focus_on_target})
    monkeypatch.setattr(ex, "type_text", lambda text, window=None, **kw: typed)
    return rr._fill_target("123", {"target_ref": "page:0:31", "revision": 4,
                                   "text": "2026歲末聖誕派對報名表"})


def test_no_hand_typing_when_the_cursor_did_not_reach_the_field(monkeypatch):
    """A rich editor can ignore SetFocus; typing then would land in the last field."""
    r = _fill(monkeypatch, {"success": True, "verified": True}, focus_on_target=False)
    assert not r.get("success")


def test_a_field_that_ignores_a_written_value_is_typed_into(monkeypatch):
    r = _fill(monkeypatch, {"success": True, "verified": True})
    assert r["success"] and r["verified"] and "focused_then_typed" in r["verification_evidence"]


def test_typing_that_cannot_be_read_back_is_said_as_unconfirmed(monkeypatch):
    r = _fill(monkeypatch, {"success": True, "verified": False})
    assert r["success"] and r["verified"] is False
    assert r["verification_evidence"] == ["focused_then_typed"]


def test_typing_refused_by_the_field_check_is_a_failure(monkeypatch):
    r = _fill(monkeypatch, {"success": False, "error_type": "cursor_not_in_field"})
    assert not r.get("success")


def test_the_tool_says_unconfirmed_typing_plainly(monkeypatch):
    from app.tools import browser as tools

    monkeypatch.setattr(tools.runtime_router, "execute", lambda a, p, timeout=0: {
        "success": True, "verified": False, "verification_evidence": ["focused_then_typed"]})
    r = tools._type({"text": "家長電話", "target_ref": "page:0:69"})
    # Never 「it is in that field, no need to type again」 when it was not read back (G5, 2026-11-30).
    assert r.success and r.verified is False and "不確定" in r.summary and "不要直接重打" in r.summary


def test_a_turn_that_keeps_moving_gets_more_time():
    import inspect

    src = inspect.getsource(loop._drive)
    assert "TURN_TIME_EXTENSION_MAX_S" in src and "_keeps_making_progress(steps)" in src
    assert 0 < loop.TURN_TIME_EXTENSION_MAX_S <= loop.PROVIDER_HARD_LIMIT_S


def test_a_sentence_about_the_browser_is_not_a_file_claim():
    from app.agent import completion_claim as c

    reply = "報告 BOSS，我已在瀏覽器開啟 Google Forms 並建立「2026 歲末聖誕派對報名表」。\n\n目前進度如下"
    assert not c.claims_a_file(reply)
    assert c.claims_a_file("表單連結在下面。另外已經幫你做成 Excel 檔了。")


def test_typing_stops_when_another_window_comes_to_the_front(monkeypatch):
    sent = []
    monkeypatch.setattr(bridge, "focused_value",
                        lambda w: {"available": True, "role": "edit", "editable": True})
    monkeypatch.setattr(ex.keyboard, "press_key", lambda k: True)
    _same_field(monkeypatch, sent, typed=3)
    r = ex.type_text("請分析台灣房市", window=123)
    assert r["success"] is False and r["error_type"] == "focus_moved_away"


def test_no_typing_when_the_focus_is_in_another_window(monkeypatch):
    sent = []
    monkeypatch.setattr(bridge, "focused_value",
                        lambda w: {"available": False, "reason": "focus_outside_target"})
    monkeypatch.setattr(ex.keyboard, "press_key", lambda k: sent.append(k) or True)
    monkeypatch.setattr(ex.keyboard, "send_text",
                        lambda t, interval=0.0, window=None: sent.append(t) or len(t))
    r = ex.type_text("請分析台灣房市", window=123)
    assert r["error_type"] == "focus_not_in_browser" and sent == []


def test_the_address_is_not_typed_when_the_browser_lost_the_front(monkeypatch):
    sent = []
    monkeypatch.setattr(ex, "_browser_still_in_front", lambda h: False)
    monkeypatch.setattr(ex.keyboard, "press_key", lambda k: sent.append(k) or True)
    monkeypatch.setattr(ex.keyboard, "send_text", lambda t, interval=0.0, window=None: sent.append(t) or len(t))
    assert ex._type_in_omnibox("https://forms.new", 123) is False and sent == []


def test_a_click_on_a_target_no_longer_on_screen_is_not_redirected(monkeypatch):
    from app.browser import runtime_router as rr

    monkeypatch.setattr(rr, "_OBS", {"revision": 7, "fused_elements": [],
                                     "targets": [{"id": "v3", "label": "別的影片", "bounds": [0, 0, 9, 9]}]})
    monkeypatch.setattr(rr, "_CANDIDATES", {})
    r = rr._click_target("123", {"target_id": "v9"})
    assert r["error_type"] == "stale_element_ref", "it clicked a target the model never chose"


def test_a_fill_without_a_revision_is_held_to_the_read_the_model_saw(monkeypatch):
    from app.browser import runtime_router as rr

    monkeypatch.setattr(rr, "_OBS", {"revision": 5, "fused_elements": [
        {"source": "uia", "ref": "page:0:31", "role": "edit", "name": "表單標題"}]})
    monkeypatch.setattr(rr, "_SEEN", {"revision": 4})
    r = rr._fill_target("123", {"target_ref": "page:0:31", "text": "x"})
    assert r["error_type"] == "stale_element_ref"


def test_a_click_on_a_point_covered_by_another_window_is_not_sent(monkeypatch):
    from app.desktop import input_controller as ic

    clicked = []
    monkeypatch.setattr(ic, "window_at", lambda x, y: 999)
    monkeypatch.setattr(ic.mouse, "click", lambda x, y: clicked.append((x, y)) or True)
    r = ic.click_screen(10, 20, expect_window=123)
    assert r["success"] is False and r["reason"] == "point_covered_by_other_window" and clicked == []
    monkeypatch.setattr(ic, "window_at", lambda x, y: 123)
    assert ic.click_screen(10, 20, expect_window=123)["success"] and clicked == [(10, 20)]


def test_after_page_work_a_made_thing_is_not_a_local_file_claim():
    from app.agent import completion_claim as c

    page = [{"tool": "browser_type", "success": True}]
    reply = "BOSS，我已經為您開好並建立完「2026歲末聖誕派對報名表」，包含社區名稱等所有欄位。"
    assert c.correct_unbacked_claim(reply, produced_files=False, steps=page) == reply
    # with no page work, or naming a local file, it is still a claim to back up
    assert "更正" in c.correct_unbacked_claim(reply, produced_files=False, steps=[])
    assert "更正" in c.correct_unbacked_claim("已經幫你做好報名表了，存到桌面。",
                                              produced_files=False, steps=page)


def test_a_failure_recovered_by_the_same_kind_of_action_is_recovered():
    steps = [{"tool": "browser_type", "success": False, "error_type": "error:COMError"},
             {"tool": "browser_click", "success": True},
             {"tool": "desktop_type_text", "success": True}]
    assert not loop._unrecovered_failure(steps)
    assert loop._unrecovered_failure([{"tool": "browser_type", "success": False, "error_type": "x"},
                                      {"tool": "browser_click", "success": True}])
