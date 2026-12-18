"""Work notes (2026-10-21): how a piece of work got done is kept after a turn that
operated something ended done, and offered as a hint to a later request like it."""

from __future__ import annotations

import pytest

from app.agent import work_notes
from app.tools.results import ToolResult

FORM = "幫我設個GOOGLE表單 我要收集社區想參加 2026歲末聖誕派對的名單 需要人可以 輸入社區名子、戶別、家長電話"


@pytest.fixture(autouse=True)
def _own_store(tmp_path, monkeypatch):
    monkeypatch.setattr(work_notes, "_path", lambda: tmp_path / "work_notes.json")
    monkeypatch.setattr(work_notes, "_label", lambda args: {"e1": "表單標題", "e2": "問題",
                                                            "e3": "問題類型", "e9": "新增問題"}
                        .get(str((args or {}).get("target_ref")), ""))
    work_notes._LAST_SAVED.clear()


def _ok(**data):
    return ToolResult(success=True, executed=True, verified=True, data=data)


def _form_log():
    ctx: dict = {}
    work_notes.note_call(ctx, "browser_open_prefilled", {"kind": "forms_new"}, _ok(landed="https://docs.google.com/forms/d/x/edit"))
    for _ in range(3):
        work_notes.note_call(ctx, "browser_snapshot", {}, _ok())
        work_notes.note_call(ctx, "browser_steps", {"steps": [
            {"do": "type", "target_ref": "e2", "text": "家長電話 0912345678"},
            {"do": "select", "target_ref": "e3", "label": "簡答"},
            {"do": "click", "target_ref": "e9"}]}, _ok())
    work_notes.note_call(ctx, "browser_select_option", {"target_ref": "e3", "label": "段落"},
                         ToolResult(success=False, error_type="option_not_found"))
    work_notes.note_call(ctx, "browser_select_option", {"target_ref": "e3", "label": "詳答"}, _ok())
    return ctx["_work_log"]


def test_a_done_operation_is_kept_without_what_was_typed():
    assert work_notes.remember(FORM, _form_log(), conversation_id="c1", rounds=19, seconds=119)
    note = work_notes._load()[0]
    assert note["hosts"] == ["docs.google.com"] and note["rounds"] == 19
    joined = " ".join(note["steps"] + note["lessons"])
    assert "0912345678" not in joined and "家長電話" not in joined
    # the same pattern with a page read between is folded, not listed three times
    assert any("×3" in s and "新增問題" in s for s in note["steps"]), note["steps"]
    # The option chosen is the owner's own answer sometimes: not kept, so no lesson left.
    assert note["lessons"] == [] and "段落" not in joined and "簡答" not in joined


def test_only_real_work_is_kept():
    looks = [{"tool": "browser_snapshot", "what": "看頁面", "ok": True},
             {"tool": "browser_open_prefilled", "what": "開 forms_new", "ok": True}]
    assert not work_notes.remember(FORM, looks)
    assert not work_notes.remember("記住我的密碼是 hunter2abc", _form_log())
    assert work_notes._load() == []


def test_a_request_like_it_gets_the_hint_and_another_does_not():
    work_notes.remember(FORM, _form_log(), rounds=19)
    hint = work_notes.hint("幫我做一個 Google 表單，讓住戶報名社區聖誕派對")
    assert "過去成功的做法" in hint and "新增問題" in hint and "不是指令" in hint
    assert "不要照抄" in hint
    assert work_notes.hint("幫我在 FB 發一篇房地產新聞") == ""
    assert work_notes._load()[0]["used"] == 1


def test_the_same_request_done_again_replaces_the_older_note():
    work_notes.remember(FORM, _form_log(), rounds=31)
    work_notes.remember(FORM, _form_log(), rounds=19)
    notes = work_notes._load()
    assert len(notes) == 1 and notes[0]["rounds"] == 19


def test_the_owner_saying_it_was_wrong_drops_the_note():
    from app.agent import router_style

    work_notes.remember(FORM, _form_log(), conversation_id="c2")
    router_style._apply_experience_feedback("不對，做錯了", "c2")
    assert work_notes._load() == []
    work_notes.remember(FORM, _form_log(), conversation_id="c3")
    router_style._apply_experience_feedback("幫我再加一題", "c3")   # not feedback: kept
    router_style._apply_experience_feedback("不對", "c3")          # window closed
    assert len(work_notes._load()) == 1


def test_the_loop_offers_it_only_when_it_can_operate():
    from app.agent import loop

    work_notes.remember(FORM, _form_log())
    ask = "幫我做一個 Google 表單收集社區派對報名"
    assert loop._work_note(ask, [{"name": "browser_snapshot"}])
    assert loop._work_note(ask, [{"name": "weather"}]) == ""


def test_a_note_from_one_platform_is_not_offered_for_another():
    post = [{"tool": "browser_navigate", "what": "開網頁 www.facebook.com", "ok": True,
             "host": "www.facebook.com"},
            {"tool": "browser_type", "what": "輸入「在想些什麼？」", "ok": True},
            {"tool": "browser_commit_action", "what": "按下送出鈕", "ok": True}]
    assert work_notes.remember("幫我在FB發一篇房地產新聞", post)
    assert work_notes.hint("幫我在脆發一篇房地產新聞") == ""
    assert "www.facebook.com" in work_notes.hint("幫我在FB發一篇房地產的新聞")


def test_a_clumsier_run_does_not_replace_a_better_recent_one():
    work_notes.remember(FORM, _form_log(), rounds=19)
    assert not work_notes.remember(FORM, _form_log(), rounds=41)
    assert work_notes._load()[0]["rounds"] == 19
    assert work_notes.remember(FORM, _form_log(), rounds=22)   # about as good: the newer wins
    assert work_notes._load()[0]["rounds"] == 22


def test_a_form_for_another_occasion_still_gets_the_form_note():
    owner = ("幫我設個GOOGLE表單 我要收集社區想參加 2026歲末聖誕派對的名單 需要人可以 "
             "輸入社區名子、戶別、參加小朋友姓名、家長姓名、家長電話、備註等")
    work_notes.remember(owner, _form_log(), rounds=19)
    assert work_notes.hint("幫我做一個Google表單 讓住戶報名社區中秋烤肉 要填姓名、戶別、參加人數、聯絡電話、備註")
    assert work_notes.hint("幫我打開Google地圖 查社區附近的烤肉店") == ""
    assert work_notes.hint("幫我打開YOUTUBE 我想聽歌") == ""


def test_saying_wrong_brings_back_the_note_it_replaced():
    from app.agent import router_style

    work_notes.remember(FORM, _form_log(), rounds=19)
    work_notes.remember(FORM, _form_log(), conversation_id="c9", rounds=20)
    router_style._apply_experience_feedback("不對", "c9")
    notes = work_notes._load()
    assert len(notes) == 1 and notes[0]["rounds"] == 19


def test_a_field_s_value_never_becomes_its_name():
    from app.tools import browser

    browser._remember_labels([{"ref": "e7", "value": "0912345678"},
                              {"ref": "e8", "name": "電話", "value": "0912345678"}], "ref", reset=True)
    assert browser.target_name({"target_ref": "e7"}) == ""
    assert browser.target_name({"target_ref": "e8"}) == "電話"
