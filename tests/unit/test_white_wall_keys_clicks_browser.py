"""Holes in the key / click / browser gates found by review, each reproduced here.

- key-combo guards compared strings while the driver dropped unknown parts, so
  「alt+f4+zz」 pressed Alt+F4 and 「shift+ctrl+w」 closed the tab;
- a publish / pay / delete button pressed with an ordinary click was never checked;
- browser_set_field attached any local file and called it verified unread;
- a file:// URL opened a key the read blacklist protects;
- learn_style_from_screen's image_path opened and sent any file;
- a failed open was remembered as opened, so the retry 「succeeded」 without opening;
- typing into an app whose text cannot be read back was sent twice;
- key presses reported verified=True with nothing observed.

No real key is pressed, no browser or window is touched: every driver is stubbed.
"""

from __future__ import annotations

import pytest

from app import paths
from app.agent import safety
from app.desktop.drivers import keyboard
from app.tools import browser as browser_tools
from app.tools import desktop as desktop_tools


# ---------------------------------------------------------------- 5. key combos
@pytest.mark.parametrize("combo", ["shift+ctrl+w", "ctrl+f4", "Control+Shift+W", "ctrl+alt+w",
                                   "cmd+w", "alt+f4"])
def test_close_shortcuts_are_blocked_in_any_spelling(combo):
    for tool in ("browser_press_key", "desktop_press_key"):
        v = safety.evaluate(tool, {"key": combo})
        assert not v["allow"] and v["reason"] == "close_page_shortcut_forbidden", (tool, combo)


@pytest.mark.parametrize("combo", ["alt+f4+zz", "ctrl+w+zz", "enter+zz", "Enter+Enter",
                                   "win+l+zz", "ctrl++w", "ctrl+qq"])
def test_a_combo_with_an_unknown_part_is_refused_before_any_driver(combo):
    assert keyboard.parse_combo(combo) is None
    assert keyboard._parse_combo(combo) == []
    for tool in ("browser_press_key", "desktop_press_key"):
        assert not safety.evaluate(tool, {"key": combo})["allow"], (tool, combo)


def test_the_driver_presses_nothing_for_an_unknown_combo(monkeypatch):
    def no_input(*a, **k):
        raise AssertionError("SendInput reached with a combo the guards never saw")

    monkeypatch.setattr(keyboard, "_AVAILABLE", True)
    monkeypatch.setattr(keyboard, "_structs", no_input)
    assert keyboard.press_key("alt+f4+zz") is False


def test_system_toggles_are_read_on_the_parsed_combo():
    for combo in ("win+l", "ctrl+win+enter", "win+ctrl+enter", "Win++", "win+plus",
                  "ctrl+alt+del"):
        v = safety.evaluate("desktop_press_key", {"key": combo})
        assert v["requires_confirmation"] and v["reason"] == "system_feature_shortcut", combo


def test_everyday_keys_still_pass(labels):
    for combo in ("Enter", "Tab", "Escape", "Ctrl+C", "ctrl+Home", "End", "ArrowDown",
                  "PageDown", "F5", "Volume_Mute", "ctrl+shift+t", "Ctrl+-", "shift+tab"):
        assert keyboard.parse_combo(combo) is not None, combo
        v = safety.evaluate("browser_press_key", {"key": combo})
        assert v["allow"] and not v["requires_confirmation"], combo


def test_the_key_tools_refuse_bad_combos_themselves(monkeypatch):
    calls = []
    monkeypatch.setattr(browser_tools.runtime_router, "execute", lambda *a, **k: calls.append(a) or {})
    monkeypatch.setattr(desktop_tools.service, "execute", lambda *a, **k: calls.append(a) or {})
    for combo in ("shift+ctrl+w", "ctrl+f4", "alt+f4+zz"):
        assert not browser_tools._press_key({"key": combo}).success
        assert not desktop_tools._press_key({"key": combo}).success
    assert calls == []


def test_chat_app_send_is_read_on_the_parsed_combo(monkeypatch):
    monkeypatch.setattr(safety, "_foreground_process", lambda: "line.exe")
    for combo in ("Return", "shift+Enter", "ctrl+return"):
        v = safety.evaluate("desktop_press_key", {"key": combo})
        assert v["reason"] == "send_message_in_chat_app", combo


# ---------------------------------------------------------------- 6. commit clicks
@pytest.fixture
def labels(monkeypatch):
    table: dict[str, str] = {}
    monkeypatch.setattr(browser_tools, "_TARGET_LABELS", table)
    monkeypatch.setitem(browser_tools._LAST_TARGET, "label", "")
    return table


@pytest.mark.parametrize("label", ["發布", "送出", "確認付款", "刪除留言", "Place order", "Send",
                                   "Submit", "結帳"])
def test_clicking_a_commit_button_asks_first(labels, label):
    labels["e5"] = label
    v = safety.evaluate("browser_click", {"target_ref": "e5", "revision": 1})
    assert v["allow"] and v["requires_confirmation"] and v["reason"] == "commit_button_click", label


def test_ordinary_buttons_and_long_text_do_not_ask(labels):
    labels.update({"e1": "搜尋", "e2": "下一頁", "e3": "Posts",
                   "e4": "如何刪除帳號？完整教學：從設定頁一路到最後確認的每一個步驟說明，附圖片與常見問題整理給第一次操作的人"})
    for ref in ("e1", "e2", "e3", "e4"):
        assert not safety.evaluate("browser_click", {"target_ref": ref})["requires_confirmation"], ref


def test_candidates_and_visual_targets_are_checked_too(labels):
    labels.update({"c2": "付款", "v7": "Publish"})
    assert safety.evaluate("browser_click_candidate", {"candidate_id": "c2", "revision": 3})["requires_confirmation"]
    assert safety.evaluate("browser_click_visual_target", {"target_id": "v7"})["requires_confirmation"]


def test_enter_on_the_last_commit_target_asks(labels):
    browser_tools._LAST_TARGET["label"] = "送出"
    assert safety.evaluate("browser_press_key", {"key": "Enter"})["requires_confirmation"]
    browser_tools._LAST_TARGET["label"] = "搜尋"
    assert not safety.evaluate("browser_press_key", {"key": "Enter"})["requires_confirmation"]


def test_a_locally_authorized_publish_does_not_ask_again_but_paying_does(labels):
    labels.update({"e1": "發布", "e2": "付款"})
    assert not safety.evaluate("browser_click", {"target_ref": "e1"},
                               publish_authorized=True)["requires_confirmation"]
    assert safety.evaluate("browser_click", {"target_ref": "e2"},
                           publish_authorized=True)["requires_confirmation"]


def test_desktop_click_on_a_send_button_asks(monkeypatch):
    monkeypatch.setattr(desktop_tools, "target_label", lambda args: "傳送")
    assert safety.evaluate("desktop_click", {"target_ref": "d3"})["requires_confirmation"]


def test_the_snapshot_fills_the_label_table(labels, monkeypatch):
    monkeypatch.setattr(browser_tools.runtime_router, "execute", lambda *a, **k: {
        "success": True, "revision": 2,
        "elements": [{"ref": "e1", "role": "button", "name": "發佈"},
                     {"ref": "e2", "role": "textbox", "name": "留言"}]})
    assert browser_tools._snapshot({}).success
    assert browser_tools.target_label({"target_ref": "e1"}) == "發佈"


# ---------------------------------------------------------------- 7. set_field files
def test_set_field_files_obey_the_upload_boundary(monkeypatch, tmp_path, labels):
    secret = tmp_path / ".ssh" / "id_rsa"
    secret.parent.mkdir()
    secret.write_text("KEY")
    v = safety.evaluate("browser_set_field", {"target_ref": "e1", "files": [str(secret)]})
    assert not v["allow"]
    # A refusal is never softened into a question because the field's name looks
    # like a commit button.
    labels["e1"] = "上傳並送出"
    v = safety.evaluate("browser_set_field", {"target_ref": "e1", "files": [str(secret)]})
    assert not v["allow"] and v["reason"] == "upload_file_not_allowed"

    called = []
    monkeypatch.setattr(browser_tools.runtime_router, "execute", lambda *a, **k: called.append(a) or {})
    r = browser_tools._set_field({"target_ref": "e1", "files": [str(tmp_path / "notes.exe")]})
    assert not r.success and r.error_type == "upload_file_not_allowed" and called == []


class _FakeFileInput:
    def __init__(self, attached: int):
        self.attached = attached
        self.set_with = None

    def set_input_files(self, files, timeout=0):
        self.set_with = list(files)

    def evaluate(self, _js):
        return self.attached


def _worker_with(loc):
    from app.browser.worker import BrowserWorker

    w = BrowserWorker.__new__(BrowserWorker)
    w._resolve_ref_payload = lambda payload: (loc, "css", None)
    w._element_meta = lambda _loc: {"role": "", "tag": "input", "type": "file"}
    return w


def test_the_worker_reads_the_file_count_back(tmp_path):
    ok_file = paths.ARTIFACTS_PATH / "upload_probe.pdf"
    ok_file.parent.mkdir(parents=True, exist_ok=True)
    ok_file.write_bytes(b"%PDF-1.4")
    try:
        empty = _FakeFileInput(attached=0)
        r = _worker_with(empty)._do_set_field({"target_ref": "e1", "files": [str(ok_file)]})
        assert r["success"] and r["verified"] is False, "nothing attached is not verified"
        one = _FakeFileInput(attached=1)
        r = _worker_with(one)._do_set_field({"target_ref": "e1", "files": [str(ok_file)]})
        assert r["verified"] is True and "input_file_count_matches" in r["verification_evidence"]
    finally:
        ok_file.unlink()


def test_the_worker_refuses_a_path_passed_as_the_value(tmp_path):
    key = tmp_path / "server.key"
    key.write_text("k")
    loc = _FakeFileInput(attached=1)
    r = _worker_with(loc)._do_set_field({"target_ref": "e1", "value": str(key)})
    assert not r["success"] and r["error_type"] == "upload_file_not_allowed" and loc.set_with is None


# ---------------------------------------------------------------- 8. file:// urls
def test_a_file_url_is_a_read(monkeypatch, tmp_path):
    from app.browser import runtime_router

    key = tmp_path / ".ssh" / "id_rsa"
    url = key.as_uri()
    assert not safety.evaluate("browser_navigate", {"url": url})["allow"]
    assert not safety.evaluate("browser_open_new_tab", {"url": url})["allow"]

    called = []
    monkeypatch.setattr(runtime_router, "_existing_uia_execute", lambda *a: called.append(a) or {"success": True})
    monkeypatch.setattr(runtime_router, "runtime_mode", lambda: runtime_router.EXISTING_UIA)
    r = runtime_router.execute("open_url", {"url": url})
    assert not r["success"] and r["error_type"] == "read_path_blocked" and called == []


def test_the_test_fixtures_and_web_pages_still_open():
    fixture = (paths.PROJECT_ROOT / "tests" / "fixtures" / "test_page.html").as_uri()
    assert safety.evaluate("browser_navigate", {"url": fixture})["allow"]
    assert safety.evaluate("browser_navigate", {"url": "https://example.com/"})["allow"]


# ---------------------------------------------------------------- 9. learn_style image
def test_style_image_path_obeys_the_read_boundary(tmp_path):
    from app.browser import vision_text_reader as vtr

    sent = []

    def vision(b64, mime, prompt):
        sent.append(mime)
        return '{"posts":["x"]}'

    secret = tmp_path / ".ssh" / "shot.png"
    secret.parent.mkdir()
    secret.write_bytes(b"\x89PNG\r\n\x1a\nxx")
    text = tmp_path / "notes.txt"
    text.write_text("not an image")
    renamed = tmp_path / "key.png"
    renamed.write_text("-----BEGIN PRIVATE KEY-----")
    assert vtr.read_posts(str(secret), vision_call=vision)["reason"] == "image_path_blocked"
    assert vtr.read_posts(str(text), vision_call=vision)["reason"] == "not_an_image"
    assert vtr.read_posts(str(renamed), vision_call=vision)["reason"] == "not_an_image"
    assert sent == []
    assert not safety.evaluate("learn_style_from_screen", {"image_path": str(secret)})["allow"]


def test_its_own_screenshots_are_still_readable():
    from app.browser import vision_text_reader as vtr

    shot = paths.SCREENSHOTS_PATH / "style_probe.png"
    shot.parent.mkdir(parents=True, exist_ok=True)
    shot.write_bytes(b"\x89PNG\r\n\x1a\nxx")
    try:
        res = vtr.read_posts(str(shot), vision_call=lambda *a: '{"posts":["我的貼文"]}')
        assert res["available"] is True
    finally:
        shot.unlink()


# ---------------------------------------------------------------- 12. dedup memory
def test_a_failed_open_is_not_remembered_as_opened(monkeypatch):
    from app.browser import runtime_router

    monkeypatch.setitem(runtime_router._LAST_OPEN, "url", "")
    monkeypatch.setitem(runtime_router._LAST_OPEN, "t", 0.0)
    monkeypatch.setattr(runtime_router, "runtime_mode", lambda: runtime_router.EXISTING_UIA)
    outcomes = [{"success": False, "error_type": "navigation_failed"}, {"success": True}]
    calls = []

    def backend(action, payload):
        calls.append(action)
        return dict(outcomes.pop(0))

    monkeypatch.setattr(runtime_router, "_existing_uia_execute", backend)
    url = "https://example.com/page"
    assert not runtime_router.execute("open_url", {"url": url})["success"]
    second = runtime_router.execute("open_url", {"url": url})
    assert second["success"] and not second.get("deduped") and calls == ["open_url", "open_url"]
    third = runtime_router.execute("open_url", {"url": url})
    assert third.get("deduped") and len(calls) == 2


# ---------------------------------------------------------------- 13. typing twice
def _stub_typing(monkeypatch, *, title, readback):
    from app.desktop import worker

    sent = []
    monkeypatch.setattr(worker.win, "get_foreground", lambda: {
        "window_handle": "h", "title": title, "process_name": "chrome.exe"})
    monkeypatch.setattr(worker.win, "read_control_text", lambda h: readback)
    monkeypatch.setattr(worker.win, "has_edit_child", lambda h: False)
    monkeypatch.setattr(worker.win, "focus", lambda h: {"foreground": True})
    monkeypatch.setattr(worker.keyboard, "send_text", lambda t, **k: sent.append(t) or len(t))
    monkeypatch.setattr(worker.time, "sleep", lambda s: None)
    return worker, sent


@pytest.mark.parametrize("title,readback", [("新分頁 - Google Chrome", "新分頁 - Google Chrome"),
                                            ("", ""), ("LINE", None)])
def test_text_that_cannot_be_read_back_is_typed_once(monkeypatch, title, readback):
    worker, sent = _stub_typing(monkeypatch, title=title, readback=readback)
    r = worker._type_text({"text": "晚點回你"})
    assert sent == ["晚點回你"], "typed twice"
    assert r["success"] and r["verified"] is False


# ---------------------------------------------------------------- 14. key verification
def test_a_key_press_is_not_verified_without_an_observed_effect(monkeypatch):
    from app.desktop import worker

    monkeypatch.setattr(desktop_tools.service, "execute", lambda *a, **k: {"success": True, "key": "End"})
    r = desktop_tools._press_key({"key": "End"})
    assert r.success and r.executed and r.verified is False

    monkeypatch.setattr(worker.keyboard, "press_key", lambda k: True)
    monkeypatch.setattr(worker.win, "get_foreground", lambda: {"window_handle": "h", "title": "記事本"})
    monkeypatch.setattr(worker.time, "sleep", lambda s: None)
    assert worker._press_key({"key": "End"})["verified"] is False

    monkeypatch.setattr(browser_tools.runtime_router, "execute", lambda *a, **k: {
        "success": True, "key": "Tab", "prev_url": "https://a/", "current_url": "https://a/"})
    b = browser_tools._press_key({"key": "Tab"})
    assert b.success and b.executed and b.verified is False
    monkeypatch.setattr(browser_tools.runtime_router, "execute", lambda *a, **k: {
        "success": True, "key": "Enter", "prev_url": "https://a/", "current_url": "https://a/next"})
    # A changed address shows the key did something, not that it did what it was for
    # (2026-11-30: a page change alone is not proof of success).
    e = browser_tools._press_key({"key": "Enter"})
    assert e.executed and e.verified is False
    assert e.data["outcome"]["state"] == "state_changed_unconfirmed" and e.data["outcome"]["dispatched"] is True


def test_a_window_change_after_a_key_is_verified(monkeypatch):
    from app.desktop import worker

    fronts = iter([{"window_handle": "h1", "title": "A"}, {"window_handle": "h2", "title": "B"}])
    monkeypatch.setattr(worker.keyboard, "press_key", lambda k: True)
    monkeypatch.setattr(worker.win, "get_foreground", lambda: next(fronts, {"window_handle": "h2", "title": "B"}))
    monkeypatch.setattr(worker.time, "sleep", lambda s: None)
    r = worker._press_key({"key": "Alt+Tab"})
    assert r["verified"] is True and "foreground_window_changed" in r["verification_evidence"]
