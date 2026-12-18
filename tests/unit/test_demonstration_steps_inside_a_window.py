"""A demonstration keeps what was done inside each window (2026-11-07).

Owner: 「他會記錄使用者的步驟學習」 (after Grok Bot's teach-by-demonstration). The
recorder knew 「Chrome, then Excel」 and not the form filled in between, so nothing
watched could be done again.
"""
from __future__ import annotations

import json

from app.desktop import demonstration as demo
from app.desktop import demonstration_watch as watch

CHROME = {"process_name": "chrome.exe", "title": "報名表 - Google Chrome"}


def _recorder():
    clock = {"t": 0.0}
    rec = demo.Recorder(now=lambda: clock["t"], look=lambda: CHROME)
    rec.start()
    return rec


def test_actions_are_kept_under_the_window_they_happened_in():
    rec = _recorder()
    rec.act({"do": "open", "url": "https://example.com/form"}, CHROME)
    rec.act({"do": "click", "target_name": "新增問題", "role": "button"}, CHROME)
    rec.act({"do": "type", "target_name": "問題", "role": "edit", "example": "家長姓名"}, CHROME)
    rec.act({"do": "key", "key": "Enter"}, CHROME)
    steps = rec.summary()
    assert len(steps) == 1 and steps[0]["app"] == "chrome.exe"
    assert [a["do"] for a in steps[0]["actions"]] == ["open", "click", "type", "key"]
    described = rec.describe()
    assert "點「新增問題」" in described and "示範時填的是：家長姓名" in described


def test_a_field_is_kept_as_it_was_left_and_a_double_press_once():
    rec = _recorder()
    rec.act({"do": "type", "target_name": "標題", "example": "烤"}, CHROME)
    rec.act({"do": "type", "target_name": "標題", "example": "烤肉報名"}, CHROME)
    rec.act({"do": "click", "target_name": "送出", "role": "button"}, CHROME)
    rec.act({"do": "click", "target_name": "送出", "role": "button"}, CHROME)
    actions = rec.summary()[0]["actions"]
    assert actions == [{"do": "type", "target_name": "標題", "example": "烤肉報名"},
                       {"do": "click", "target_name": "送出", "role": "button"}]


def test_secrets_and_odd_actions_are_not_kept():
    rec = _recorder()
    rec.act({"do": "type", "target_name": "金鑰", "example": "隨便什麼"}, CHROME)
    rec.act({"do": "type", "target_name": "備註", "example": "AIza" + "Sy" + "D3mo" + "0" * 29}, CHROME)
    rec.act({"do": "type", "target_name": "名稱", "example": "楊梅烤肉"}, CHROME)
    kept = rec.summary()[0]["actions"]
    assert "example" not in kept[0], "a field named for a secret keeps nothing"
    assert "example" not in kept[1], "a value that looks like a key is not kept"
    assert kept[2]["example"] == "楊梅烤肉"
    assert not rec.act({"do": "click", "target_name": ""}, CHROME)
    assert not rec.act({"do": "open", "url": "file:///C:/x"}, CHROME)
    assert not rec.act({"do": "drag"}, CHROME)


def test_nothing_is_kept_before_it_starts_or_from_xiaoyans_own_panel():
    rec = demo.Recorder(now=lambda: 0.0, look=lambda: {"process_name": "pythonw.exe", "title": "小言"})
    assert not rec.act({"do": "click", "target_name": "x", "role": "button"}, CHROME)
    rec.start()
    rec.observe()
    assert rec.steps == []


def test_the_skill_text_carries_the_page_steps_by_name():
    steps = [{"app": "chrome.exe", "title": "報名表 - Google Chrome", "actions": [
        {"do": "open", "url": "https://docs.google.com/forms/d/x/edit"},
        {"do": "click", "target_name": "新增問題", "role": "button"},
        {"do": "type", "target_name": "問題", "role": "edit", "example": "家長姓名"},
    ]}]
    text = demo.as_instruction(steps)
    assert "打開 https://docs.google.com/forms/d/x/edit" in text
    assert "示範時填的是：家長姓名" in text
    page = json.loads(text.rsplit("一次做：", 1)[1])
    assert page[0] == {"do": "click", "target_name": "新增問題", "role": "button"}
    assert page[1]["do"] == "type" and page[1]["target_name"] == "問題"
    assert "家長姓名" not in json.dumps(page, ensure_ascii=False), "the replay never carries the old value"


def test_window_only_demonstrations_read_as_before():
    text = demo.as_instruction([{"app": "EXCEL.EXE", "title": "報表.xlsx - Excel"}])
    assert "Excel" in text and "browser_steps" not in text and "示範過一次" not in text


# ── what a click means ──

def test_a_click_on_a_named_button_is_a_press():
    assert watch.interpret({"role": "button", "name": "下一步", "process": "chrome.exe"}) == \
        {"do": "click", "role": "button", "target_name": "下一步"}


def test_fields_are_entered_not_pressed_and_passwords_and_the_address_bar_are_skipped():
    assert watch.interpret({"role": "edit", "name": "姓名", "process": "chrome.exe"})["field"]
    assert watch.interpret({"role": "edit", "name": "密碼", "process": "chrome.exe", "is_password": True}) is None
    assert watch.interpret({"role": "edit", "name": "網址與搜尋列", "process": "chrome.exe"}) is None


def test_xiaoyans_own_windows_the_taskbar_and_unnamed_things_are_skipped():
    assert watch.interpret({"role": "button", "name": "送出", "process": "pythonw.exe"}) is None
    assert watch.interpret({"role": "button", "name": "Chrome", "process": "explorer.exe",
                            "window_class": "Shell_TrayWnd"}) is None
    assert watch.interpret({"role": "button", "name": "", "process": "chrome.exe"}) is None
    assert watch.interpret({"role": "pane", "name": "內容", "process": "chrome.exe"}) is None
    assert watch.interpret(None) is None


def test_only_scheme_host_and_path_of_an_address_are_kept():
    assert watch.page_address("https://www.google.com/search?q=我的病歷&tok=abc") == \
        "https://www.google.com/search"
    assert watch.page_address("chrome://settings") == ""


def test_a_taught_demonstration_can_be_booked_by_its_name():
    """The reply after teaching says 「每天早上九點做…」 books it; it has to."""
    from app.agent import routine_intent
    from app.skills import runtime as skill_runtime

    demo.offer_to_keep("conv-demo-book", [{"app": "chrome.exe", "title": "表單 - Google Chrome", "actions": [
        {"do": "open", "url": "https://docs.google.com/forms/u/0/"},
        {"do": "click", "target_name": "空白表單", "role": "button"},
        {"do": "type", "target_name": "表單標題", "role": "edit", "example": "烤肉報名"}]}])
    kept = demo.keep_as_skill("conv-demo-book", "烤肉報名表")
    assert kept["ok"], kept
    assert skill_runtime.triggered_skill("烤肉報名表") is not None
    booked = routine_intent.classify("每天早上九點做烤肉報名表")
    assert booked["kind"] in ("create", "create_daily"), booked
    assert routine_intent.classify("每天早上九點做一個沒教過的東西")["kind"] is None
