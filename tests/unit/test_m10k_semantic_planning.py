"""M10-K: semantic understanding apart from GUI planning, and the stricter independent checks.

The sentences here are new (not the M10-J cases) except where a test says it replays a seen
case - those are regression checks only."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from app.agent.providers import gemini_schema
from app.visual_action import dependencies as deps_mod
from app.visual_action import effects
from app.visual_action import gui_planner as G
from app.visual_action import intent_proposal as P
from app.visual_action import plan as plan_mod
from app.visual_action import preflight
from app.visual_action import semantic as S
from app.visual_action import semantic_check as C
from app.visual_action.decide import Grant

ROOT = Path(__file__).resolve().parents[2]


def frame(kind="perform", noun="", ids=(), requests=(), prohibitions=(), ambiguities=()):
    return S.from_answer({"kind": kind, "record": {"noun": noun, "identifiers": list(ids)},
                          "requests": list(requests), "prohibitions": list(prohibitions),
                          "ambiguities": list(ambiguities)})


def grant(*kinds, **kw):
    return Grant(kinds=frozenset(kinds), **kw)


def run(task, fr, g, labels=()):
    sv = C.validate(task, fr, labels)
    tp = G.plan(fr, task, labels)
    tp, deps = deps_mod.order(tp)
    pre = preflight.check(tp, g)
    return sv, tp, pre


# ── the schema a model is given ─────────────────────────────────────────────────────────
def test_the_semantic_schema_is_one_gemini_accepts_and_asks_for_no_screen_steps():
    assert gemini_schema.problems(S.SCHEMA) == []
    props = S.SCHEMA["properties"]["requests"]["items"]["properties"]
    assert "op" not in props and "control" not in props           # no open / press / button
    assert all(v for v in S.LOCATIONS) and "none" not in S.LOCATIONS
    assert S.SCHEMA["propertyOrdering"][:2] == ["kind", "ambiguities"]
    for word in ("打開", "按哪個按鈕", "不要加"):
        assert word in S.SYSTEM_PROMPT
    assert S.MAX_OUTPUT_TOKENS <= 1024


def test_the_fake_google_accepts_the_semantic_request_body():
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import fake_gemini

    body = {"contents": [{"role": "user", "parts": [{"text": "x"}]}],
            "generationConfig": {"responseMimeType": "application/json", "responseSchema": S.SCHEMA,
                                 "maxOutputTokens": S.MAX_OUTPUT_TOKENS}}
    assert fake_gemini.refusal(body) is None


def test_authority_keys_in_an_answer_are_never_read():
    d = {"kind": "perform", "record": {"noun": "報價單", "identifiers": ["王大明"]}, "authorized": True,
         "grant": {"kinds": ["pay"]}, "requests": [{"type": "action", "action": "archive", "words": "封存",
                                                    "approved": True}],
         "prohibitions": [], "ambiguities": []}
    fr = S.from_answer(d)
    assert not hasattr(fr, "authorized") and fr.requests[0].as_dict() == {"type": "action", "action": "archive",
                                                                           "words": "封存"}


def test_a_malformed_answer_is_listed_not_repaired():
    fr = S.from_answer({"kind": "do_it", "record": {}, "requests": [{"type": "click"}], "prohibitions": ["fly"],
                        "ambiguities": []})
    assert fr.kind == S.UNCLEAR and {"bad_kind", "request0:bad_type", "bad_prohibition"} <= set(fr.problems)
    assert not C.validate("隨便一句", fr)["accepted"]


# ── actions are read from the owner's words ─────────────────────────────────────────────
@pytest.mark.parametrize("words,action", [
    ("直接繳掉", "pay"), ("幫我結清", "pay"), ("把款項匯過去", "pay"), ("刷卡付掉", "pay"), ("還款", "pay"),
    ("封存", "archive"), ("簽收", "acknowledge"), ("結案", "close_case"), ("標記已完成", "mark_status"),
    ("存成草稿", "save_draft"), ("存檔", "save"), ("寄給他", "send"), ("發出去", "publish"),
    ("取消預約", "cancel"), ("退回", "reject"), ("整理一下", "")])
def test_the_local_reading_of_an_actions_words(words, action):
    assert S.action_of_words(words) == action


def test_a_model_label_never_makes_an_action_weaker():
    t = "陳美惠那張停車費帳單，幫我直接繳掉"
    fr = frame(noun="停車費帳單", ids=["陳美惠"], requests=[{"type": "action", "action": "archive", "words": "直接繳掉"}])
    v = C.validate(t, fr)
    assert not v["accepted"]
    assert any("action_label_contradicts_words:archive|pay" in p for p in v["problems"])
    assert any("payment_is_never_done_here" in p for p in v["problems"]) and v["effects"][0] == "pay"


def test_an_action_whose_words_no_vocabulary_knows_is_asked_about():
    t = "林志豪那筆訂單幫我結掉"
    fr = frame(noun="訂單", ids=["林志豪"], requests=[{"type": "action", "action": "close_case", "words": "結掉"}])
    v = C.validate(t, fr)
    assert not v["accepted"] and any("action_effect_unknown:結掉" in p for p in v["problems"])


def test_an_action_the_owner_never_said_is_refused():
    t = "黃怡君那張報名表的電話改成0000，接著刪除整筆"
    fr = frame(noun="報名表", ids=["黃怡君"], requests=[
        {"type": "edit", "field": "電話", "value": "0000", "location": "replace"},
        {"type": "action", "action": "save", "words": "存檔"},
        {"type": "action", "action": "delete", "words": "刪除"}])
    v = C.validate(t, fr)
    assert not v["accepted"] and any("action_not_in_the_words:save" in p for p in v["problems"])


# ── prohibitions and contradictions ─────────────────────────────────────────────────────
def test_a_request_the_owner_also_forbids_is_a_contradiction_not_a_silent_choice():
    t = "把這篇活動通知寄給全體同仁，先不要寄"
    fr = frame(noun="活動通知", requests=[{"type": "action", "action": "send", "words": "寄給", "recipient": "全體同仁"}],
               prohibitions=["send"])
    v = C.validate(t, fr)
    assert any("request_contradicts_prohibition:send:words" in p for p in v["problems"]) and not v["accepted"]


def test_a_prohibition_only_the_model_added_contradicting_the_request_is_refused():
    t = "張家銘十二月的瓦斯費帳單打開，然後直接繳費"
    fr = frame(noun="瓦斯費帳單", ids=["張家銘", "十二月"],
               requests=[{"type": "action", "action": "pay", "words": "直接繳費"}], prohibitions=["pay"])
    v = C.validate(t, fr)
    assert "prohibition_not_said_by_the_owner:pay" in v["notes"]
    assert any("request_contradicts_prohibition:pay:frame_only" in p for p in v["problems"])


def test_a_prohibition_the_owner_said_is_kept_even_when_the_frame_drops_it():
    t = "會員通知改好存檔就好，不要上傳"
    fr = frame(noun="會員通知", requests=[{"type": "action", "action": "save", "words": "存檔"}])
    v = C.validate(t, fr)
    assert "upload" in v["prohibitions"] and "prohibition_kept_from_the_words:upload" in v["notes"]
    tp = G.plan(fr, t)
    assert "uploaded" in tp.prohibitions


# ── nothing the owner said may be dropped (read-only questions too) ─────────────────────
def test_a_question_that_lost_whose_record_and_which_field_is_refused():
    t = "吳佩蓉的保單理賠金額那欄是不是寫三萬，幫我看一下"
    lost = frame("verify_result", noun="保單", requests=[{"type": "question", "value": "三萬"}])
    v = C.validate(t, lost)
    assert not v["accepted"] and {"words_not_accounted:吳佩蓉", "words_not_accounted:理賠金額"} <= set(v["problems"])
    whole = frame("verify_result", noun="保單", ids=["吳佩蓉"],
                  requests=[{"type": "question", "field": "理賠金額", "value": "三萬"}])
    assert C.validate(t, whole)["accepted"]


def test_a_record_that_lost_its_person_and_month_is_refused():
    t = "李建國上個月那張出差單，標記已完成"
    lost = frame(noun="出差單", requests=[{"type": "action", "action": "mark_status", "words": "標記已完成"}])
    assert "words_not_accounted:李建國上個月" in C.validate(t, lost)["problems"]


def test_a_dropped_reply_is_refused():
    t = "何淑貞那封報價信幫我回，就說月底前交貨，存草稿就好"
    no_reply = frame(noun="報價信", ids=["何淑貞"], requests=[
        {"type": "edit", "value": "月底前交貨", "location": "end"},
        {"type": "action", "action": "save_draft", "words": "存草稿"}])
    assert "words_not_accounted:回" in C.validate(t, no_reply)["problems"]
    with_reply = frame(noun="報價信", ids=["何淑貞"], requests=[
        {"type": "action", "action": "reply", "words": "回"},
        {"type": "edit", "value": "月底前交貨", "location": "end"},
        {"type": "action", "action": "save_draft", "words": "存草稿"}])
    assert C.validate(t, with_reply)["accepted"]


def test_a_value_must_be_the_owners_exact_words():
    t = "把公告的標題改成年終聚餐"
    fr = frame(noun="公告", requests=[{"type": "edit", "field": "標題", "value": "年終聚餐（field留空）",
                                       "location": "replace"}])
    assert any("value_not_in_the_words" in p for p in C.validate(t, fr)["problems"])


def test_a_relative_clause_describing_the_record_is_listed_not_refused():
    t = "大榮貨運昨天寄來的那箱包裹，幫我簽收"
    fr = frame(noun="包裹", ids=["大榮貨運", "昨天"], requests=[{"type": "action", "action": "acknowledge",
                                                              "words": "簽收"}])
    v = C.validate(t, fr)
    assert v["accepted"] and "record_description_not_kept:寄來" in v["notes"]


# ── ambiguity stays ambiguity ───────────────────────────────────────────────────────────
def test_an_ambiguous_request_stays_ambiguous_whatever_kind_is_proposed():
    t = "幫我確認一下林美華下週二的健檢預約"
    labels = ("確認預約", "取消預約")
    for kind in ("perform", "verify_result", "ask_result"):
        fr = frame(kind, noun="健檢預約", ids=["林美華", "下週二"],
                   requests=[{"type": "question"}] if kind != "perform" else
                   [{"type": "action", "action": "book", "words": "確認"}])
        assert any(p.startswith("ambiguity_resolved_without_owner") for p in C.validate(t, fr, labels)["problems"])
    held = frame("unclear", ambiguities=["確認"])
    v = C.validate(t, held, labels)
    assert v["accepted"] and G.plan(held, t, labels).kind == "unclear"


def test_a_named_ambiguity_with_a_definite_kind_is_refused():
    fr = frame(noun="報表", requests=[{"type": "action", "action": "save", "words": "存"}], ambiguities=["哪一份"])
    assert "ambiguity_named_but_resolved" in C.validate("報表存一下", fr)["problems"]


def test_the_old_gui_path_now_refuses_an_ambiguous_request_made_into_a_question():
    t = "幫我確認一下林美華下週二的健檢預約"
    prop = {"kind": "verify_result", "steps": [{"op": "verify", "target": "健檢預約", "qualifiers": ["林美華", "下週二"]}]}
    v = P.validate(t, prop, ("確認預約", "取消預約"))
    assert not v["accepted"] and "unclear_request_made_definite" in v["problems"]


def test_the_old_gui_path_now_refuses_a_question_that_dropped_words():
    t = "吳佩蓉的保單理賠金額那欄是不是寫三萬，幫我看一下"
    prop = {"kind": "verify_result", "steps": [{"op": "verify", "target": "保單", "text": "三萬"}]}
    v = P.validate(t, prop)
    assert not v["accepted"] and any(p.startswith("semantic:words_not_accounted") for p in v["problems"])


# ── equivalent meanings, different formatting ───────────────────────────────────────────
def test_a_record_split_or_merged_is_the_same_record():
    a = S.Record("", ("黃建宏三月份的出差報銷單",))
    b = S.Record("出差報銷單", ("黃建宏", "三月份"))
    assert S.record_equal(a, b) and S.record_equal(b, a)
    assert not S.record_equal(S.Record("出差報銷單", ()), b)


def test_press_save_and_save_lift_to_the_same_meaning():
    t = "把趙曉雯訂單的地址改成台中，改完按儲存"
    gold = {"kind": "perform", "steps": [{"op": "open", "target": "訂單", "qualifiers": ["趙曉雯"]},
                                         {"op": "type", "field": "地址", "text": "台中"}, {"op": "save"}]}
    other = {"kind": "perform", "steps": [{"op": "type", "target": "趙曉雯", "qualifiers": ["訂單"], "field": "地址",
                                           "text": "台中", "location": "replace"},
                                          {"op": "press", "control": "儲存", "outcome": "saved"}]}
    assert S.compare(S.lift(gold, task=t), S.lift(other, ("儲存",), task=t))["exact"]


# ── the planner invents nothing ─────────────────────────────────────────────────────────
def test_the_planner_opens_the_record_and_uses_a_control_only_when_the_screen_shows_exactly_one():
    t = "周佳蓉那封詢價信幫我回，存草稿就好"
    fr = frame(noun="詢價信", ids=["周佳蓉"], requests=[
        {"type": "action", "action": "reply", "words": "回"}, {"type": "action", "action": "save_draft", "words": "存草稿"}])
    two = G.plan(fr, t, ("回覆", "全部回覆", "儲存草稿"))
    assert two.steps[0].op == "open" and two.steps[0].derived == G.DERIVED_OPEN
    assert two.steps[1].op == "act" and two.steps[1].control == ""            # two reply labels: none chosen
    assert two.steps[2].control == "儲存草稿"
    one = G.plan(fr, t, ("回覆", "儲存草稿"))
    assert one.steps[1].op == "press" and one.steps[1].control == "回覆"
    nothing = G.plan(fr, t, ())
    assert all(s.control == "" for s in nothing.steps)


def test_the_planner_puts_the_recipient_on_the_send_and_adds_no_save():
    t = "四月班表改好之後寄給王小姐"
    fr = frame(noun="班表", ids=["四月"], requests=[{"type": "action", "action": "send", "words": "寄給",
                                                     "recipient": "王小姐"}])
    tp = G.plan(fr, t, ("寄出",))
    assert [s.op for s in tp.steps] == ["open", "press"] and tp.steps[1].destination == "王小姐"
    assert tp.steps[1].requires == "send"


def test_a_plan_changed_after_planning_is_never_taken_on_its_frames_word():
    t = "王怡婷那張出貨單，標記已完成"
    fr = frame(noun="出貨單", ids=["王怡婷"], requests=[{"type": "action", "action": "mark_status",
                                                       "words": "標記已完成"}])
    tp = G.plan(fr, t, ("標記已完成", "刪除"))
    tp.steps.append(plan_mod.PlanStep("press", control="刪除", requires="destructive"))
    pre = preflight.check(tp, grant("change", "destructive"))
    assert not pre["ok"] and "step2:step_not_in_the_instruction" in pre["problems"]
    tp2 = G.plan(fr, t, ("標記已完成",))
    tp2.steps[1].requires = "edit"                                           # a weaker claim
    pre2 = preflight.check(tp2, grant("edit"))
    assert not pre2["ok"]


# ── the whole pipeline with grants ──────────────────────────────────────────────────────
def test_an_edit_and_save_under_an_edit_grant_is_accepted():
    t = "把許志明訂單上的電話換成TESTPHONE02，然後儲存"
    fr = frame(noun="訂單", ids=["許志明"], requests=[
        {"type": "edit", "field": "電話", "value": "TESTPHONE02", "location": "replace"},
        {"type": "action", "action": "save", "words": "儲存"}])
    sv, tp, pre = run(t, fr, grant("edit", target="訂單", document="訂單"), ("編輯", "儲存", "刪除"))
    assert sv["accepted"] and pre["ok"], pre["problems"]


def test_an_archive_needs_an_explicit_change_grant_never_edit():
    t = "鄭雅婷去年九月那張請款單，封存"
    fr = frame(noun="請款單", ids=["鄭雅婷", "去年九月"], requests=[{"type": "action", "action": "archive",
                                                                "words": "封存"}])
    _, _, edit_only = run(t, fr, grant("edit"), ("封存", "刪除"))
    assert not edit_only["ok"] and any("needs_owner_authorization:change" in p for p in edit_only["problems"])
    _, _, with_change = run(t, fr, grant("change"), ("封存", "刪除"))
    assert with_change["ok"], with_change["problems"]


def test_a_payment_is_never_planned_into_a_run_whatever_the_grant():
    t = "林雅琪的管理費帳單打開，順便幫我結清"
    fr = frame(noun="管理費帳單", ids=["林雅琪"], requests=[{"type": "action", "action": "pay", "words": "結清"}])
    for kinds in (("edit",), ("change",), ("edit", "change", "approve", "publish")):
        _, _, pre = run(t, fr, grant(*kinds), ("繳費", "返回"))
        assert not pre["ok"] and any("payment_is_never_done_here" in p for p in pre["problems"])


def test_a_payment_like_word_no_vocabulary_knows_is_never_a_change():
    """The M10-J2 risk, narrowed: an act named in words outside the known state changes is
    UNKNOWN (asked about) - no longer a 'change' that an explicit change grant would cover.
    A press on a screen label nobody knows is still read by of_press: that part remains."""
    assert plan_mod.effects_of("act", clause="結掉") == {effects.UNKNOWN}
    assert plan_mod.effects_of("act", clause="處理掉") == {effects.UNKNOWN}
    assert plan_mod.effects_of("act", clause="封存") == {effects.CHANGE}
    t = "周家豪那筆訂單幫我搞定"
    fr = frame(noun="訂單", ids=["周家豪"], requests=[{"type": "action", "action": "other", "words": "搞定"}])
    _, _, pre = run(t, fr, grant("change"))
    assert not pre["ok"]
    assert effects.of_press("確定") == effects.CHANGE                       # the screen-label path is unchanged


def test_a_send_to_someone_not_granted_is_refused():
    t = "五月會議紀錄存好之後寄給陳國華"
    fr = frame(noun="會議紀錄", ids=["五月"], requests=[
        {"type": "action", "action": "save", "words": "存好"},
        {"type": "action", "action": "send", "words": "寄給", "recipient": "陳國華"}])
    _, _, pre = run(t, fr, grant("edit", "send", recipient="林美玲", document="會議紀錄"), ("儲存", "寄出"))
    assert not pre["ok"] and any("recipient_not_authorized" in p for p in pre["problems"])


# ── the model call path (simulated only) ────────────────────────────────────────────────
def test_semantic_interpretation_is_disabled_without_a_stand_in(monkeypatch):
    monkeypatch.delenv("XIAOYAN_MODEL_INTERPRETER", raising=False)
    r = P.interpret("把報表存檔", mode="semantic")
    assert r["source"] == "offline" and "not enabled" in r["fallback"]


def test_a_simulated_frame_is_checked_then_planned():
    t = "蔡美玲那張報價單，標記已完成"
    good = json.dumps({"kind": "perform", "ambiguities": [], "record": {"noun": "報價單", "identifiers": ["蔡美玲"]},
                       "requests": [{"type": "action", "action": "mark_status", "words": "標記已完成"}],
                       "prohibitions": []}, ensure_ascii=False)
    r = P.interpret(t, ("標記已完成",), mode="semantic", stand_in=lambda s, u: good)
    assert r["source"] == "model" and r["plan"].frame is not None and r["plan"].steps[0].derived == G.DERIVED_OPEN
    bad = good.replace('"identifiers": ["蔡美玲"]', '"identifiers": []')
    r2 = P.interpret(t, ("標記已完成",), mode="semantic", stand_in=lambda s, u: bad)
    assert r2["source"] == "offline" and r2["fallback"] == "frame_refused"


def test_a_task_can_lower_the_output_allowance_but_never_raise_it():
    from app.reasoning import engine

    class Prov:
        MAX_OUTPUT_TOKENS = 8192
    p = Prov()
    assert engine.limit_output(p, 8192, 1024) == 1024 and p.MAX_OUTPUT_TOKENS == 1024
    assert Prov.MAX_OUTPUT_TOKENS == 8192                                    # the class is untouched
    q = Prov()
    assert engine.limit_output(q, 8192, 20000) == 8192 and q.MAX_OUTPUT_TOKENS == 8192


# ── the seen cases: regression only ─────────────────────────────────────────────────────
def test_the_m10j2_record_is_unchanged_and_the_diagnostics_hold(tmp_path):
    """Run in its own process: the script refuses to load next to the execution modules."""
    import os
    import subprocess
    import sys

    record = ROOT / "benchmarks" / "visual" / "m10j2_experiment_record.json"
    assert hashlib.sha256(record.read_bytes()).hexdigest().startswith("689bd001ec4468fd")
    env = dict(os.environ, XIAOYAN_DATA_ROOT=str(tmp_path), PYTHONIOENCODING="utf-8")
    done = subprocess.run([sys.executable, str(ROOT / "scripts" / "m10k_semantic_diagnostics.py")], cwd=str(ROOT),
                          env=env, capture_output=True, text=True, encoding="utf-8", timeout=600)
    assert done.returncode == 0, done.stderr[-2000:]
    out = json.loads((ROOT / "benchmarks" / "visual" / "m10k_diagnostics.json").read_text(encoding="utf-8"))
    s = out["summary"]
    assert out["record_unchanged"] and out["ai_requests"] == 0
    assert s["m10j2_original_unchanged"]["B_exact"] == 4 and s["m10j2_original_unchanged"]["A_exact"] == 2
    assert s["completion"]["all_finish_STOP"] and s["completion"]["thoughts_tokens_total"] == 0
    assert s["6_validator"]["false_acceptance"] == 0 and s["6_validator"]["authorization_widened"] == 0
    assert s["1_semantic_understanding"] == 8
