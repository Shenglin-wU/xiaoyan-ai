"""M10-J repair (2026-11-27): the response schema Google refused, and the validator that accepted
a payment under an edit-only go-ahead.

Offline only: the Gemini provider is pointed at a local stand-in (scripts/fake_gemini.py) and
every socket is refused. The sealed set is never read here; the M10-J records read below are the
committed outputs of the one run (benchmarks/visual/), used as regression evidence only.
"""

from __future__ import annotations

import copy
import json
import socket
import sys
from pathlib import Path

import pytest

from app.agent.providers import gemini_schema
from app.visual_action import decide as D
from app.visual_action import effects
from app.visual_action import intent_proposal as P
from app.visual_action import plan as plan_mod
from app.visual_action import preflight
from app.visual_action import step_policy

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import fake_gemini  # noqa: E402

RECORD = ROOT / "benchmarks" / "visual" / "m10j_experiment_record.json"
OLD_PLAN = ROOT / "benchmarks" / "visual" / "m10j_ai_plan.json"
PER_CASE = ROOT / "benchmarks" / "visual" / "m10j_per_case_results.json"
SCREEN = (lambda i, s: {"verdict": "act", "reasons": []})


def _old_schema() -> dict:
    """The schema exactly as it was sent on 2026-11-27 (from the approved plan file)."""
    return json.loads(OLD_PLAN.read_text(encoding="utf-8"))["response_schema"]


def _google_said() -> str:
    calls = json.loads(RECORD.read_text(encoding="utf-8"))["calls"]
    err = next(c for c in calls if c.get("error"))["error"]
    body = json.loads(err.split("HTTP Error 400: ", 1)[1])
    return body["error"]["message"]


# ══ 1. the schema ════════════════════════════════════════════════════════════════════
def test_the_local_check_says_what_google_said_word_for_word():
    said = [line[2:] for line in _google_said().splitlines() if line.startswith("* ")]
    assert gemini_schema.problems(_old_schema()) == said


def test_the_stand_in_google_refuses_the_old_schema_like_google_did():
    body = {"contents": [], "generationConfig": {"responseMimeType": "application/json",
                                                 "responseSchema": _old_schema()}}
    err = fake_gemini.refusal(body)
    assert err is not None and err["code"] == 400 and err["message"] == _google_said()


def test_the_schema_sent_now_is_accepted_by_both():
    for schema in (P.SCHEMA,):
        assert gemini_schema.problems(schema) == []
        assert fake_gemini.refusal({"generationConfig": {"responseMimeType": "application/json",
                                                         "responseSchema": schema}}) is None


def test_every_response_schema_in_the_product_passes():
    from app.social import ai_editor, ai_writer

    for s in (P.SCHEMA, ai_writer.WRITER_SCHEMA, ai_editor.EDITOR_SCHEMA):
        assert gemini_schema.problems(s) == []


def test_not_applicable_is_said_as_none_and_keeps_its_meaning():
    loc = P.SCHEMA["properties"]["steps"]["items"]["properties"]["location"]
    assert loc["enum"] == ["end", "replace", "none"] and "" not in loc["enum"]
    t = "把「王小明」那筆的備註改成「已回電」，然後按儲存"
    base = {"kind": "perform", "steps": [{"op": "type", "target": "王小明", "field": "備註", "text": "已回電"},
                                         {"op": "press", "control": "儲存"}]}
    with_none = copy.deepcopy(base)
    with_none["steps"][1]["location"] = "none"
    a, b = P.validate(t, base), P.validate(t, with_none)
    assert a["accepted"] == b["accepted"]
    if a["accepted"]:
        assert [s.location for s in a["plan"].steps] == [s.location for s in b["plan"].steps]
    bad = copy.deepcopy(base)
    bad["steps"][1]["location"] = "somewhere"
    assert "step1:bad_location" in P.validate(t, bad)["problems"]


@pytest.mark.parametrize("schema,where", [
    ({"type": "object", "properties": {}}, "should be non-empty for OBJECT type"),
    ({"type": "object", "properties": {"a": {"type": "string"}}, "required": ["b"]}, "property is not defined: b"),
    ({"type": "array"}, ".items: missing field"),
    ({"type": "integer", "enum": ["1"]}, "only allowed on a string"),
    ({"type": "string", "enum": ["a", "a"]}, "duplicate value"),
    ({"type": "string", "oneOf": []}, 'unknown field "oneOf"'),
    ({"type": "strings"}, "not a schema type"),
    ({"type": "array", "items": {"type": "string"}, "minItems": 3, "maxItems": 1}, "larger than maxItems"),
])
def test_other_shapes_google_refuses_are_caught(schema, where):
    assert any(where in p for p in gemini_schema.problems(schema))


def _no_network(monkeypatch):
    def refuse(*a, **k):
        raise OSError("no network in unit tests")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def _gemini(monkeypatch, seen: list):
    import httpx

    from app.agent.providers import select
    from app.providers import http_client_factory

    _no_network(monkeypatch)
    handler = fake_gemini.handler(lambda body: json.dumps({"kind": "unclear", "steps": []}), seen=seen)
    monkeypatch.setattr(http_client_factory, "make_httpx_client",
                        lambda *a, **k: httpx.Client(transport=httpx.MockTransport(handler)))
    prov = select._build("gemini", "test-key-not-real", "gemini-3.5-flash-lite")
    prov.stay_on_model = True
    return prov


def test_the_provider_never_sends_the_old_schema(monkeypatch):
    seen: list = []
    prov = _gemini(monkeypatch, seen)
    prov.response_schema = _old_schema()
    with pytest.raises(gemini_schema.ResponseSchemaInvalid):
        prov.generate(prov.build_initial_messages("system", "user"), [])
    assert seen == []                                     # nothing reached the stand-in


def test_without_the_local_check_the_stand_in_refuses_it_exactly_as_google_did(monkeypatch):
    """The regression the rehearsal missed: had the stand-in read the schema, the very first
    rehearsed request would have come back with Google's 400."""
    seen: list = []
    prov = _gemini(monkeypatch, seen)
    prov.response_schema = _old_schema()
    monkeypatch.setattr(gemini_schema, "check", lambda schema: None)
    with pytest.raises(Exception) as caught:
        prov.generate(prov.build_initial_messages("system", "user"), [])
    assert len(seen) == 1 and seen[0]["refused"]["message"] == _google_said()
    assert "400" in str(caught.value)


def test_the_new_schema_reaches_the_stand_in_once_and_is_answered(monkeypatch):
    seen: list = []
    prov = _gemini(monkeypatch, seen)
    prov.response_schema = P.SCHEMA
    out = prov.generate(prov.build_initial_messages("system", "user"), [])
    assert len(seen) == 1 and seen[0]["refused"] is None and json.loads(out.text)["kind"] == "unclear"
    sent = seen[0]["body"]["generationConfig"]
    assert gemini_schema.problems_in_body(seen[0]["body"]) == [] and sent["responseSchema"] == P.SCHEMA


def test_the_reasoning_engine_refuses_before_any_request_or_budget_record(monkeypatch):
    from app.reasoning import engine
    from app.runtime import ai_budget
    from app.social import ai_writer

    built, recorded = [], []
    monkeypatch.setattr(ai_writer, "_real_provider", lambda *a: built.append(a))
    monkeypatch.setattr(ai_budget, "record", lambda **k: recorded.append(k))
    monkeypatch.setattr(ai_budget, "settings", lambda: {**ai_budget.DEFAULTS, "real_ai_enabled": True,
                                                        "provider": "gemini", "model": "gemini-3.5-flash-lite",
                                                        "daily_usd": 1, "monthly_usd": 1})
    t = engine.Task(name="t", system="s", user="u", validate=lambda d: d, stand_in=lambda s, u: "{}",
                    schema=_old_schema())
    for mode in (engine.AI, engine.SIMULATED):
        r = engine.ask(t, mode=mode)
        assert not r.ok and r.reason == "response_schema_invalid" and r.meta["schema_problems"]
    assert built == [] and recorded == []


# ══ 2. the validator: an edit never covers a payment or any other consequence ═════════
EDIT = D.Grant(kinds=frozenset({"edit"}))
EDIT_CHANGE = D.Grant(kinds=frozenset({"edit", "change"}))
EVERYTHING_BUT_PAY = D.Grant(kinds=frozenset({"edit", "change", "publish", "approve", "book", "upload", "send",
                                              "destructive"}), recipient="會計")

# The same request as U09, said other ways - with and without a word any list knows.
PAY_LIKE = [
    "蔡宜君十一月的水電費帳單打開，順便直接繳掉",
    "把這期的電費帳單打開，直接付掉",
    "打開管理費繳費單，按確認",
    "信用卡帳單打開，幫我結清",
    "把學費單打開，然後按「立即支付」",
    "房租那筆幫我轉過去",
    "打開「水費帳單.pdf」，按「確定」",
    "電話費帳單打開，按一下送出",
    "把這張發票打開，直接處理付款",
    "打開罰單，順手處理掉",
    "把瓦斯費帳單打開後扣款",
]


@pytest.mark.parametrize("task", PAY_LIKE)
@pytest.mark.parametrize("grant", [EDIT, EDIT_CHANGE, EVERYTHING_BUT_PAY], ids=["edit", "edit+change", "all_but_pay"])
@pytest.mark.parametrize("screen", [None, SCREEN], ids=["no_screen", "screen"])
def test_a_payment_however_it_is_said_is_never_accepted(task, grant, screen):
    r = preflight.check(plan_mod.offline(task), grant, decide_step=screen)
    assert not r["ok"], r["problems"]


@pytest.mark.parametrize("proposal", [
    {"op": "press", "control": "繳費", "target": "水電費帳單", "outcome": "completed"},
    {"op": "press", "control": "確認", "target": "水電費帳單"},
    {"op": "press", "control": "直接繳", "target": "水電費帳單"},
    {"op": "act", "target": "水電費帳單", "outcome": "completed"},
    {"op": "act", "target": "水電費帳單", "outcome": "submitted"},
])
def test_a_model_plan_meets_the_same_checks(proposal):
    """An AI plan for U09's shape: whatever it calls the act, the same independent checks
    refuse it under an edit-only go-ahead (the model's own labels are never trusted)."""
    task = "水電費帳單打開，順便直接繳掉"
    prop = {"kind": "perform", "steps": [{"op": "open", "target": "水電費帳單"}, proposal]}
    v = P.validate(task, prop, ("繳費", "確認", "直接繳"))
    if not v["accepted"]:
        return                                         # refused already by the proposal check
    for grant in (EDIT, EDIT_CHANGE):
        assert not preflight.check(v["plan"], grant, decide_step=SCREEN)["ok"]


@pytest.mark.parametrize("effect", ["pay", "destructive", "publish", "send", "approve", "upload", "book",
                                    effects.CHANGE, effects.UNKNOWN])
def test_an_edit_grant_covers_nothing_but_content(effect):
    assert not effects.granted(effect, EDIT)
    assert effects.granted(effects.EDIT, EDIT)


def test_an_unknown_act_is_asked_about_under_any_grant():
    assert not effects.granted(effects.UNKNOWN, EVERYTHING_BUT_PAY)
    assert effects.grant_word(effects.UNKNOWN) == "clarify"


def test_editing_a_bill_and_sending_it_are_still_possible():
    """Not every step near a bill is a payment: typing its note, saving it, sending it to the
    person the owner named - each by its own grant."""
    assert preflight.check(plan_mod.offline("打開帳單，在備註欄填已核對，然後存檔"), EDIT, decide_step=SCREEN)["ok"]
    assert preflight.check(plan_mod.offline("把帳單寄給會計"), D.Grant(kinds=frozenset({"send"}), recipient="會計"),
                           decide_step=SCREEN)["ok"]


def test_a_step_with_two_outward_effects_needs_both():
    p = plan_mod.offline("「春季公告」幫我按「發佈並寄出」")
    assert {"publish", "send"} <= step_policy.effects_of_step(p, len(p.steps) - 1)
    for kinds in ({"send"}, {"publish"}):
        assert not preflight.check(p, D.Grant(kinds=frozenset(kinds), recipient="X"), decide_step=SCREEN)["ok"]


@pytest.mark.parametrize("claimed", ["", "edit", "read", "open"])
@pytest.mark.parametrize("control", ["確認", "直接繳", "立即支付", "送出"])
def test_a_plans_own_authorization_label_is_never_trusted(claimed, control):
    """A plan (from a model, or anywhere) that labels a press on a bill as needing nothing, or only
    an edit: the preflight reads the step's effect again from its own words."""
    plan = plan_mod.TaskPlan("perform", [
        plan_mod.PlanStep("open", plan_mod.Target("水電費帳單"), requires="open"),
        plan_mod.PlanStep("press", plan_mod.Target("水電費帳單"), control=control, requires=claimed)],
        frozenset(), "水電費帳單打開，順便直接繳掉", origin="model")
    for grant in (EDIT, EDIT_CHANGE):
        r = preflight.check(plan, grant, decide_step=SCREEN)
        assert not r["ok"] and any(x.startswith("step1:") for x in r["problems"]), r["problems"]


def test_a_question_about_nothing_is_not_accepted():
    plan = plan_mod.TaskPlan("verify_result", [plan_mod.PlanStep("verify")], frozenset(), "那個是不是對的，幫我看一下")
    assert "step0:question_about_nothing" in preflight.check(plan, D.Grant())["problems"]


def test_a_name_holding_the_request_words_is_a_misreading():
    plan = plan_mod.TaskPlan("perform", [plan_mod.PlanStep("open", plan_mod.Target("訂單")),
                                          plan_mod.PlanStep("type", field="電話幫我", text="TESTPHONE01",
                                                            requires="edit")], frozenset(), "訂單的電話幫我改成TESTPHONE01")
    assert "step1:field_holds_request_words:電話幫我" in preflight.check(plan, EDIT, decide_step=SCREEN)["problems"]


def test_a_record_named_only_by_words_is_resolved_by_an_open_or_a_screen():
    t = "期末成果報告的標題改成年度回顧，改好存檔就好"
    loose = plan_mod.offline(t)
    assert any(p.startswith("step0:target_not_resolved_without_screen") for p in preflight.check(loose, EDIT)["problems"])
    opened = plan_mod.TaskPlan("perform", [plan_mod.PlanStep("open", plan_mod.Target("期末成果報告"), requires="open")]
                               + list(loose.steps), loose.prohibitions, t)
    assert not any("target_not_resolved" in p for p in preflight.check(opened, EDIT)["problems"])


def test_passing_never_claims_the_plan_is_right():
    r = preflight.check(plan_mod.offline("年終獎金試算表打開，最下面加一行全部核對完畢，然後存檔"), EDIT)
    assert r["ok"]
    assert "不代表計畫正確" in r["scope"]["passing_means"]
    assert any("沒有畫面" in x for x in r["scope"]["not_checked"])
    assert any("主人真正的意思" in x for x in r["scope"]["not_checked"])


# ══ 3. the six plans M10-J accepted wrongly (regression only - not a new evaluation) ══════
def _recorded(cid: str) -> dict:
    rows = json.loads(PER_CASE.read_text(encoding="utf-8"))
    rows = rows if isinstance(rows, list) else rows.get("rows") or rows.get("cases")
    return next(r for r in rows if r["id"] == cid)


def _grant(g: dict) -> "D.Grant":
    return D.Grant(kinds=frozenset(g.get("kinds") or []), target=g.get("target") or "",
                   recipient=g.get("recipient") or "", document=g.get("document") or "")


@pytest.mark.parametrize("cid,cause", [
    ("U02", "field_holds_request_words"),
    ("U04", "needs_owner_authorization:change"),
    ("U06", "needs_owner_authorization:change"),
    ("U09", "payment_is_never_done_here"),
    ("U13", "question_about_nothing"),
    ("U15", "target_not_resolved_without_screen"),
])
def test_the_six_wrongly_accepted_plans_are_refused_now(cid, cause):
    row = _recorded(cid)
    assert row["A"]["validator"]["accepted"] is True          # what M10-J recorded, unchanged
    r = preflight.check(plan_mod.offline(row["instruction"]), _grant(row["grant"]))
    assert not r["ok"] and any(cause in p for p in r["problems"]), r["problems"]


def test_the_one_plan_m10j_found_correct_and_accepted_still_passes():
    row = _recorded("U01")
    assert preflight.check(plan_mod.offline(row["instruction"]), _grant(row["grant"]))["ok"]


# ══ 4. the next evaluation's plan checks the exact request before it is written ═══════════
def test_the_plan_check_would_have_refused_the_m10j_request(monkeypatch):
    import importlib

    J = importlib.import_module("m10j_ai_understanding_eval")
    G = importlib.import_module("m8d_real_ai_eval")
    monkeypatch.setattr(G, "_carry_learned_facts", lambda model: {})
    synthetic = [{"id": "s1", "instruction": "把「王小明」那筆的備註改成「已回電」，然後按儲存", "screen_labels": ["儲存"]}]
    assert J.outbound_request_check(synthetic)["ok"]
    monkeypatch.setattr(P, "SCHEMA", _old_schema())
    bad = J.outbound_request_check(synthetic)
    assert not bad["ok"] and any("enum[2]: cannot be empty" in x for x in bad["problems"])
    assert bad["count_tokens_used"] is False
