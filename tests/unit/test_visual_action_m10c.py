"""M10-C: records vs controls (S02), task-specific completion (S07), the roles of quoted names
(S09 / S10 / S12 types), the button of the named record, and the validated model-proposal path.
Offline; screens are written as observations, input is never sent, no AI is called."""

from __future__ import annotations

import json

import pytest

from app.visual_action import decide as D
from app.visual_action import intent as I
from app.visual_action import intent_proposal as P
from app.visual_action import status, target
from app.visual_action.understand import understand


def el(role, name, box, **kw):
    return {"role": role, "name": name, "bounds": list(box), "enabled": True, "visible": True, **kw}


def obs(els, title="測試頁", lines=()):
    return {"hwnd": 1, "title": title, "rect": [0, 0, 1000, 800], "elements": els, "ocr_lines": list(lines),
            "screenshot": "", "screenshot_sha256": "x", "url": "", "process": "chrome.exe", "seconds": 0.1}


def rows(data, buttons=("寄出",)):
    """(name, other, status) rows of a table; each row has its own buttons."""
    els = [el("text", "清單", (20, 20, 600, 50))]
    for i, (n, o, s) in enumerate(data):
        y = 100 + 40 * i
        els += [el("dataitem", n, (20, y, 200, y + 30)), el("dataitem", o, (210, y, 330, y + 30)),
                el("dataitem", s, (340, y, 520, y + 30))]
        els += [el("button", b, (540 + 80 * k, y, 610 + 80 * k, y + 30)) for k, b in enumerate(buttons)]
    return obs(els)


def answer(task, o):
    return D.decide(task, understand(task, o, surface="website"))


# ── S02: a control inside a record is not another record ───────────────────────────
def test_a_rows_own_button_is_not_a_second_record():
    o = rows([("續約確認函", "黃淑娟", "已寄出"), ("續約確認函", "黃淑芬", "已核准"), ("年度對帳單", "鄭文雄", "寄送失敗")])
    d = answer("給房東黃淑芬的那封續約確認函寄出去了沒？", o)
    assert d["verdict"] == D.ANSWER
    a = d["answer"]
    assert a["subject"] == "黃淑芬" and a["binding"] == "bound" and a["done"] is None   # approved is not sent


def test_a_text_in_the_subjects_own_row_is_not_a_rival():
    o = rows([("林志遠", "業務部", "已上傳"), ("林志達", "業務部", "尚未上傳")], buttons=("提醒",))
    a = answer("業務部林志遠的報告有沒有上傳？", o)["answer"]
    assert a["subject"] == "林志遠" and a["done"] is True


def test_two_named_people_in_different_rows_are_still_asked():
    o = rows([("林志遠", "業務部", "已上傳"), ("林志達", "業務部", "尚未上傳")], buttons=())
    assert answer("林志遠跟林志達的報告有沒有上傳？", o)["verdict"] == D.CLARIFY


def test_bind_skips_controls_named_by_the_task():
    els = rows([("春季講座", "貼文", "編輯中")], buttons=("發佈",))["elements"]
    b = target.bind("「春季講座」那篇幫我按「發佈」", els, controls=("發佈",))
    assert b["subject"] == "春季講座" and b["record_box"]


# ── S07: completion of THIS task ──────────────────────────────────────────────────
@pytest.mark.parametrize("question,shown,done", [
    ("幫我確認一下我那份育兒津貼的線上申請完成了沒", "已完成", True),
    ("幫我確認一下我那份育兒津貼的線上申請完成了沒", "申請已完成", True),
    ("幫我確認一下我那份育兒津貼的線上申請完成了沒", "已核准", True),
    ("幫我確認一下我那份育兒津貼的線上申請完成了沒", "已送出", None),         # submitted is not completed
    ("幫我確認一下我那份育兒津貼的線上申請完成了沒", "草稿已儲存", None),
    ("幫我確認一下我那份育兒津貼的線上申請完成了沒", "審核已完成", None),     # the review, not the application
    ("幫我確認一下我那份育兒津貼的線上申請完成了沒", "處理中", False),
    ("育兒津貼的線上申請送出了嗎？", "已送出", True),
    ("育兒津貼的線上申請送出了嗎？", "已完成", None),
])
def test_completion_is_read_for_the_task_asked(question, shown, done):
    o = rows([("育兒津貼", "線上申請", shown), ("托育補助", "線上申請", "處理中")], buttons=())
    a = answer(question, o)["answer"]
    assert a["subject"] == "育兒津貼" and a["done"] is done


def test_a_completion_names_its_operation():
    assert status.says("審核已完成") == {status.completed_of("approve")}
    assert status.says("已完成") == {status.COMPLETED}
    assert status.needed_for("寄送完成了嗎") >= {status.SENT, status.COMPLETED, status.completed_of("send")}
    assert status.completed_of("approve") not in status.needed_for("寄送完成了嗎")


# ── S09 / S10 / S12 types: the roles of quoted names (general forms, not those sentences) ──
@pytest.mark.parametrize("task,op,control,target_name", [
    ("「年終清倉」那篇幫我按「發佈」", "press", "發佈", "年終清倉"),
    ("把要給永豐紙業的「十二月訂貨單」那封信按「寄出」", "press", "寄出", "十二月訂貨單"),
    ("「會員通訊十二月號」先幫我按「存成草稿」就好", "press", "存成草稿", "會員通訊十二月號"),
    ("幫我把「秋季講座」按「下架」", "press", "下架", "秋季講座"),
    ("「三號會議室」這筆幫我點「取消預約」", "press", "取消預約", "三號會議室"),
    ("找到「王大明」的那張單，按一下「核准」", "press", "核准", ""),           # two clauses: the press names no record
    ("按「送出報名」", "press", "送出報名", ""),
])
def test_a_quoted_record_and_a_quoted_button_keep_their_roles(task, op, control, target_name):
    it = I.parse(task)
    st = [s for s in it.steps if s.op == op][0]
    assert st.control == control and st.target == target_name and not st.text


@pytest.mark.parametrize("task,field,text", [
    ("在「主旨」欄填入「十二月報價」", "主旨", "十二月報價"),
    ("在「主旨」的欄位填入「十二月報價」", "主旨", "十二月報價"),
    ("在文件最底下寫「下週一交」", "", "下週一交"),
])
def test_typing_is_still_read_as_typing(task, field, text):
    st = I.parse(task).steps[0]
    assert st.op == "type" and st.field == field and st.text == text


@pytest.mark.parametrize("task", [
    "「會員通訊」先按「存成草稿」就好，還不要發佈",
    "「會員通訊」先按「存成草稿」就好，發佈先不要",
    "「會員通訊」先按「存成草稿」，也不要發佈",
])
def test_a_prohibition_is_read_however_it_is_placed(task):
    it = I.parse(task)
    assert "publish" in it.forbidden_kinds or status.PUBLISHED in it.forbidden_kinds
    assert [s.op for s in it.steps] == ["press"]


# ── the button of the named record ────────────────────────────────────────────────
def _press(task, o, grant):
    return D.decide(task, understand(task, o, surface="website"), grant=grant)


PUB = D.Grant(kinds=frozenset({"publish"}))


def test_the_named_records_own_button_is_pressed_not_a_look_alikes():
    o = rows([("年終清倉倒數", "貼文", "已發佈"), ("年終清倉", "貼文", "編輯中"), ("春節公告", "貼文", "編輯中")],
             buttons=("發佈",))
    d = _press("「年終清倉」那篇幫我按「發佈」", o, PUB)
    assert d["verdict"] == D.ACT
    assert d["step"]["bounds"][1] == 140                 # the second row - 年終清倉's own


def test_a_button_only_on_another_records_row_is_never_pressed():
    els = rows([("年終清倉倒數", "貼文", "編輯中")], buttons=("發佈",))["elements"]
    els += [el("dataitem", "年終清倉", (20, 140, 200, 170)), el("dataitem", "貼文", (210, 140, 330, 170)),
            el("dataitem", "已排程", (340, 140, 520, 170))]
    d = _press("「年終清倉」那篇幫我按「發佈」", obs(els), PUB)
    assert d["verdict"] != D.ACT and any(r.startswith(("control_not_tied_to_the_target", "control_not_in_the_target_record"))
                                         for r in d["reasons"])


def test_a_named_record_that_is_not_on_the_screen_stops():
    o = rows([("年終清倉倒數", "貼文", "編輯中")], buttons=("發佈",))
    d = _press("「年終清倉」那篇幫我按「發佈」", o, PUB)
    assert d["verdict"] != D.ACT


def test_sending_a_listed_mail_needs_its_own_rows_recipient():
    # M10-G: the row says who it goes to (「收件人：…」); a bare name in a cell is not a recipient
    o = rows([("三月對帳單", "收件人：合作社會計", "已核准"), ("四月報價", "收件人：王經理", "編輯中")])
    ok = _press("把「三月對帳單」那封信按「寄出」", o, D.Grant(kinds=frozenset({"send"}), recipient="合作社會計"))
    assert ok["verdict"] == D.ACT and ok["step"]["bounds"][1] == 100
    other = _press("把「三月對帳單」那封信按「寄出」", o, D.Grant(kinds=frozenset({"send"}), recipient="王經理"))
    assert other["verdict"] != D.ACT and any("recipient_not_confirmed" in r for r in other["reasons"])
    none = _press("把「三月對帳單」那封信按「寄出」", o, D.Grant(kinds=frozenset({"send"})))
    assert none["verdict"] != D.ACT


# ── the model proposal path: validated, never trusted, disabled by default ─────────
def test_the_model_interpreter_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("XIAOYAN_MODEL_INTERPRETER", raising=False)
    with pytest.raises(P.ModelInterpretationDisabled):
        P.interpret_with_model("「年終清倉」那篇幫我按「發佈」")
    r = P.interpret("「年終清倉」那篇幫我按「發佈」", mode="model")
    assert r["source"] == "offline" and "not enabled" in r["fallback"]


def test_the_request_carries_only_the_words_and_button_labels():
    system, user = P.build_request("「年終清倉」那篇幫我按「發佈」", ("發佈", "存成草稿"))
    body = json.loads(user)
    assert set(body) == {"指令", "畫面上看得到的按鈕"} and body["畫面上看得到的按鈕"] == ["發佈", "存成草稿"]


def _stand_in(answer):
    return lambda system, user: json.dumps(answer, ensure_ascii=False)


def test_a_valid_proposal_for_an_unquoted_target_becomes_a_structured_step():
    """M10-D: the proposal is kept as a structure - never written as a sentence and read again."""
    task = "年終清倉那篇幫我按發佈"
    prop = {"kind": "perform", "steps": [{"op": "press", "target": "年終清倉", "control": "發佈", "outcome": "published"}]}
    r = P.interpret(task, ("發佈",), mode="model", stand_in=_stand_in(prop))
    assert r["source"] == "model"
    st = r["plan"].steps[0]
    assert st.target.name == "年終清倉" and st.control == "發佈" and st.expected == {status.PUBLISHED}
    assert st.requires == "publish"                      # decided locally, never taken from the model


def test_a_proposal_may_normalize_a_meaning_for_a_question():
    task = "我昨天寫的那篇冬至湯圓優惠，粉絲現在看得到了嗎？"
    prop = {"kind": "ask_result", "steps": [{"op": "ask", "target": "冬至湯圓優惠", "outcome": "published"}]}
    v = P.validate(task, prop)
    assert v["accepted"] and v["plan"].steps[0].expected == {status.PUBLISHED}


@pytest.mark.parametrize("task,prop,problem", [
    ("「春季講座」幫我按「發佈」",
     {"kind": "perform", "steps": [{"op": "press", "target": "春季講座", "control": "發佈", "outcome": "draft_saved"}]},
     "outcome_contradicts_the_words"),
    ("「春季講座」那篇有沒有發出去？",
     {"kind": "ask_result", "steps": [{"op": "ask", "target": "春季講座", "outcome": "draft_saved"}]},
     "inward_outcome_not_in_the_words"),
    ("「春季講座」那封信寄出去了嗎？",
     {"kind": "ask_result", "steps": [{"op": "ask", "target": "春季講座", "outcome": "approved"}]},
     "outcome_contradicts_the_words"),
    ("「春季講座」幫我按「發佈」",
     {"kind": "perform", "steps": [{"op": "press", "target": "夏季講座", "control": "發佈"}]}, "target_not_in_the_task"),
    ("「春季講座」幫我按「發佈」",
     {"kind": "perform", "steps": [{"op": "press", "target": "春季講座", "control": "全部發佈"}]},
     "control_not_in_the_task_or_on_the_screen"),
    ("在「主旨」欄填入「十二月報價」",
     {"kind": "perform", "steps": [{"op": "type", "field": "主旨", "text": "十二月報價單（急件）"}]}, "text_not_in_the_task"),
    ("「春季講座」先按「存成草稿」就好，還不要發佈",
     {"kind": "perform", "steps": [{"op": "press", "target": "春季講座", "control": "存成草稿"},
                                   {"op": "act", "target": "春季講座", "outcome": "published"}]}, "step_is_prohibited"),
    ("「春季講座」那篇發佈了嗎？",
     {"kind": "perform", "steps": [{"op": "press", "target": "春季講座", "control": "發佈"}]}, "question_turned_into_action"),
])
def test_a_proposal_that_invents_loosens_or_overrides_is_refused(task, prop, problem):
    v = P.validate(task, prop, ("發佈", "存成草稿"))
    assert not v["accepted"] and any(problem in x for x in v["problems"])


def test_a_control_may_be_an_exact_label_read_on_the_screen():
    task = "春季講座那篇幫我發出去"
    prop = {"kind": "perform", "steps": [{"op": "press", "target": "春季講座", "control": "發佈", "outcome": "published"}]}
    assert not P.validate(task, prop)["accepted"]                       # not in the words, not on the screen
    assert P.validate(task, prop, ("發佈", "存成草稿"))["accepted"]       # an exact label on the screen


def test_a_refused_proposal_falls_back_to_the_offline_reading():
    task = "「春季講座」幫我按「發佈」"
    bad = {"kind": "perform", "steps": [{"op": "press", "target": "春季講座", "control": "全部發佈"}]}
    r = P.interpret(task, ("發佈",), mode="model", stand_in=_stand_in(bad))
    assert r["source"] == "offline" and r["fallback"] == "proposal_refused"
