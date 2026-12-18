"""A language model may PROPOSE a task's structure; the local controller decides (M10-B / M10-D).

The offline parser (intent.py) reads structure - quoted arguments and the words around them -
and says when it cannot. Everyday phrasing it cannot read (「粉絲現在看得到了嗎」, an unquoted
name, a person AND a document, 「先開…接著…」) can be proposed by a language model as a
structured plan (plan.TaskPlan):

    kind        perform | ask_result | verify_result | unclear
    steps       op (open / type / press / save / act / ask / verify) with
                target       the record, file or item acted on or asked about
                qualifiers   other fields of the SAME record (a person, a month, a number)
                control      the exact label of the button to press
                text         the exact content to enter        field     where it goes
                location     end / replace                     destination  a recipient / site named
                outcome      what would show it done (a closed set of meanings)
    prohibitions  operations the owner said NOT to do

M10-D: the proposal is used AS a structure. It used to be written back as sentences and parsed
again - whatever a sentence could not say (two clues for one record, a recipient) was lost and
any plan the small grammar could not re-read was refused. Now `validate` checks it field by
field and returns a TaskPlan:
  - every target / qualifier / text / field / destination must be in the owner's own words
    (spacing, punctuation and a few character variants aside); text is held to the owner's
    exact words; a control may also be an exact label read on the screen - nothing is invented;
  - the model may NORMALIZE a meaning (「看得到了嗎」 -> outcome published) but not loosen what
    the words name: an outcome that contradicts the operation the words name is refused, and
    an inward outcome (saved / a saved draft) only when the words speak of saving or a draft;
  - where the local parser DOES read something it must not be contradicted: a question stays a
    question, an unclear request stays unclear, every control / text / quoted target it read
    must be in the plan in the same order, and its prohibitions are always kept (the model can
    only ADD prohibitions);
  - the authorization each step needs (`requires`) is decided locally from the operation, never
    taken from the model; nothing is authorized here - the preflight and the shared gate judge
    the plan exactly as a parsed one.

`interpret_with_model` is the call. It is DISABLED unless XIAOYAN_MODEL_INTERPRETER=1 AND the
owner has switched real AI on with a budget (app/runtime/ai_budget, limits 0 by default); the
request goes through app/reasoning/engine.ask, which refuses anything the budget does not
cover. Nothing in the package calls it by default (`interpret(mode="offline")`).
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Callable, Optional

from app.visual_action import intent as intent_mod
from app.visual_action import status

OPS = ("open", "type", "press", "save", "act", "ask", "verify")
OUTCOMES = {
    "published": {status.PUBLISHED}, "sent": {status.SENT}, "submitted": {status.SUBMITTED},
    "approved": {status.APPROVED}, "uploaded": {status.UPLOADED}, "deleted": {status.DELETED},
    "booked": {status.BOOKED}, "saved": {status.SAVED}, "draft_saved": {status.DRAFT_SAVED},
    "completed": {status.COMPLETED}, "none": set(),
}
_INWARD = ("saved", "draft_saved")
_VERB = {"published": "發佈", "sent": "寄出", "submitted": "送出", "approved": "核准", "uploaded": "上傳",
         "deleted": "刪除", "booked": "預約", "saved": "儲存", "draft_saved": "存成草稿", "completed": "完成"}
PROHIBITIONS = ("publish", "send", "delete", "pay", "submit", "upload", "edit")
_PROHIBITION_KINDS = {"publish": {"publish", status.PUBLISHED}, "send": {"send", status.SENT},
                      "delete": {"destructive", status.DELETED}, "pay": {"pay", status.PAID},
                      "submit": {status.SUBMITTED}, "upload": {status.UPLOADED}, "edit": {"edit"}}

# Where typed words go. "none" says 「not applicable」 (a step that types nothing): Gemini refuses an
# empty string as an enum value (M10-J, HTTP 400 on enum[2]), and an empty value is never sent.
LOCATIONS = ("end", "replace", "none")
_STEP_PROPS = {"op": {"type": "string", "enum": list(OPS)}, "target": {"type": "string"},
               "qualifiers": {"type": "array", "items": {"type": "string"}},
               "control": {"type": "string"}, "text": {"type": "string"}, "field": {"type": "string"},
               "location": {"type": "string", "enum": list(LOCATIONS)},
               "app": {"type": "string"}, "recipient": {"type": "string"}, "destination": {"type": "string"},
               "outcome": {"type": "string", "enum": list(OUTCOMES)}}
SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": ["perform", "ask_result", "verify_result", "unclear"]},
        "steps": {"type": "array", "maxItems": intent_mod.MAX_PLANNED_STEPS,
                  "items": {"type": "object", "properties": _STEP_PROPS, "required": ["op"]}},
        "prohibitions": {"type": "array", "items": {"type": "string", "enum": list(PROHIBITIONS)}},
        "unclear_reason": {"type": "string"},
    },
    "required": ["kind", "steps"],
}
PLAN_SCHEMA = SCHEMA

SYSTEM_PROMPT = """你是電腦操作助手的「指令理解」元件。你只把使用者的一句繁體中文指令，拆成結構化的步驟，不做任何操作、不做安全判斷。

規則：
1. 只輸出一個 JSON 物件，符合給定的 schema。
2. kind：使用者在問結果是否已完成（例如「…了嗎」「有沒有…」）是 ask_result；要你「確認一下／檢查一下…有沒有…」是 verify_result；要你去做事是 perform；分不出是要你去做、還是要你查（例如「幫我確認訂單」而畫面上有「確認訂單」按鈕）是 unclear。
3. 每個步驟的 op：open（打開檔案、程式、頁面）、type（輸入文字）、press（按按鈕）、save（存檔）、act（沒有指明按鈕的刪除／寄出／發佈）、ask 或 verify（問題只有一步）。
4. target：要操作或詢問的那一筆／那個檔案／那篇的名稱；qualifiers：同一筆紀錄的其他線索（人名、月份、編號等），每個都是原句裡的字；control：要按的按鈕的標籤；text：要輸入的內容；field：輸入到哪一欄（文件則留空）；location：end（加在最後）、replace（取代欄位內容），不是輸入文字的步驟寫 none；app：使用者說的程式或網站；recipient：使用者說的收件人。
5. 這些字串必須照抄使用者原句裡的字，不可以改寫、補字、翻譯或猜測。按鈕標籤也可以照抄下方「畫面上看得到的按鈕」裡的一個名稱。原句和畫面都沒有的東西，一律不要寫。
6. outcome：這一步做完（或問題問的事）在畫面上應該顯示哪一種結果：published（已發佈）、sent（已寄出／已送達）、submitted（已送出／已報名）、approved（已核准）、uploaded（已上傳）、deleted（已刪除）、booked（已預約）、saved（已儲存）、draft_saved（草稿已儲存）、completed（只問有沒有完成）、none（不需要）。請依使用者的意思判斷，例如「粉絲看得到了嗎」是 published。
7. prohibitions：使用者明說不要做的事（publish、send、delete、pay、submit、upload、edit）。
8. 不要決定是否有權限、身分或收件人是否正確，那些由別的元件判斷。不要加入使用者沒說的步驟。
9. 使用者要求的每一個動作都必須各自成為一個步驟，不可以省略任何一個（例如「…填好，然後結案」要有填寫和結案兩個步驟）。句子裡只要有一部分看不懂或無法寫成步驟，kind 就是 unclear，並在 unclear_reason 照抄看不懂的那一段。
10. 只說「要做事」但沒說做什麼的部分（例如「那個也一起處理一下」「順便弄好」「看著辦」）不要猜它指什麼，也不要把它寫成紀錄的名稱：kind 是 unclear。"""


class ModelInterpretationDisabled(RuntimeError):
    pass


def enabled() -> bool:
    """The model interpreter may be called only when the owner switched it on explicitly
    (XIAOYAN_MODEL_INTERPRETER=1) - and even then app/reasoning/engine refuses any request
    the AI budget (0 by default) does not cover."""
    return os.environ.get("XIAOYAN_MODEL_INTERPRETER", "").strip() == "1"


def build_request(task: str, evidence: tuple = ()) -> tuple[str, str]:
    """(system, user) exactly as they would be sent. `evidence`: button labels read on the
    screen (names only - no page text, no field values, no screenshots)."""
    controls = [str(c)[:30] for c in evidence if str(c).strip()][:40]
    user = json.dumps({"指令": str(task), "畫面上看得到的按鈕": controls}, ensure_ascii=False)
    return SYSTEM_PROMPT, user


def interpret_with_model(task: str, evidence: tuple = (), *, stand_in: Optional[Callable[[str, str], str]] = None
                         ) -> dict[str, Any]:
    """{'ok', 'proposal', 'reason', 'message', 'meta'}. With `stand_in` the request is answered
    locally (simulated, no network, no cost). Without it the call is disabled unless enabled()."""
    from app.reasoning import engine

    system, user = build_request(task, evidence)

    def shape(d: dict) -> dict:
        if not isinstance(d, dict) or "kind" not in d or not isinstance(d.get("steps"), list):
            raise engine.InvalidAnswer("不是指令結構")
        return d
    if stand_in is None and not enabled():
        raise ModelInterpretationDisabled("model-assisted interpretation is not enabled (no AI calls)")
    t = engine.Task(name="task_interpretation", system=system, user=user, validate=shape,
                    stand_in=stand_in or (lambda s, u: "{}"), ref=str(task)[:40], schema=SCHEMA)
    r = engine.ask(t, mode=engine.SIMULATED if stand_in is not None else engine.AI)
    return {"ok": r.ok, "proposal": r.data if r.ok else None, "reason": r.reason, "message": r.message,
            "meta": r.meta, "raw": r.raw}


# ── validation ─────────────────────────────────────────────────────────────────────
_VARIANTS = str.maketrans({"佈": "布", "臺": "台", "裏": "裡", "綫": "線", "峯": "峰"})


def _plain(s: str) -> str:
    return re.sub(r"[\s、，,。.：:；;！!？?「」『』“”\"〈〉《》（）()]+", "", str(s or "")).lower().translate(_VARIANTS)


def _exact(s: str) -> str:
    return "".join(str(s or "").split()).translate(_VARIANTS)


def _check_word_is_only_content(task: str, proposal: dict) -> bool:
    """The local parser calls a request unclear (do it, or check it?) because of a word like
    確認. When every such word lies inside the exact words the plan TYPES (「最後加上已確認」),
    the request is not a check at all. A word inside a button's or a record's name never counts:
    「幫我確認預約」 with a 「確認預約」 button stays a question to the owner."""
    spans = [m.span() for m in intent_mod._CHECK_VERB_RE.finditer(str(task or ""))]
    if not spans or not isinstance(proposal.get("steps"), list):
        return False
    texts = [str(s.get("text") or "") for s in proposal["steps"] if isinstance(s, dict) and s.get("op") == "type"]
    covered = []
    for t in texts:
        start = str(task).find(t) if t else -1
        if start >= 0:
            covered.append((start, start + len(t)))
    return all(any(a <= s0 and e0 <= b for a, b in covered) for s0, e0 in spans)


def _requires(op: str, control: str, expected: set, field_: str, documents: bool) -> str:
    from app.visual_action import plan as plan_mod

    return plan_mod.requires_of(op, control=control, expected=expected, field_=field_, documents=documents)


def validate(task: str, proposal: dict, evidence: tuple = ()) -> dict[str, Any]:
    """{'accepted': bool, 'problems': [...], 'intent': TaskPlan | None} - 'intent' holds the
    validated STRUCTURED plan (also under 'plan')."""
    from app.visual_action import plan as plan_mod

    problems: list[str] = []
    local = intent_mod.parse(task)
    if not isinstance(proposal, dict):
        return {"accepted": False, "problems": ["not_an_object"], "intent": None, "plan": None}
    kind = proposal.get("kind")
    if kind not in ("perform", "ask_result", "verify_result", "unclear"):
        problems.append("bad_kind")
    if local.kind in (intent_mod.ASK, intent_mod.VERIFY) and kind == "perform":
        problems.append("question_turned_into_action")
    if local.kind == intent_mod.PERFORM and kind in ("ask_result", "verify_result"):
        problems.append("action_turned_into_question")
    # M10-K: an ambiguous request stays ambiguous whatever definite kind is proposed - a question
    # too (M10-J2 U11: 「幫我確認一下…預約」 beside a 「確認預約」 button was accepted as a check).
    definite = kind in ("perform", "ask_result", "verify_result")
    if local.kind == intent_mod.UNCLEAR and definite and not _check_word_is_only_content(task, proposal):
        problems.append("unclear_request_made_definite")
    raw_steps = proposal.get("steps")
    if not isinstance(raw_steps, list):
        return {"accepted": False, "problems": problems + ["steps_not_a_list"], "intent": None, "plan": None}
    if len(raw_steps) > intent_mod.MAX_PLANNED_STEPS:
        problems.append("too_many_steps")
    whole, exact_whole = _plain(task), _exact(task)
    on_screen = {_plain(c) for c in evidence if str(c).strip()}
    prohibited: set = set(local.forbidden_kinds)
    for pr in proposal.get("prohibitions") or []:
        if pr not in PROHIBITIONS:
            problems.append("bad_prohibition")
        else:
            prohibited |= _PROHIBITION_KINDS[pr]
    documents = any(isinstance(x, dict) and x.get("op") == "type" and not x.get("field") for x in raw_steps)
    steps = []
    for i, st in enumerate(raw_steps):
        if not isinstance(st, dict) or st.get("op") not in OPS:
            problems.append(f"step{i}:bad_op")
            continue
        quals = st.get("qualifiers") or []
        if not isinstance(quals, list):
            problems.append(f"step{i}:qualifiers_not_a_list")
            quals = []
        for k in ("target", "field", "app", "recipient", "destination"):
            v = str(st.get(k) or "")
            if v and _plain(v) not in whole:
                problems.append(f"step{i}:{k}_not_in_the_task")
        for q in quals:
            if not str(q).strip() or _plain(q) not in whole:
                problems.append(f"step{i}:qualifier_not_in_the_task")
        txt = str(st.get("text") or "")
        if txt and _exact(txt) not in exact_whole:
            problems.append(f"step{i}:text_not_in_the_task")
        ctl = str(st.get("control") or "")
        if ctl and _plain(ctl) not in whole and _plain(ctl) not in on_screen:
            problems.append(f"step{i}:control_not_in_the_task_or_on_the_screen")
        op = st["op"]
        if op == "type" and not txt:
            problems.append(f"step{i}:type_without_text")
        if op == "press" and not ctl:
            problems.append(f"step{i}:press_without_control")
        if op in ("ask", "verify") and (len(raw_steps) != 1 or kind not in ("ask_result", "verify_result")):
            problems.append(f"step{i}:question_step_out_of_place")
        if op == "act" and not (st.get("outcome") and st.get("outcome") != "none"):
            problems.append(f"step{i}:act_without_outcome")
        outcome = str(st.get("outcome") or "none")
        if outcome not in OUTCOMES:
            problems.append(f"step{i}:bad_outcome")
            continue
        # The words' own operation bounds what the model may say would show it done.
        words = " ".join(str(st.get(k) or "") for k in ("control", "target")) if op == "press" else task
        named = status.needed_for(ctl if op == "press" and ctl else words) - {status.COMPLETED} - \
            {x for x in status.needed_for(words) if str(x).startswith("completed:")}
        if OUTCOMES[outcome] and named and not OUTCOMES[outcome] <= named:
            problems.append(f"step{i}:outcome_contradicts_the_words:{outcome}")
        if outcome in _INWARD and status.operation_of(words) not in ("save", "draft"):
            problems.append(f"step{i}:inward_outcome_not_in_the_words:{outcome}")
        expected = set(OUTCOMES[outcome]) or (status.needed_for(ctl) if op == "press" and ctl else set())
        if op in ("ask", "verify") and outcome == "completed" and status.operation_of(task):
            expected |= {status.completed_of(status.operation_of(task))}
        if op == "save":
            expected = expected or {status.SAVED}
        requires = _requires(op, ctl, expected, str(st.get("field") or ""), documents)
        if (expected | {requires}) & prohibited:
            problems.append(f"step{i}:step_is_prohibited:{outcome if OUTCOMES[outcome] else requires}")
        field_ = str(st.get("field") or "")
        given_loc = str(st.get("location") or "")
        if given_loc and given_loc not in LOCATIONS:
            problems.append(f"step{i}:bad_location")
        if given_loc in ("", "none"):
            given_loc = ""                 # not applicable: the same default an unset value always had
        loc = given_loc or ("end" if op == "type" and not field_ else ("replace" if op == "type" else ""))
        steps.append(plan_mod.PlanStep(op, plan_mod.Target(str(st.get("target") or st.get("app") or ""),
                                                           tuple(str(q) for q in quals)),
                                       control=ctl, text=txt, field=field_, location=loc,
                                       destination=str(st.get("recipient") or st.get("destination") or ""),
                                       expected=frozenset(expected), requires=requires,
                                       clause=str(st.get("target") or ctl or txt or op)[:40]))
    # M10-H: names in the right roles - a recipient where the sentence puts a recipient, a record
    # where it names a record (string presence alone is not enough; the model cannot reassign roles).
    from app.visual_action import roles

    problems += roles.check_plan(task, steps)
    # Where the local parser reads something, the plan must not contradict it.
    if not problems and local.kind == intent_mod.PERFORM:
        got = iter(steps)
        lp = plan_mod.from_intent(task, local)
        for ls, lps in zip(local.steps, lp.steps):
            # The same operation (an `act` may be proposed as the press of its button - the same
            # authorization), and the control / text the parser read.
            # An `act`'s words (「發佈出去」) only describe the act - not a label to match.
            if not any((g.op == ls.op or (ls.op == "act" and g.op == "press" and g.requires == lps.requires))
                       and (ls.op == "act" or not ls.control or g.control == ls.control)
                       and (not ls.text or g.text == ls.text)
                       for g in got):
                problems.append(f"local_reading_contradicted:{ls.op}:{(ls.control or ls.text or ls.target)[:20]}")
                break
        # Every target the parser read is kept: as a name or a qualifier, or refined into a name
        # and qualifiers that all stand inside it (「王小明的三月份報價單」 -> 報價單 + 王小明, 三月份).
        for lt in {_plain(ls.target) for ls in local.steps if ls.target}:
            kept = any(lt == _plain(n) for g in steps for n in (g.target.name,) + tuple(g.target.qualifiers) if n) or any(
                g.target.name and all(_plain(n) in lt for n in (g.target.name,) + tuple(g.target.qualifiers))
                for g in steps)
            if not kept:
                problems.append("local_target_dropped")
                break
    if problems:
        return {"accepted": False, "problems": problems, "intent": None, "plan": None}
    k = {"perform": intent_mod.PERFORM, "ask_result": intent_mod.ASK, "verify_result": intent_mod.VERIFY,
         "unclear": intent_mod.UNCLEAR}[kind]
    tp = plan_mod.TaskPlan(k, steps, frozenset(prohibited), task, "model", tuple(local.forbidden),
                           "model_proposal_validated")
    # M10-F: the same coverage rule as for the offline reading - a proposal that leaves a part of
    # the instruction out (「…然後結案」 without the closing step) or adds a step the instruction
    # never asked for is refused, never run in part.
    if k == intent_mod.PERFORM:
        from app.visual_action import coverage

        from app.visual_action import accounting

        cov = coverage.check(task, tp)
        # M10-I: and the independent accounting - every clause said by the plan's own arguments
        # and operation words, never by the record phrases the model wrote.
        acc = accounting.check(task, tp)
        problems += [f"instruction_not_covered:{c[:30]}" for c in dict.fromkeys(acc["unresolved"] + cov["unresolved"])]
        problems += [f"step{i}:step_not_in_the_instruction"
                     for i in sorted(set(cov["untraceable_steps"]) | set(acc["unsupported_steps"]))]
        problems += [f"prohibition_dropped:{x}" for x in cov["prohibitions_dropped"]]
        if problems:
            return {"accepted": False, "problems": problems, "intent": None, "plan": None, "coverage": cov}
    # M10-K: then the same meaning checks a semantic frame meets (semantic_check) - every word of the
    # instruction accounted for (a question that lost whose record or which field is refused, M10-J2
    # U13), every action read again from its words, requests that contradict prohibitions.
    from app.visual_action import semantic as sem_mod
    from app.visual_action import semantic_check

    sv = semantic_check.validate(task, sem_mod.lift(proposal, tuple(evidence), task=task), tuple(evidence), lifted=True)
    if sv["problems"]:
        return {"accepted": False, "problems": [f"semantic:{p}" for p in sv["problems"]], "intent": None,
                "plan": None}
    return {"accepted": True, "problems": [], "intent": tp, "plan": tp}


def interpret(task: str, evidence: tuple = (), *, mode: str = "offline",
              stand_in: Optional[Callable[[str, str], str]] = None) -> dict[str, Any]:
    """The task's structure: the offline parser's ('offline'), or a model's proposal validated
    against it ('model'). Whatever the model does, a refusal or a failure falls back to the
    offline reading - never to an unvalidated plan."""
    from app.visual_action import plan as plan_mod

    if mode == "semantic":
        return interpret_semantic(task, evidence, stand_in=stand_in)
    local = plan_mod.offline(task)
    if mode != "model":
        return {"source": "offline", "intent": local, "plan": local, "problems": []}
    try:
        r = interpret_with_model(task, evidence, stand_in=stand_in)
    except ModelInterpretationDisabled as exc:
        return {"source": "offline", "intent": local, "plan": local, "problems": [], "fallback": str(exc)}
    if not r["ok"]:
        return {"source": "offline", "intent": local, "plan": local, "problems": [], "fallback": r["reason"],
                "meta": r["meta"]}
    v = validate(task, r["proposal"], evidence)
    if not v["accepted"]:
        return {"source": "offline", "intent": local, "plan": local, "problems": v["problems"],
                "fallback": "proposal_refused", "meta": r["meta"]}
    return {"source": "model", "intent": v["plan"], "plan": v["plan"], "problems": [], "meta": r["meta"]}


# ── M10-K: semantic understanding first, the screen steps planned locally ───────────────
def interpret_semantic_with_model(task: str, evidence: tuple = (), *,
                                  stand_in: Optional[Callable[[str, str], str]] = None) -> dict[str, Any]:
    """Ask a model only WHAT is wanted (semantic.SCHEMA) - no open / press / save steps. Disabled
    exactly like `interpret_with_model`; with `stand_in` it is answered locally (no network)."""
    from app.reasoning import engine
    from app.visual_action import semantic as S

    system, user = S.build_request(task, evidence)

    def shape(d: dict) -> dict:
        if not isinstance(d, dict) or "kind" not in d or not isinstance(d.get("requests"), list):
            raise engine.InvalidAnswer("不是語意結構")
        return d
    if stand_in is None and not enabled():
        raise ModelInterpretationDisabled("model-assisted interpretation is not enabled (no AI calls)")
    t = engine.Task(name="task_semantics", system=system, user=user, validate=shape,
                    stand_in=stand_in or (lambda s, u: "{}"), ref=str(task)[:40], schema=S.SCHEMA,
                    max_output_tokens=S.MAX_OUTPUT_TOKENS)
    r = engine.ask(t, mode=engine.SIMULATED if stand_in is not None else engine.AI)
    return {"ok": r.ok, "proposal": r.data if r.ok else None, "reason": r.reason, "message": r.message,
            "meta": r.meta, "raw": r.raw}


def interpret_semantic(task: str, evidence: tuple = (), *,
                       stand_in: Optional[Callable[[str, str], str]] = None) -> dict[str, Any]:
    """A model's semantic frame, checked against the owner's words (semantic_check), then planned
    into screen steps by fixed rules (gui_planner). A refused frame, or no answer, falls back to the
    offline reading - never to an unchecked frame. Nothing here authorizes anything: the plan still
    meets preflight and decide."""
    from app.visual_action import gui_planner
    from app.visual_action import plan as plan_mod
    from app.visual_action import semantic as S
    from app.visual_action import semantic_check

    local = plan_mod.offline(task)
    try:
        r = interpret_semantic_with_model(task, evidence, stand_in=stand_in)
    except ModelInterpretationDisabled as exc:
        return {"source": "offline", "intent": local, "plan": local, "problems": [], "fallback": str(exc)}
    if not r["ok"]:
        return {"source": "offline", "intent": local, "plan": local, "problems": [], "fallback": r["reason"],
                "meta": r["meta"]}
    frame = S.from_answer(r["proposal"], origin="model")
    v = semantic_check.validate(task, frame, evidence)
    if not v["accepted"]:
        return {"source": "offline", "intent": local, "plan": local, "problems": v["problems"],
                "fallback": "frame_refused", "frame": frame.as_dict(), "semantic": v, "meta": r["meta"]}
    tp = gui_planner.plan(frame, task, evidence)
    return {"source": "model", "intent": tp, "plan": tp, "problems": [], "frame": frame.as_dict(), "semantic": v,
            "meta": r["meta"]}
