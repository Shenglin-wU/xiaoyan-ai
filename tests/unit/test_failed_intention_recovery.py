"""A failed intention is recognised whichever tool tries it again (visual live test 9705e83f,
2026-12-03): desktop_save_as failed, the agent pressed Esc and clicked 「存檔」 on the same dialog -
another tool, the same attempt, the same result. Also: the runner's verdict on what was edited,
the tools the task is given, and a reply that never claimed a file is not 「corrected」.
Offline: stand-in calls only."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app.agent import recovery, router

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("autonomous_visual_notepad_live",
                                               ROOT / "scripts" / "autonomous_visual_notepad_live.py")
vis = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vis)

NOTEPAD = {"window_title": "會議紀錄_原始.txt - 記事本",
           "visible_text": ["會議紀錄", "日期：2026-12-03", "地點：三樓會議室", "出席人數：5 人", "結論：待確認"]}
SAVE_AS = {"window_title": "另存新檔", "visible_text": ["檔案名稱(N): C:\\t\\會議紀錄_修改.txt", "存檔(S)", "取消"]}
NEW_DOC = {"window_title": "未命名 - 記事本", "visible_text": []}
SAVE_PATH = {"path": "C:\\t\\會議紀錄_修改.txt"}
REPLACE_ERROR = "另存新檔視窗實際要存到一個已經存在的檔案，不是你要的「會議紀錄_修改.txt」"


@pytest.mark.parametrize("tool,args,label,intent", [
    ("desktop_save_as", SAVE_PATH, "", "submit"),
    ("desktop_click_visual", {}, "存檔(S)", "submit"),
    ("desktop_click", {}, "Save", "submit"),
    ("desktop_click_visual", {}, "確定", "submit"),
    ("desktop_press_key", {"key": "Enter"}, "", "submit"),
    ("desktop_press_key", {"key": "Alt+S"}, "", "submit"),
    ("desktop_click_visual", {}, "存檔類型(T) 下拉選單", ""),      # a field, not the button
    ("desktop_click_visual", {}, "否(N)", ""),
    ("desktop_press_key", {"key": "Escape"}, "", ""),
    ("desktop_set_text", {"text": "x"}, "", ""),
])
def test_the_same_intention_through_different_tools(tool, args, label, intent):
    assert recovery.intent_of(tool, args, label) == intent


def test_the_second_live_run_is_refused_at_the_visual_save_and_stopped_on_insisting():
    t = recovery.Tracker()
    t.observed("desktop_look", NOTEPAD)
    t.acted("desktop_set_text", {"text": "出席人數：7 人"})
    note = t.failed("desktop_save_as", SAVE_PATH, error_type="save_target_was_another_file", error=REPLACE_ERROR)
    assert "想做的：另存成「會議紀錄_修改.txt」" in note and "實際結果" in note and "同一個嘗試" in note
    assert t.acted("desktop_press_key", {"key": "Escape"}) == ""        # backing out is fine
    t.observed("desktop_look", SAVE_AS)
    first = t.before("desktop_click_visual", {"target_id": "v4"}, label="存檔(S)")
    assert first is not None and not first["stop"] and first["data"]["same_intention"]
    assert first["data"]["intended"] == "另存成「會議紀錄_修改.txt」" and "已經存在" in first["data"]["actual"]
    assert t.before("desktop_press_key", {"key": "Enter"})["stop"]       # Enter is the same attempt again


def test_a_meaningful_change_allows_a_new_attempt_and_success_clears_the_failure():
    t = recovery.Tracker()
    t.failed("desktop_save_as", SAVE_PATH, error_type="save_target_was_another_file", error=REPLACE_ERROR)
    t.acted("desktop_open_app", {"app_name": "記事本"})              # a different way: a new document
    t.observed("desktop_look", NEW_DOC)
    t.acted("desktop_set_text", {"text": "會議紀錄"})
    assert t.before("desktop_save_as", SAVE_PATH) is None
    t.acted("desktop_save_as", SAVE_PATH, verified=True)
    assert t.failed_submit is None


def test_backing_out_right_after_a_submit_means_it_did_not_work():
    t = recovery.Tracker()
    t.observed("desktop_look", SAVE_AS)
    t.acted("desktop_click_visual", {"target_id": "v2"}, label="存檔(S)")
    t.observed("desktop_look", {"window_title": "確認另存新檔", "visible_text": ["已經存在", "是(Y)", "否(N)"]})
    note = t.acted("desktop_click_visual", {"target_id": "v2"}, label="否(N)")
    assert "想做的：按「存檔(S)」" in note and "退出" in note
    t.observed("desktop_look", SAVE_AS)
    assert t.before("desktop_click_visual", {"target_id": "v9"}, label="Save")["data"]["same_intention"]


def test_a_safety_refusal_is_not_an_outcome_and_lets_nothing_through():
    t = recovery.Tracker()
    for err in ("blocked_by_safety", "outside_this_test", "save_dialog_not_of_this_window", "password_entry_refused"):
        assert t.failed("desktop_save_as", SAVE_PATH, error_type=err, error="x") == ""
    assert t.failed_submit is None and t.before("desktop_save_as", SAVE_PATH) is None


def test_three_failed_attempts_end_the_task_even_after_changes():
    t = recovery.Tracker()
    for _ in range(recovery.MAX_FAILED_SUBMITS):
        assert t.before("desktop_save_as", SAVE_PATH) is None
        t.failed("desktop_save_as", SAVE_PATH, error_type="save_not_confirmed", error="沒有存出來")
        t.acted("desktop_set_text", {"text": "改一下"})
    stop = t.before("desktop_save_as", SAVE_PATH)
    assert stop is not None and stop["stop"] and "任務還沒有完成" in stop["message"]


def test_working_through_steps_with_different_submits_on_new_screens_is_progress():
    t = recovery.Tracker()
    for page in ("第一步", "第二步", "第三步"):
        t.observed("desktop_look", {"window_title": "安裝精靈", "visible_text": [page, "下一步"]})
        assert t.before("desktop_click_visual", {"target_id": "v1"}, label="確定") is None
        t.acted("desktop_click_visual", {"target_id": "v1"}, label="確定")


# ---- the runner's verdict: what was edited, and was the number seen first -------------------------
def _call(tool, ok=True, **kw):
    return {"tool": tool, "success": ok, **kw}


SECOND_RUN = [
    _call("file_list"), _call("desktop_open_app"), _call("desktop_press_key", args={"key": "Ctrl+O"}),
    _call("desktop_type_text", args={"text": "C:\\t\\test_files\\會議紀錄_原始.txt"}, window={"class": "#32770"}),
    _call("desktop_press_key", args={"key": "Enter"}),
    _call("desktop_look", seen={"visible_text": list(vis.FIXTURE_LINES)}),
    _call("desktop_set_text", args={"text": "會議紀錄\n出席人數：7 人"}, window={"class": "Notepad"}),
    _call("desktop_save_as", ok=False)]


def test_typing_a_path_into_the_open_dialog_is_not_editing_the_document():
    v = vis.judge_visual(SECOND_RUN, None, vis.fixture_bytes(),
                         __import__("hashlib").sha256(vis.fixture_bytes()).hexdigest(), interventions=[], stopped="")
    assert v["looked_before_first_edit"] and v["number_seen_in_pixels_before_editing"] and v["visual"]
    assert v["first_document_edit"]["tool"] == "desktop_set_text" and v["result"] == "FAIL"
    assert "did_not_look_before_editing" not in v["why_not_pass"]
    without_window = [dict(c, window={}) for c in SECOND_RUN]          # the path alone also says it
    assert vis.judge_visual(without_window, None, vis.fixture_bytes(), "x", interventions=[], stopped="")["visual"]


def test_an_edit_before_the_number_was_seen_is_not_visual():
    early = [_call("desktop_open_app"), _call("desktop_set_text", args={"text": "出席人數：7 人"}, window={"class": "Notepad"}),
             _call("desktop_look", seen={"visible_text": list(vis.FIXTURE_LINES)})]
    v = vis.judge_visual(early, None, vis.fixture_bytes(), "x", interventions=[], stopped="")
    assert not v["visual"] and "number_not_seen_in_pixels_before_editing" in v["why_not_pass"]


def test_the_task_is_given_its_tools_from_the_start():
    assert "request_tools" not in vis.ALLOWED_TOOLS
    assert vis.ALLOWED_TOOLS.isdisjoint(vis.UIA_READ_TOOLS | vis.CONTENT_READ_TOOLS)
    assert not any(t.startswith("file_") and t not in ("file_list", "file_get_info") for t in vis.ALLOWED_TOOLS)


# ---- a reply that never claimed a file is not 「corrected」 ----------------------------------------
def test_only_a_claimed_file_is_checked_against_the_disk(tmp_path):
    missing = tmp_path / "會議紀錄_修改.txt"
    said = {
        "attempted": f"看過「另存新檔」的畫面：目前檔案名稱輸入欄內選取了完整路徑「{missing}」，可直接鍵入新檔名。",
        "not_made": f"檔案還沒有存出來：{missing}。",
        "claimed": f"已經另存成 {missing}。",
        "located": f"另一份在 {missing}。",
    }
    out = {}
    for k, text in said.items():
        env = {"friendly_message": text}
        router._never_point_at_a_file_that_is_not_there(env)
        out[k] = "更正" in env["friendly_message"]
    assert out == {"attempted": False, "not_made": False, "claimed": True, "located": True}
