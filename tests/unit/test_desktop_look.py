"""desktop_look / desktop_click_visual (2026-12-03): one window's own pixels -> the vision model
-> text and targets; a click only on a target of the latest look, on that same window.
Offline: no real window is captured, no model is asked, no click is sent."""

from __future__ import annotations

import json

import pytest
from PIL import Image

from app.desktop import worker
from app.tools import desktop_look

HANDLE = "4242"
RECT = [100, 200, 900, 800]


@pytest.fixture
def window(monkeypatch):
    """A test window: its pixels, rectangle and program are stand-ins; clicks are recorded."""
    state = {"rect": list(RECT), "pid": 77, "front": True, "covered": False, "pixels": 0, "clicks": [],
             "program": "notepad"}
    for k, v in {"revision": 0, "handle": "", "rect": None, "pid": 0, "targets": {}, "at": 0.0}.items():
        monkeypatch.setitem(worker._LOOK, k, v)
    monkeypatch.setattr(worker.win, "window_info", lambda h: {"window_handle": str(h), "process_id": state["pid"],
                                                               "title": "會議紀錄_原始.txt - 記事本"})
    monkeypatch.setattr(worker.win, "focus", lambda h: True)
    monkeypatch.setattr(worker.win, "get_foreground", lambda: {"window_handle": HANDLE})

    def picture(_h):
        state["pixels"] += 1
        return Image.new("RGB", (800, 600), (state["pixels"] % 255, 0, 0))

    monkeypatch.setattr(worker, "_picture_of", picture)
    monkeypatch.setattr(worker, "_window_rect", lambda h: list(state["rect"]))
    monkeypatch.setattr(worker, "_front_is", lambda h: state["front"])
    monkeypatch.setattr(worker, "_point_off_its_window", lambda pt, h: (
        {"success": False, "error_type": "click_point_covered"} if state["covered"] else None))
    monkeypatch.setattr(worker.input_controller, "click_screen",
                        lambda x, y, expect_window=None: state["clicks"].append((x, y, expect_window)) or {"success": True})
    monkeypatch.setattr(worker, "working_window", lambda: {"handle": HANDLE})

    def program_of(h):
        return {"notepad": "other", "browser": worker.browser_guard.BROWSER,
                "unknown": worker.browser_guard.UNKNOWN}[state["program"]]

    monkeypatch.setattr(worker.browser_guard, "program_of", program_of)
    return state


def _look_and_remember(targets=({"id": "v1", "label": "檔案", "role": "menu", "point": [150, 220]},)):
    r = worker.execute("look_window", {})
    assert r["success"] and r["png"][:8] == b"\x89PNG\r\n\x1a\n"
    kept = worker.execute("remember_look", {"look_revision": r["look_revision"], "targets": list(targets)})
    assert kept["success"]
    return r["look_revision"]


def test_a_look_is_the_working_windows_own_picture(window):
    r = worker.execute("look_window", {})
    assert r["success"] and r["rect"] == RECT and r["window"]["window_handle"] == HANDLE
    assert worker._LOOK["handle"] == HANDLE and worker._LOOK["revision"] == r["look_revision"]


def test_no_working_window_means_nothing_is_looked_at(window, monkeypatch):
    monkeypatch.setattr(worker, "working_window", lambda: {})
    assert worker.execute("look_window", {})["error_type"] == "no_window_to_look_at"


@pytest.mark.parametrize("program,why", [("browser", "browser_through_browser_tools"),
                                         ("unknown", "window_owner_unknown")])
def test_a_browsers_window_or_an_unknown_one_is_never_looked_at_or_clicked(window, program, why):
    rev = _look_and_remember()
    window["program"] = program
    for command, payload in (("look_window", {}), ("click_visual", {"target_id": "v1", "look_revision": rev})):
        r = worker.execute(command, payload)
        assert not r["success"] and why in json.dumps(r, ensure_ascii=False), command
    assert window["clicks"] == []


def test_only_targets_on_the_window_are_kept(window):
    r = worker.execute("look_window", {})
    worker.execute("remember_look", {"look_revision": r["look_revision"], "targets": [
        {"id": "v1", "label": "檔案", "point": [150, 220]}, {"id": "v2", "label": "外面", "point": [950, 220]},
        {"id": "v3", "label": "壞的", "point": ["x", 1]}]})
    assert set(worker._LOOK["targets"]) == {"v1"}


def test_a_target_of_the_latest_look_is_clicked_on_that_window_and_uses_the_look_up(window):
    rev = _look_and_remember()
    r = worker.execute("click_visual", {"target_id": "v1", "look_revision": rev})
    assert r["success"] and r["verified"] and "window_pixels_changed" in r["verification_evidence"]
    assert window["clicks"] == [(150, 220, int(HANDLE))]
    again = worker.execute("click_visual", {"target_id": "v1", "look_revision": rev})
    assert again["error_type"] == "visual_target_not_found" and again["needs_new_look"]
    assert len(window["clicks"]) == 1


@pytest.mark.parametrize("change,error", [
    (lambda w: w.update(rect=[110, 200, 910, 800]), "window_moved_since_the_look"),
    (lambda w: w.update(pid=78), "window_changed_since_the_look"),
    (lambda w: w.update(front=False), "window_not_in_front"),
    (lambda w: w.update(covered=True), "click_point_covered"),
])
def test_a_window_that_changed_since_the_look_is_not_clicked(window, change, error):
    rev = _look_and_remember()
    change(window)
    r = worker.execute("click_visual", {"target_id": "v1", "look_revision": rev})
    assert not r["success"] and r["error_type"] == error and window["clicks"] == []


def test_an_older_look_an_unknown_target_or_a_close_button_is_not_clicked(window):
    rev = _look_and_remember([{"id": "v1", "label": "檔案", "point": [150, 220]},
                              {"id": "v2", "label": "關閉", "role": "button", "point": [880, 210]}])
    assert worker.execute("click_visual", {"target_id": "v1", "look_revision": rev - 1})["error_type"] == "stale_look"
    assert worker.execute("click_visual", {"target_id": "v9", "look_revision": rev})["error_type"] == "visual_target_not_found"
    assert worker.execute("click_visual", {"target_id": "v2", "look_revision": rev})["error_type"] == "close_control_forbidden"
    assert window["clicks"] == []


def test_the_answer_is_read_and_bad_answers_are_not():
    text = "```json\n" + json.dumps({"window_title": "會議紀錄_原始.txt - 記事本", "state": "開著一份文件",
                                     "visible_text": ["會議紀錄", "出席人數：5 人"], "dialogs": [],
                                     "targets": [{"label": "檔案", "role": "menu", "center_x": 30, "center_y": 40},
                                                 {"label": "壞", "center_x": 1500, "center_y": 2},
                                                 {"label": "缺", "center_x": "?"}]}, ensure_ascii=False) + "\n```"
    seen = desktop_look.parse_look(text)
    assert seen["visible_text"][1] == "出席人數：5 人"
    assert [t["id"] for t in seen["targets"]] == ["v1"] and seen["targets"][0]["center"] == [30.0, 40.0]
    assert desktop_look.parse_look("不是 JSON") is None and desktop_look.parse_look("[1, 2]") is None


def test_a_point_on_the_picture_is_a_point_on_the_window():
    assert desktop_look.to_screen([0, 0], RECT) == [100, 200]
    assert desktop_look.to_screen([500, 500], RECT) == [500, 500]
    assert desktop_look.to_screen([1000, 1000], RECT) == [900, 800]


def test_the_look_tool_sends_one_picture_and_returns_text_not_pixels(window, monkeypatch):
    sent = []

    def generate_once(model, body, key, timeout=0):
        sent.append((model, json.loads(body)))
        return {"modelVersion": model, "candidates": [{"content": {"parts": [{"text": json.dumps({
            "window_title": "會議紀錄_原始.txt - 記事本", "state": "開著文件", "visible_text": ["出席人數：5 人"],
            "dialogs": [], "targets": [{"label": "檔案", "role": "menu", "center_x": 62.5, "center_y": 33.4}]},
            ensure_ascii=False)}]}}]}

    from app.agent.providers import gemini
    from app.browser import runtime_router
    from app.security import keystore

    monkeypatch.setattr(gemini, "generate_once", generate_once)
    monkeypatch.setattr(keystore, "get_api_key", lambda p: "test-key")
    monkeypatch.setattr(runtime_router, "picture_model_allowed", lambda: True)
    monkeypatch.setattr(desktop_look.service, "execute", worker.execute)
    monkeypatch.setattr(desktop_look, "VISION_MODEL", "gemini-3.8-flash")
    r = desktop_look._look({"question": "文件內容"})
    assert r.success and r.data["basis"] == "image" and r.data["visible_text"] == ["出席人數：5 人"]
    assert r.data["targets"] == [{"id": "v1", "label": "檔案", "role": "menu"}]
    assert "png" not in json.dumps(r.data) and len(sent) == 1
    model, body = sent[0]
    assert model == "gemini-3.8-flash"
    cfg = body["generationConfig"]
    assert cfg["maxOutputTokens"] == desktop_look.MAX_OUTPUT_TOKENS and cfg["thinkingConfig"] == {"thinkingBudget": 0}
    assert body["contents"][0]["parts"][1]["inline_data"]["mime_type"] == "image/png"
    assert worker._LOOK["targets"]["v1"]["point"] == [150, 220]           # 62.5 / 33.4 of the window


def test_no_picture_leaves_for_a_model_where_that_is_not_allowed(window, monkeypatch):
    from app.browser import runtime_router

    monkeypatch.setattr(desktop_look.service, "execute", worker.execute)
    monkeypatch.setattr(runtime_router, "picture_model_allowed", lambda: False)
    r = desktop_look._look({})
    assert not r.success and r.error_type == "picture_model_not_allowed"


def test_a_visual_click_on_a_send_button_is_asked_about(window):
    from app.agent import safety

    rev = _look_and_remember([{"id": "v1", "label": "傳送", "role": "button", "point": [150, 220]}])
    verdict = safety.evaluate("desktop_click_visual", {"target_id": "v1", "look_revision": rev})
    assert verdict.get("confirmation_required") or verdict.get("risk") in ("medium", "high")
    assert safety.evaluate("desktop_look", {}).get("risk") == "low"


def test_both_tools_stay_unexposed_until_real_machine_evidence():
    from app.tools import registry

    registry.ensure_loaded()
    for name in ("desktop_look", "desktop_click_visual"):
        assert registry._REGISTRY[name].contract()["exposed_to_llm"] is False
