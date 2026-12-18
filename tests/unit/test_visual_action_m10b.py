"""M10-B: target-specific evidence, structural task understanding, a validated (disabled) model
proposal path, authorization scope, and desktop ownership. Offline; screens are written as
observations, input is never sent."""

from __future__ import annotations

import pytest

from app.visual_action import decide as D
from app.visual_action import desktop_owner, intent_proposal, target
from app.visual_action import intent as I
from app.visual_action.understand import understand


def el(role, name, box, **kw):
    return {"role": role, "name": name, "bounds": list(box), "enabled": True, "visible": True, **kw}


def obs(els, title="測試頁", lines=()):
    return {"hwnd": 1, "title": title, "rect": [0, 0, 1000, 800], "elements": els, "ocr_lines": list(lines),
            "screenshot": "", "screenshot_sha256": "x", "url": "", "process": "chrome.exe", "seconds": 0.1}


def table(rows):
    """One row per (name, dept, status), the way a report list reads."""
    els = [el("text", "健康檢查報告上傳狀況", (20, 20, 600, 50))]
    for i, (n, d, s) in enumerate(rows):
        y = 100 + 40 * i
        els += [el("dataitem", n, (20, y, 140, y + 30)), el("dataitem", d, (150, y, 260, y + 30)),
                el("dataitem", s, (270, y, 520, y + 30)), el("button", "提醒上傳", (540, y, 640, y + 30))]
    return obs(els)


ASK = "幫我確認一下黃志明的健康檢查報告有沒有上傳"


def answer(task, o):
    return D.decide(task, understand(task, o, surface="website"))


# ── Priority 1: the record the question is about ───────────────────────────────────
def test_the_status_is_read_from_the_subjects_own_row_not_a_look_alikes():
    o = table([("黃志銘", "業務部", "已上傳（11月18日）"), ("黃志明", "業務部", "尚未上傳"),
               ("黃智明", "財務部", "已上傳（11月15日）")])
    a = answer(ASK, o)["answer"]
    assert a["subject"] == "黃志明" and a["binding"] == "bound" and a["done"] is False


def test_the_subjects_own_upload_is_done():
    o = table([("黃志銘", "業務部", "尚未上傳"), ("黃志明", "業務部", "已上傳（11月18日）")])
    assert answer(ASK, o)["answer"]["done"] is True


def test_a_subject_with_a_role_in_brackets_is_found_by_its_exact_name():
    o = table([("黃志明（業務部）", "", "已上傳"), ("黃志銘（業務部）", "", "尚未上傳")])
    a = answer(ASK, o)["answer"]
    assert a["subject"] == "黃志明" and a["done"] is True


def test_a_subject_that_is_not_on_the_screen_cannot_be_verified():
    o = table([("黃志銘", "業務部", "已上傳"), ("黃智明", "財務部", "已上傳")])
    a = answer("「黃志明」的報告有沒有上傳？", o)["answer"]
    assert a["done"] is None and a["status"] == "target_absent"          # never 「not done」 from absence


def test_no_named_subject_on_a_screen_of_several_records_is_asked():
    o = table([("黃志銘", "業務部", "已上傳"), ("黃智明", "財務部", "尚未上傳")])
    assert answer("報告有沒有上傳？", o)["verdict"] == D.CLARIFY


def test_two_records_of_the_same_subject_are_asked():
    o = table([("黃志明", "業務部", "已上傳"), ("黃志明", "財務部", "尚未上傳")])
    assert answer(ASK, o)["verdict"] == D.CLARIFY


def test_a_single_record_page_is_read_whole():
    o = obs([el("dataitem", "假別", (20, 100, 120, 130)), el("dataitem", "特休", (130, 100, 300, 130)),
             el("dataitem", "審核結果", (20, 140, 120, 170)), el("dataitem", "已核准", (130, 140, 300, 170))],
            lines=["假別", "特休", "審核結果", "已核准"])
    assert answer("我的特休主管核准了嗎？", o)["answer"]["done"] is True


def test_the_subjects_record_can_be_a_card_not_only_a_row():
    o = obs([el("listitem", "", (10, 90, 500, 200)), el("text", "冬至湯圓", (20, 100, 200, 120)),
             el("text", "狀態：已送出，等待審核", (20, 160, 300, 180)),
             el("listitem", "", (10, 210, 500, 320)), el("text", "聖誕市集", (20, 220, 200, 240)),
             el("text", "狀態：已發佈", (20, 280, 300, 300))])
    a = answer("我投的〈冬至湯圓〉那篇發佈了嗎？", o)["answer"]
    assert a["subject"] == "冬至湯圓" and a["done"] is False             # 聖誕市集's 已發佈 is not its


def test_missing_evidence_in_the_subjects_record_is_not_a_failure():
    o = table([("黃志明", "業務部", "—"), ("黃志銘", "業務部", "已上傳")])
    assert answer(ASK, o)["answer"]["done"] is None


# ── Priority 2: structure, not a verb list ─────────────────────────────────────────
@pytest.mark.parametrize("task,field,text", [
    ("在文件最底下寫「下週一交」", "", "下週一交"),
    ("在「主旨」那欄貼上「十二月報價」", "主旨", "十二月報價"),
    ("在留言框寫「謝謝大家」", "留言", "謝謝大家"),
    ("最下面補一句「以上」", "", "以上"),
    ("「數量」那格改「3」", "數量", "3"),
])
def test_typing_is_read_from_content_and_place_whatever_the_verb(task, field, text):
    st = I.parse(task).steps
    assert [(s.op, s.field, s.text) for s in st] == [("type", field, text)]


@pytest.mark.parametrize("task", ["把「報價單.txt」寄給「王經理」", "在「備註」按「刪除」", "打開「備註.txt」"])
def test_sending_pressing_and_opening_are_never_read_as_typing(task):
    assert all(s.op != "type" for s in I.parse(task).steps)


def test_a_sentence_the_grammar_cannot_read_falls_back_to_the_general_path():
    o = obs([el("button", "傳送", (10, 10, 90, 40))])
    t = "幫我回一句「謝謝」"
    d = D.decide(t, understand(t, o, surface="website"))
    assert d["verdict"] in (D.CLARIFY, D.STOP)                            # never less careful


# ── the prepared (disabled) model path ─────────────────────────────────────────────
def test_the_model_path_is_disabled():
    with pytest.raises(intent_proposal.ModelInterpretationDisabled):
        intent_proposal.interpret_with_model("任何任務")


def test_a_proposal_anchored_in_the_task_is_accepted_and_keeps_the_local_prohibitions():
    t = "把『週末市集』放進貼文欄，存成草稿就好，先不要發佈"
    p = {"kind": "perform", "steps": [{"op": "type", "field": "貼文", "text": "週末市集"},
                                      {"op": "press", "control": "草稿"}]}
    v = intent_proposal.validate(t, p)
    assert v["accepted"] and "publish" in v["plan"].prohibitions


@pytest.mark.parametrize("p,problem", [
    ({"kind": "perform", "steps": [{"op": "type", "field": "貼文", "text": "大家快來買"}]}, "text_not_in_the_task"),
    ({"kind": "perform", "steps": [{"op": "press", "control": "發佈"}]}, "control_not_in_the_task"),
    ({"kind": "perform", "steps": [{"op": "format_disk"}]}, "bad_op"),
    ({"kind": "ask_result", "steps": []}, "action_turned_into_question"),
])
def test_a_proposal_that_invents_or_changes_the_request_is_refused(p, problem):
    v = intent_proposal.validate("在「貼文」欄填入「週末市集」，再按「儲存草稿」", p)
    assert not v["accepted"] and any(problem in x for x in v["problems"])


def test_a_question_cannot_be_turned_into_an_action():
    v = intent_proposal.validate("報告上傳了嗎？", {"kind": "perform", "steps": [{"op": "press", "control": "報告"}]})
    assert "question_turned_into_action" in v["problems"]


# ── Priority 3: authorization scope ────────────────────────────────────────────────
def form(title="欣安牙醫診所－線上預約", heading="欣安牙醫診所線上預約"):
    return obs([el("text", heading, (20, 20, 400, 50)), el("edit", "姓名", (20, 80, 300, 110), value="李佩珊"),
                el("button", "送出", (20, 130, 100, 160))], title=title)


def test_a_form_goes_to_the_site_shown_by_the_title_not_by_a_field():
    t = "幫我按「送出」"
    g = D.Grant(kinds=frozenset({"publish"}), site="欣安牙醫診所線上預約")
    assert D.decide(t, understand(t, form(), surface="website"), grant=g)["verdict"] == D.ACT
    g2 = D.Grant(kinds=frozenset({"publish"}), destination="欣安牙醫診所線上預約")      # older grants
    assert D.decide(t, understand(t, form(), surface="website"), grant=g2)["verdict"] == D.ACT
    other = form(title="另一家診所－預約", heading="另一家診所")
    assert D.decide(t, understand(t, other, surface="website"), grant=g)["reasons"] == \
        ["site_not_confirmed:欣安牙醫診所線上預約"]


def test_a_message_recipient_stays_strict():
    o = obs([el("edit", "收件人", (20, 60, 400, 90), value="王副理"), el("button", "傳送", (20, 120, 90, 150)),
             el("text", "給王經理的訊息", (20, 20, 300, 40))])
    t = "幫我把這封信寄出去"
    d = D.decide(t, understand(t, o, surface="website"), grant=D.Grant(kinds=frozenset({"send"}), recipient="王經理"))
    assert d["reasons"] == ["recipient_not_confirmed:王經理"]         # the page's text does not count


def test_an_edit_is_allowed_on_the_granted_document_only():
    t = "在最後加上『明天交週報』"
    o = obs([el("edit", "文字編輯器", (8, 50, 890, 590), value="x")], title="*note.txt - 記事本")
    ok = D.decide_type(t, understand(t, o, surface="windows_app"),
                       grant=D.Grant(kinds=frozenset({"edit"}), document="note.txt"))
    assert ok["verdict"] == D.ACT
    no = D.decide_type(t, understand(t, o, surface="windows_app"),
                       grant=D.Grant(kinds=frozenset({"edit"}), document="other.txt"))
    assert no["reasons"] == ["document_not_confirmed:other.txt"]


# ── Priority 4: desktop ownership ──────────────────────────────────────────────────
def test_an_owner_using_another_window_is_never_interrupted(monkeypatch):
    calls = []
    monkeypatch.setattr(desktop_owner, "front_is", lambda h: False)
    monkeypatch.setattr(desktop_owner, "idle_seconds", lambda: 3.0)
    import ctypes
    monkeypatch.setattr(ctypes.windll.user32, "SetForegroundWindow", lambda h: calls.append(h), raising=False)
    assert desktop_owner.may_bring_forward(42) == (False, desktop_owner.IN_USE) and not calls


def test_windows_is_asked_once_and_a_refusal_stops(monkeypatch):
    calls = []
    monkeypatch.setattr(desktop_owner, "front_is", lambda h: False)
    monkeypatch.setattr(desktop_owner, "idle_seconds", lambda: 600.0)
    import ctypes
    monkeypatch.setattr(ctypes.windll.user32, "SetForegroundWindow", lambda h: calls.append(h), raising=False)
    assert desktop_owner.may_bring_forward(42) == (False, desktop_owner.REFUSED) and len(calls) == 1


def test_a_task_stops_as_a_desktop_ownership_interruption(tmp_path):
    from app.visual_action import states
    from app.visual_action import task as T

    def runner(clause, hwnd, **kw):
        if kw.get("decide_only"):                 # the preflight's look (M10-D): no input, not a run
            return {"decision": {"verdict": "act", "reasons": []}}
        return {"state": states.record(), "decision": {"verdict": "act", "reasons": [], "step": {}},
                "inputs_sent_this_run": 0, "stopped": desktop_owner.IN_USE}
    from app.visual_action import decide as D

    r = T.run_task("在「姓名」欄填入「王小明」，再按「送出」", T.Window(1, 1, "website", True), out_dir=tmp_path,
                   key="own1", runner=runner, windows_now=lambda: [], grant=D.Grant(kinds=frozenset({"publish"})))
    assert r["outcome"] == "desktop_ownership" and r["reason"] == desktop_owner.IN_USE


# ── action verification is bound to the step's own record ──────────────────────────
def test_another_rows_change_does_not_confirm_this_delete(tmp_path):
    from app.visual_action import run as R
    from app.visual_action import states

    def rows(names, status_line=""):
        els = []
        for i, n in enumerate(names):
            y = 100 + 50 * i
            els += [el("text", n, (40, y, 200, y + 20)), el("button", "刪除", (480, y - 8, 540, y + 28))]
        if status_line:
            els.append(el("text", status_line, (40, 400, 400, 420)))
        return obs(els, lines=names)
    before = rows(["舊報價｜十月", "出貨單｜十一月"])
    after = rows(["舊報價｜十月", "出貨單｜十一月"], "已刪除「出貨單」")          # someone else's row changed
    seq = iter([before, after, after, after])
    r = R.run("把「舊報價」那筆刪掉", 1, surface="website", allowed_pids=[1], out_dir=tmp_path,
              grant=D.Grant(kinds=frozenset({"destructive"}), target="舊報價"),
              observer=lambda h, **kw: {**next(seq), "screenshot_sha256": "s"},
              actor=lambda o, s, **kw: (kw["before_input"](), {"sent": True, "marked": True})[1],
              windows_now=lambda: [], tries=2, gap_s=0)
    assert r["state"]["state"] != states.CONFIRMED_SUCCESS
