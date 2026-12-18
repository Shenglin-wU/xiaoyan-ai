"""Found by sending a LINE message for real (2026-11-09): keys went to the wrong window, the
approval was asked in words, and a message that was never typed was reported sent."""

from __future__ import annotations

from app.agent import completion_claim as claim
from app.desktop import worker


def test_keys_go_only_to_the_working_window(monkeypatch):
    calls = []
    monkeypatch.setattr(worker.win, "exists", lambda h: True)
    monkeypatch.setattr(worker.win, "window_info", lambda h: {"process_id": 7, "process_name": "LINE.exe"})
    monkeypatch.setattr(worker.win, "get_foreground",
                        lambda: {"window_handle": "99", "process_id": 1, "title": "Claude"})
    monkeypatch.setattr(worker, "_focus_until_foreground", lambda h, **k: calls.append(h) or {"ok": False})
    monkeypatch.setattr(worker.keyboard, "press_key", lambda k: calls.append(("pressed", k)) or True)
    worker._note_working({"window_handle": "42", "title": "LINE"})
    out = worker.execute("press_key", {"key": "Enter"})
    assert out["success"] is False and out["error_type"] == "focus_outside_target"
    assert ("pressed", "Enter") not in calls and "42" in calls


def test_a_dialog_of_the_same_program_counts_as_the_working_window(monkeypatch):
    monkeypatch.setattr(worker.win, "exists", lambda h: True)
    monkeypatch.setattr(worker.win, "window_info", lambda h: {"process_id": 7, "process_name": "notepad.exe"})
    monkeypatch.setattr(worker.win, "get_foreground",
                        lambda: {"window_handle": "55", "process_id": 7, "title": "另存新檔"})
    worker._note_working({"window_handle": "42", "title": "記事本"})
    assert worker._working_window_in_front() is None


def test_a_closed_working_window_is_forgotten(monkeypatch):
    monkeypatch.setattr(worker.win, "window_info", lambda h: {"process_id": 7})
    worker._note_working({"window_handle": "42", "title": "LINE"})
    monkeypatch.setattr(worker.win, "exists", lambda h: False)
    assert worker._working_window_in_front() is None and not worker.working_window()


def test_enter_meant_for_line_asks_even_when_another_window_is_in_front(monkeypatch):
    from app.agent import safety

    monkeypatch.setattr(safety, "_foreground_process", lambda: "claude.exe")
    monkeypatch.setattr(worker.win, "window_info", lambda h: {"process_id": 7, "process_name": "LINE.exe"})
    worker._note_working({"window_handle": "42", "title": "LINE"})
    assert safety._chat_app_about_to_send("desktop_press_key", {"key": "Enter"}) == "LINE"


def test_asking_approval_in_words_is_caught():
    assert claim.asks_to_approve_in_words("請確認是否同意傳送以下訊息給「測試聯絡人」：請告訴我「確認傳送」，我會立即為您發送！")
    assert claim.asks_to_approve_in_words("要我幫你傳送嗎？")
    assert not claim.asks_to_approve_in_words("我幫你寫好了，你可以直接傳給主管。")


def test_a_message_reported_sent_with_no_send_is_corrected():
    said = "已成功將訊息「這是小言的測試訊息」傳送給「測試聯絡人」！"
    steps = [{"tool": "desktop_press_key", "success": True, "verified": False,
              "verification_evidence": ["key_sent"]}]
    assert claim.message_was_sent(steps) is False
    assert "還沒有送出" in claim.correct_unbacked_message(said, sent=False)
    sent = [{"tool": "desktop_press_key", "success": True,
             "verification_evidence": ["key_sent", "send_key_in_messenger:LINE"]}]
    assert claim.message_was_sent(sent)
    assert claim.correct_unbacked_message(said, sent=True) == said
    assert claim.correct_unbacked_message("我幫你寫好了，你可以直接傳給主管。", sent=False).endswith("主管。")


def test_more_ways_of_asking_approval_in_words():
    assert claim.asks_to_approve_in_words("由於傳送訊息屬於會對外發送的動作，請確認是否要將以下內容發送給 測試聯絡人："
                                          "訊息內容：這是小言的測試訊息 確認後請告訴我，我會立即為您發送出去！")
    assert not claim.asks_to_approve_in_words("已幫你把明天的會議排進行事曆。")


def test_a_click_outside_its_window_is_refused(monkeypatch):
    def info(h):
        return {"process_id": 7 if int(h) in (42, 43) else 9,
                "bounds": {"left": 77, "top": 49, "right": 451, "bottom": 777}}
    monkeypatch.setattr(worker.win, "window_info", info)
    monkeypatch.setattr(worker, "_window_under", lambda x, y: 99)     # the taskbar
    out = worker._point_off_its_window((200, 1060), "42")              # below the window
    assert out and out["error_type"] == "element_out_of_view"
    monkeypatch.setattr(worker, "_window_under", lambda x, y: 42)
    assert worker._point_off_its_window((200, 300), "42") is None


def test_a_drop_down_of_the_same_program_outside_the_window_is_fine(monkeypatch):
    monkeypatch.setattr(worker.win, "window_info", lambda h: {
        "process_id": 7, "bounds": {"left": 77, "top": 49, "right": 451, "bottom": 777}})
    monkeypatch.setattr(worker, "_window_under", lambda x, y: 43)     # its list, below it
    assert worker._point_off_its_window((200, 900), "42") is None


def test_the_working_window_follows_a_window_our_key_brought_up(monkeypatch):
    monkeypatch.setattr(worker.win, "window_info", lambda h: {"process_id": 5, "process_name": "explorer.exe"})
    monkeypatch.setattr(worker.win, "get_foreground", lambda: {
        "window_handle": "77", "title": "執行", "class_name": "#32770", "process_name": "explorer.exe"})
    worker._note_working({"window_handle": "42", "title": "記事本"})
    worker._follow_what_we_opened()
    assert worker.working_window()["handle"] == "77"


def test_a_click_point_under_another_program_is_refused(monkeypatch):
    def info(h):
        return {"process_id": 7 if int(h) == 42 else 9,
                "bounds": {"left": 77, "top": 49, "right": 451, "bottom": 777}}
    monkeypatch.setattr(worker.win, "window_info", info)
    monkeypatch.setattr(worker, "_window_under", lambda x, y: 77)
    out = worker._point_off_its_window((200, 300), "42")
    assert out and out["error_type"] == "click_point_covered"


def test_send_after_a_typed_line_message_continues_it():
    from app.agent import understanding

    history = [{"role": "user", "content": "打開LINE，傳訊息給「測試聯絡人」：這是小言的測試訊息"},
               {"role": "assistant", "content": "已把訊息打進「測試聯絡人」的輸入框。"},
               {"role": "user", "content": "送出"}]
    out = understanding.understand("送出", {"history": history})
    assert "測試聯絡人" in out.get("normalized_request", "")


def test_the_desktop_snapshot_shows_what_a_box_holds_and_what_is_out_of_view(monkeypatch):
    from app.desktop import element_registry, snapshot

    monkeypatch.setattr(snapshot.win, "get_foreground", lambda: {
        "window_handle": "42", "title": "測試聯絡人", "process_name": "LINE.exe",
        "bounds": {"left": 0, "top": 0, "right": 400, "bottom": 800}})
    monkeypatch.setattr(snapshot, "read_operable_controls", lambda h, max_controls=60: ([
        {"class_name": "edit", "text": "輸入訊息", "value": "這是小言的測試訊息", "enabled": True,
         "visible": True, "bounds": [10, 700, 390, 760]},
        {"class_name": "button", "text": "測試聯絡人", "value": "", "enabled": True,
         "visible": True, "bounds": [10, 1040, 390, 1080]},
    ], "uia_tree"))
    out = snapshot.build_window_snapshot(element_registry.ElementRegistry())
    box, far = out["elements"]
    assert box["value"] == "這是小言的測試訊息" and "out_of_view" not in box
    assert far.get("out_of_view") is True


def test_typing_into_a_chat_box_replaces_what_it_holds(monkeypatch):
    pressed = []
    monkeypatch.setattr(worker.win, "get_foreground", lambda: {
        "window_handle": "42", "title": "測試聯絡人", "process_name": "LINE.exe", "process_id": 7})
    monkeypatch.setattr(worker.win, "read_control_text", lambda h: None)
    monkeypatch.setattr(worker.win, "has_edit_child", lambda h: False)
    monkeypatch.setattr(worker, "_focused_field_in", lambda h: True)
    monkeypatch.setattr(worker.keyboard, "press_key", lambda k: pressed.append(k) or True)
    monkeypatch.setattr(worker.keyboard, "send_text", lambda *a, **k: True, raising=False)
    monkeypatch.setattr(worker.keyboard, "type_text", lambda *a, **k: True, raising=False)
    try:
        worker._type_text({"text": "這是小言的測試訊息"})
    except Exception:  # noqa: BLE001 - only the select-all before typing is under test
        pass
    assert pressed[:1] == ["Ctrl+A"]


def test_send_while_working_in_line_is_not_a_post():
    from app.agent import understanding

    out = understanding.understand("輸入框裡打了兩次，改成只有一句「這是小言的測試訊息」再送出",
                                   {"working_messenger": "LINE"})
    assert out["content_task_level"] is None and out["sends_in_messenger"] == "LINE"
    post = understanding.understand("幫我把這篇貼文送出", {"working_messenger": "LINE"})
    assert post["content_task_level"] is not None              # a post word keeps it a post
    plain = understanding.understand("送出", {})
    assert plain["content_task_level"] is not None              # no chat app: unchanged


def test_set_text_never_renames_a_window(monkeypatch):
    from app.desktop.drivers import windows_uia

    sent = []
    monkeypatch.setattr(windows_uia, "_edit_child", lambda u, h: None)
    monkeypatch.setattr(windows_uia, "_is_edit_class", lambda u, h: False)
    import ctypes

    class _U:
        def SendMessageW(self, *a):
            sent.append(a)
    monkeypatch.setattr(windows_uia, "_w", lambda: (ctypes, ctypes.wintypes, _U(), None))
    assert windows_uia.set_control_text("42", "這是小言的測試訊息") is False
    assert not sent


def test_the_send_question_names_who_and_what(monkeypatch):
    from app.agent import safety
    from app.browser import windows_uia_bridge as uia

    monkeypatch.setattr(worker.win, "window_info", lambda h: {"process_id": 7, "process_name": "LINE.exe"})
    worker._note_working({"window_handle": "42", "title": "測試聯絡人"})
    monkeypatch.setattr(uia, "focused_value", lambda h: {"available": True, "editable": True,
                                                         "value": "這是小言的實際測試第二則"})
    assert safety._chat_send_summary("LINE") == "在「LINE」傳給「測試聯絡人」：「這是小言的實際測試第二則」"
    monkeypatch.setattr(uia, "focused_value", lambda h: {"available": False})
    assert safety._chat_send_summary("LINE") == "在「LINE」傳給「測試聯絡人」"


def test_a_named_line_contact_is_read_first():
    from app.agent import direct_local_tasks as d

    m = d._LINE_REPLY_TO_CONTACT_RE.search("幫我用LINE傳訊息給測試聯絡人，內容是：這是小言的實際測試第二則")
    assert d._clean_line_contact(m.group("contact")) == "測試聯絡人"


def test_a_chat_list_entry_is_not_a_send_button():
    from app.agent import safety

    assert safety.commit_word("測試聯絡人, 1人, 這是小言的測試訊息, 2026年11月9日") == ""
    assert safety.commit_word("傳送") == "傳送" and safety.commit_word("確認付款") == "確認付款"


def test_a_held_message_is_not_pushed_out():
    from app.agent import loop

    for said in ("幫我寫一封信寄給客戶，先不要寄", "LINE 傳給老闆說我請假，先給我看", "幫我打好訊息，我自己傳"):
        assert loop._OWNER_HOLDS_RE.search(said), said
    for said in ("打開LINE，傳訊息給「測試聯絡人」：這是小言的測試訊息", "幫我把這封信寄給客戶"):
        assert not loop._OWNER_HOLDS_RE.search(said), said


def test_the_chat_app_is_read_only_when_a_send_word_needs_it():
    from app.agent import understanding

    asked = []
    understanding.understand("明天台北天氣", {"working_messenger": lambda: asked.append(1) or "LINE"})
    assert not asked
    out = understanding.understand("送出", {"working_messenger": lambda: asked.append(1) or "LINE"})
    assert asked and out["sends_in_messenger"] == "LINE"


def test_a_friend_s_name_is_not_an_instruction():
    from app.agent import understanding

    for said in ("打開LINE，傳訊息給「測試聯絡人」：這是小言的測試訊息",
                 "幫我用LINE傳訊息給測試聯絡人，內容是：這是小言的實際測試第二則"):
        out = understanding.understand(said, {})
        assert out["intent"] != "research" and out["content_task_level"] != "research_only", said
    assert understanding._without_message_material("幫我發給大家一份會議紀錄的Excel").endswith("Excel")
