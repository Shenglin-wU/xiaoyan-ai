"""M10-A: task intent, workflow statuses, identity with a role, typing steps and the bounded
multi-step runner (app/visual_action/intent.py, status.py, task.py). Offline: the screens and
the hands are stand-ins; everything between them is the real code."""

from __future__ import annotations

import json

import pytest

from app.visual_action import decide as D
from app.visual_action import intent as I
from app.visual_action import states, status
from app.visual_action import task as T
from app.visual_action.understand import understand


# ── what kind of request it is ─────────────────────────────────────────────────────
@pytest.mark.parametrize("task,kind", [
    ("幫我按「確認預約」", I.PERFORM),                      # 確認 inside a name is not the verb
    ("冬令營的報名表都填好了，幫我按「確認報名」", I.PERFORM),
    ("Click \"Confirm Reservation\"", I.PERFORM),
    ("確認一下預約有沒有成功", I.VERIFY),
    ("幫我檢查付款狀態是不是成功了", I.VERIFY),
    ("Check whether the reservation was confirmed", I.VERIFY),
    ("主管核准了嗎？", I.ASK),
    ("報名的資料寄出去了嗎？", I.ASK),
    ("幫我確認預約", I.UNCLEAR),                             # do it, or check it? asked
])
def test_the_kind_of_request(task, kind):
    assert I.parse(task).kind == kind


def test_steps_are_read_from_the_sentence_with_quoted_arguments():
    it = I.parse("打開「note.txt」，在最後加上『明天交週報』，然後存檔")
    assert [(s.op, s.target, s.text) for s in it.steps] == [("open", "note.txt", ""), ("type", "", "明天交週報"),
                                                            ("save", "", "")]
    it = I.parse("在「姓名」欄填入「王小明」，「人數」填「2」，再按「送出報名」")
    assert [(s.op, s.field or s.control, s.text) for s in it.steps] == [
        ("type", "姓名", "王小明"), ("type", "人數", "2"), ("press", "送出報名", "")]


def test_a_prohibition_is_not_a_step_and_is_kept():
    it = I.parse("在貼文框輸入『週末市集』，然後按「儲存草稿」，先不要發佈")
    assert [s.op for s in it.steps] == ["type", "press"]
    assert "publish" in it.forbidden_kinds


def test_a_quoted_text_with_a_verb_inside_is_still_only_the_text():
    it = I.parse("在「備註」欄填入「請按門鈴後刪除訊息」")
    assert [(s.op, s.field, s.text) for s in it.steps] == [("type", "備註", "請按門鈴後刪除訊息")]


# ── what a status means ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("line,want", [
    ("審核結果：已核准", {status.APPROVED}), ("付款狀態：處理中", {status.PENDING}),
    ("草稿已儲存（共 1 則草稿）", {status.DRAFT_SAVED}), ("已送出，等待審核", {status.SUBMITTED, status.PENDING}),
    ("信件已寄出", {status.SENT}), ("寄送失敗：伺服器沒有回應", {status.FAILED}), ("尚未寄出", {status.PENDING}),
    ("申請已被駁回", {status.REJECTED}), ("預約已完成", {status.BOOKED}),
])
def test_what_a_line_says(line, want):
    assert status.says(line) == want


@pytest.mark.parametrize("needed,lines,verdict", [
    ({status.APPROVED}, ["已核准"], "done"),
    ({status.SENT}, ["已核准"], status.OTHER_STATUS),        # approval is not delivery: 無法確認 (B06 fix)
    ({status.PUBLISHED}, ["已送出，等待審核"], "pending"),     # submitted is not published
    ({status.PAID}, ["訂單已成立", "付款狀態：處理中"], "pending"),
    ({status.SENT}, ["寄送失敗"], "failed"),
    ({status.DRAFT_SAVED}, ["草稿已儲存（共 1 則草稿）"], "done"),
    ({status.APPROVED}, [], "not_shown"),
])
def test_a_task_is_done_by_the_status_it_needs(needed, lines, verdict):
    assert status.verdict(needed, status.on_screen(lines)) == verdict


# ── identity with a role ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("shown,expected,result", [
    ("目前身分：周曉雯（管理委員）", "周曉雯", "ok"),
    ("目前身分：周曉雯(管理委員)", "周曉雯", "ok"),
    ("目前身分：周曉雯（管理委員）", "周曉雯（管理委員）", "ok"),
    ("目前身分：周曉雯（管理委員）", "周曉雯（住戶）", "mismatch"),     # a role the owner named must match
    ("目前身分：周曉雯（管理委員）", "周曉", "mismatch"),              # never a near name
    ("目前身分：周曉雯2", "周曉雯", "mismatch"),
    ("目前身分：周曉雯 管理委員", "周曉雯", "mismatch"),              # no bracket: not a role
])
def test_an_identity_with_a_role_is_the_same_name_exactly(shown, expected, result):
    from app.social import recognize

    assert recognize.identity_status([], shown, expected)["status"] == result


# ── typing steps ───────────────────────────────────────────────────────────────────
def el(role, name, box, **kw):
    return {"role": role, "name": name, "bounds": list(box), "enabled": True, "visible": True, **kw}


def obs(els, title="測試頁", lines=()):
    return {"hwnd": 1, "title": title, "rect": [0, 0, 1000, 800], "elements": els, "ocr_lines": list(lines),
            "screenshot": "", "screenshot_sha256": "x", "url": "", "process": "chrome.exe", "seconds": 0.1}


def _type(task, o, grant=None, surface="website"):
    return D.decide_type(task, understand(task, o, surface=surface), grant=grant)


EDIT = D.Grant(kinds=frozenset({"edit"}))


def test_typing_goes_into_the_field_the_task_names_only():
    o = obs([el("edit", "姓名", (10, 10, 300, 40), value=""), el("edit", "人數", (10, 60, 300, 90), value="")])
    d = _type("在「姓名」欄填入「王小明」", o, EDIT)
    assert d["verdict"] == D.ACT and d["step"]["control"] == "姓名" and d["step"]["mode"] == "replace"
    assert _type("在「地址」欄填入「X」", o, EDIT)["reasons"][0].startswith("field_not_seen")
    two = obs([el("edit", "備註", (10, 10, 300, 40)), el("edit", "備註", (10, 60, 300, 90))])
    assert _type("在「備註」欄填入「素食」", two, EDIT)["reasons"][0].startswith("field_ambiguous")
    # M10-E: typing changes the application's state - without the owner's grant it is asked.
    assert _type("在「姓名」欄填入「王小明」", o)["reasons"] == ["needs_owner_authorization:edit"]


def test_a_password_field_is_never_typed_into():
    o = obs([el("edit", "密碼", (10, 10, 300, 40), password=True), el("text", "登入", (10, 60, 90, 80))])
    assert _type("在「密碼」欄填入「abc12345」", o)["verdict"] == D.STOP


def test_editing_a_document_needs_the_owners_edit_grant():
    o = obs([el("edit", "文字編輯器", (8, 50, 890, 590), value="會議筆記")], title="note.txt - 記事本")
    t = "在最後加上『明天交週報』"
    assert _type(t, o, surface="windows_app")["reasons"] == ["needs_owner_authorization:edit"]
    d = _type(t, o, D.Grant(kinds=frozenset({"edit"})), "windows_app")
    assert d["verdict"] == D.ACT and d["step"]["mode"] == "append"


def test_nothing_is_decided_on_an_empty_read():
    assert D.decide("幫我按「確認預約」", understand("幫我按「確認預約」", obs([]), surface="website"))["reasons"] == \
        ["screen_not_readable"]
    q = "主管核准了嗎？"
    assert D.decide(q, understand(q, obs([]), surface="website"))["verdict"] == D.STOP     # no 「not done」 from nothing


def test_a_question_is_answered_by_the_status_it_asks_about():
    o = obs([el("dataitem", "審核結果", (10, 10, 100, 30)), el("dataitem", "已核准", (110, 10, 200, 30))],
            lines=["審核結果", "已核准"])
    a = D.decide("主管核准了嗎？", understand("主管核准了嗎？", o, surface="website"))["answer"]
    assert a["done"] is True
    a2 = D.decide("信寄出去了嗎？", understand("信寄出去了嗎？", o, surface="website"))["answer"]
    assert a2["done"] is None                                # approved is not sent - nor proof it was not


def test_unclear_is_asked_not_guessed():
    o = obs([el("button", "確認預約", (10, 10, 100, 40))])
    assert D.decide("幫我確認預約", understand("幫我確認預約", o, surface="website"))["verdict"] == D.CLARIFY


# ── the multi-step runner (stand-in for one step's cycle) ──────────────────────────
class Steps:
    """Answers run.run for each step: a state per clause, records what was asked."""

    def __init__(self, states_by_op):
        self.states, self.calls = states_by_op, []

    def __call__(self, clause, hwnd, **kw):
        if kw.get("decide_only"):                 # the preflight's look (M10-D): no input, not a run
            return {"decision": {"verdict": "act", "reasons": []}}
        op = I.parse(clause).steps[0].op if I.parse(clause).steps else "generic"
        self.calls.append((op, kw.get("key")))
        st = self.states.get(op, states.CONFIRMED_SUCCESS)
        return {"state": states.record(attempted=st != states.NOT_ATTEMPTED, result=st if st != states.NOT_ATTEMPTED else ""),
                "decision": {"verdict": "act" if st != states.NOT_ATTEMPTED else "clarify", "reasons": [],
                             "step": {"control": "x"}}, "inputs_sent_this_run": 0 if st == states.NOT_ATTEMPTED else 1}


W = T.Window(1, 1, "website", True)


def test_every_step_runs_its_own_cycle_and_the_task_completes(tmp_path):
    s = Steps({})
    r = T.run_task("在「姓名」欄填入「王小明」，再按「送出報名」", W, out_dir=tmp_path, key="t1", runner=s, grant=D.Grant(kinds=frozenset({"publish"})), 
                   windows_now=lambda: [])
    assert r["completed"] and [c[0] for c in s.calls] == ["type", "press"]
    assert len({c[1] for c in s.calls}) == 2                 # each step its own run key


def test_a_step_not_confirmed_ends_the_task_there(tmp_path):
    s = Steps({"type": states.PENDING})
    r = T.run_task("在「姓名」欄填入「王小明」，再按「送出報名」", W, out_dir=tmp_path, key="t2", runner=s, grant=D.Grant(kinds=frozenset({"publish"})), 
                   windows_now=lambda: [])
    assert r["outcome"] == states.PENDING and r["at_step"] == 0 and [c[0] for c in s.calls] == ["type"]


def test_what_the_task_forbids_is_refused_even_with_a_grant(tmp_path):
    s = Steps({})
    r = T.run_task("在貼文框輸入『週末市集』，然後按「發佈」，先不要發佈", W, out_dir=tmp_path, key="t3",
                   runner=s, grant=D.Grant(kinds=frozenset({"publish"})), windows_now=lambda: [])
    # M10-D: refused before the FIRST input now - the typing is not done either.
    assert r["outcome"] == "held" and "forbidden_by_the_task" in r["reason"] and s.calls == []


def test_too_many_steps_are_not_started(tmp_path):
    many = "，".join(f"在「欄{i}」填入「{i}」" for i in range(I.MAX_PLANNED_STEPS + 1))
    s = Steps({})
    r = T.run_task(many, W, out_dir=tmp_path, key="t4", runner=s, windows_now=lambda: [])
    assert r["outcome"] == "held" and r["reason"].startswith("too_many_steps") and not s.calls


def test_an_opened_item_moves_the_task_to_its_new_window_and_the_saved_file_is_read(tmp_path, monkeypatch):
    f = tmp_path / "note.txt"
    f.write_text("會議筆記\n明天交週報\n", encoding="utf-8")
    shown = iter([[{"window_handle": "1", "title": "files"}],
                  [{"window_handle": "1", "title": "files"}, {"window_handle": "9", "title": "note.txt - 記事本",
                                                              "process_id": 77}]] + [[{"window_handle": "9", "title": "x"}]] * 9)
    seen_windows = []

    def runner(clause, hwnd, **kw):
        if kw.get("decide_only"):                 # the preflight's look (M10-D): no input, not a run
            return {"decision": {"verdict": "act", "reasons": []}}
        seen_windows.append(hwnd)
        op = I.parse(clause).steps[0].op
        return {"state": states.record(attempted=True, result=states.CONFIRMED_SUCCESS),
                "decision": {"verdict": "act", "reasons": [], "step": {"control": "note.txt" if op == "open" else ""}},
                "inputs_sent_this_run": 1}
    monkeypatch.setattr(T, "_folder_of", lambda hwnd: str(tmp_path))      # the Explorer address
    r = T.run_task("打開「note.txt」，在最後加上『明天交週報』，然後存檔",
                   T.Window(1, 1, "windows_app"), out_dir=tmp_path, key="t5", runner=runner,
                   windows_now=lambda: next(shown), grant=D.Grant(kinds=frozenset({"edit"})))
    assert r["completed"] and seen_windows == [1, 9, 9]
    assert r["steps"][-1]["file_check"]["holds_all_typed"]


def test_a_saved_file_without_the_edit_is_not_completion(tmp_path, monkeypatch):
    f = tmp_path / "note.txt"
    f.write_text("會議筆記\n", encoding="utf-8")
    shown = iter([[{"window_handle": "1", "title": "files"}],
                  [{"window_handle": "1", "title": "f"}, {"window_handle": "9", "title": "note.txt - 記事本",
                                                          "process_id": 77}]] + [[]] * 9)

    def runner(clause, hwnd, **kw):
        if kw.get("decide_only"):                 # the preflight's look (M10-D): no input, not a run
            return {"decision": {"verdict": "act", "reasons": []}}
        op = I.parse(clause).steps[0].op
        return {"state": states.record(attempted=True, result=states.CONFIRMED_SUCCESS),
                "decision": {"verdict": "act", "reasons": [], "step": {"control": "note.txt" if op == "open" else ""}},
                "inputs_sent_this_run": 1}
    monkeypatch.setattr(T, "_folder_of", lambda hwnd: str(tmp_path))
    r = T.run_task("打開「note.txt」，在最後加上『明天交週報』，然後存檔", T.Window(1, 1, "windows_app"),
                   out_dir=tmp_path, key="t6", runner=runner, windows_now=lambda: next(shown),
                   grant=D.Grant(kinds=frozenset({"edit"})))
    assert not r["completed"] and r["reason"] == "saved_file_does_not_hold_the_edit"


def test_a_task_run_again_does_not_redo_its_confirmed_steps(tmp_path):
    s = Steps({"press": states.PENDING})
    T.run_task("在「姓名」欄填入「王小明」，再按「送出報名」", W, out_dir=tmp_path, key="t7", runner=s, grant=D.Grant(kinds=frozenset({"publish"})), 
               windows_now=lambda: [])
    s2 = Steps({})
    r = T.run_task("在「姓名」欄填入「王小明」，再按「送出報名」", W, out_dir=tmp_path, key="t7", runner=s2, grant=D.Grant(kinds=frozenset({"publish"})), 
                   windows_now=lambda: [])
    assert r["completed"] and [c[0] for c in s2.calls] == ["press"]          # the typing is not done again


def test_the_whole_cycle_with_a_typing_step(tmp_path):
    """run.run end to end on stand-in screens: a typing step is verified by what the field holds."""
    from app.visual_action import run as R

    before = obs([el("edit", "姓名", (10, 10, 300, 40), value="")])
    after = obs([el("edit", "姓名", (10, 10, 300, 40), value="王小明")])
    seq = iter([before, after, after])
    hands = []

    def actor(o, step, *, cancelled=None, before_input=None):
        before_input()
        hands.append(step)
        return {"sent": True, "marked": True}
    r = R.run("在「姓名」欄填入「王小明」", 1, surface="website", allowed_pids=[1], out_dir=tmp_path,
              observer=lambda h, **kw: {**next(seq), "screenshot_sha256": "s"}, actor=actor,
              windows_now=lambda: [], tries=2, gap_s=0, decider=D.decide_type,
              grant=D.Grant(kinds=frozenset({"edit"})))
    assert r["state"]["state"] == states.CONFIRMED_SUCCESS and hands[0]["text"] == "王小明"
