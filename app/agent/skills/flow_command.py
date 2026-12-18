"""SKILL: flow_command — teach, run, list and delete a named multi-step flow.

「教你一個流程叫週報，第一步讀桌面的成交.xlsx，第二步算每坪均價，第三步做成表格存到輸出夾」
teaches it; 「跑我的週報流程」 runs it.

This is the composition layer over the blocks 小言 already has. It adds no tools and
no permissions: each step is handed to the SAME agent path a typed sentence takes, so
a stored flow can never do something the owner could not have asked for directly, and
a step that needs confirmation still asks. The flow is a straight line — no branches,
no loops — because anything more would be the plan runner this project bans, and that
thing can only ever do what someone thought of in advance.

Teaching is immediate and needs no confirmation turn: storing a sentence is cheap and
reversible, and the read-back shows the owner exactly what was stored. The risk lives
in RUNNING, and running is gated exactly where it already was.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Optional

from app.agent.skills.spec import Preconditions, Safety, SkillSpec, Steps

HANDLER = "run_flow_command"


def _inside_a_flow(conversation_id: str) -> bool:
    """A step of a running flow is an instruction, never another flow command.

    A real run proved why this is needed on top of tighter matching: the step
    「在流程測試區建一個 today.txt」 named a workspace whose name contains 「流程」, and
    the step was answered by this skill instead of being carried out. Nesting flows
    would also be a recursion the straight-line design has no way to bound.
    """
    from app.flows import runner

    return str(conversation_id or "").startswith(runner.FLOW_CONVERSATION_PREFIX)


def _names_a_saved_flow(message: str) -> bool:
    """Run and delete are about a flow the owner SAVED. 「流程」 is an ordinary word:
    「幫我整理退貨的流程」 ran a flow called 「幫我整理退貨的」 and 「取消訂閱的流程是什麼」
    tried to delete one called 「訂閱的」. Without a name, only the bare command
    (「跑流程」「刪掉流程」) asks which one."""
    import re as _re

    from app.agent import flow_intent
    from app.flows import store

    decision = flow_intent.classify(message or "")
    if decision.get("kind") not in (flow_intent.RUN, flow_intent.DELETE):
        return True
    name = decision.get("name") or ""
    if not name:
        return len(_re.sub(r"[\s，,。.!！?？]", "", message or "")) <= 8
    try:
        if store.find(name) is not None:
            return True
    except Exception:  # noqa: BLE001 - no store means nothing saved to name
        pass
    # Not saved, but plainly a command about one (「跑我的週報流程」 / 「把晨間流程刪掉」):
    # it is answered 「沒有這個流程」. A question or a loose verb (取消 / 開始 / 走) is not.
    msg = message or ""
    if _re.search(r"怎麼|什麼|甚麼|哪|嗎|呢|[？?]", msg):
        return False
    if decision.get("kind") == flow_intent.RUN:
        return bool(_re.search(r"跑|執行", msg))
    return bool(_re.search(r"刪掉|刪除|移除", msg))


def _eligible(message: str, context: Optional[dict] = None) -> bool:
    from app.agent import flow_intent, routine_intent

    msg = message or ""
    if _inside_a_flow((context or {}).get("conversation_id") or ""):
        return False
    draft = _open_draft(str((context or {}).get("conversation_id") or ""))
    if draft and (_answer_to_draft(msg) or _edit_draft(msg, draft.get("steps") or [])):
        return True          # 「可以」 / 「第 2 步換成…」 to a drafted flow says nothing about flows
    if not flow_intent.names_a_flow(msg):
        return False
    if not _names_a_saved_flow(msg):
        return False
    # 「每天九點跑我的週報流程」 is a ROUTINE whose instruction happens to name a flow.
    # Booking it belongs to routine_reminder; the flow runs later, when it fires.
    # Excluded here so the two skills can never both be candidates -- EXCEPT while the
    # scheduler is running that stored instruction, which is the moment the flow is
    # supposed to run. Without that exception the fired routine was read as a booking
    # request, router_routines stood aside (it never books while executing), and the
    # saved flow was never run at all: the whole sentence just went to the model.
    from app.runtime import proactive

    try:
        if proactive.executing_routine():
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        if (routine_intent.classify(msg) or {}).get("kind"):
            return False
    except Exception:  # noqa: BLE001 - a classifier hiccup must not crash selection
        pass
    return True


def _reply(text: str, reason: str) -> dict:
    from app.agent import progress

    return {"status": progress.DONE, "friendly_message": text,
            "steps": [], "confirmation": None, "context_update": {},
            "metrics": {"llm_rounds": 0, "tool_calls": 0},
            "meta": {"reason": reason, "tool_loop": False}}


def _nl() -> str:
    return chr(10)


def _describe(flow: dict) -> str:
    lines = [f"{i}. {s}" for i, s in enumerate(flow.get("steps") or [], 1)]
    return _nl().join(lines)


# A drafted flow waiting for the owner's yes. Process-local and bounded: a draft
# that is never answered costs nothing and disappears with the process.
_DRAFTS: dict = {}
# Matched as a whole short answer, never as a prefix: 「記得買牛奶」 used to save the
# flow, and 「要開檔案」 used to answer a question the owner had moved on from.
_YES = frozenset({"好", "好的", "好啊", "可以", "對", "是", "就這樣", "沒問題", "存起來",
                  "記起來", "ok", "yes", "嗯", "要"})
_NO = frozenset({"不要", "不用", "算了", "先不用", "先不要", "重來", "不對", "再想想",
                 "不用了", "不要了"})
# A draft nobody answered stops being an open question.
DRAFT_GOOD_FOR_S = 15 * 60


def _answer_to_draft(message: str) -> str:
    from app.agent import confirmation_resolver

    return confirmation_resolver.short_answer(message, yes=_YES, no=_NO)


# The draft invites changes (「要改就直接跟我說…」), so the usual ways of saying one
# change the draft: 「第 2 步換成…」, 「刪掉第 3 步」, 「再加一步…」. Before these the
# invitation was a promise nothing kept - the edit went to the model as a new request.
_STEP_NO = r"第\s*([0-9一二兩三四五六七八九十]+)\s*步"
_REPLACE_RE = re.compile(r"^(?:把)?" + _STEP_NO + r"\s*(?:換成|改成|改為|換為|變成)\s*[:：，,]?\s*(.+)$")
_REMOVE_RE = re.compile(r"^(?:(?:把)?" + _STEP_NO + r"\s*(?:刪掉|刪除|拿掉|去掉|不要了?)"
                        r"|(?:刪掉|刪除|拿掉|去掉|不要)\s*" + _STEP_NO + r")$")
_ADD_RE = re.compile(r"^(?:再|多)?(?:加|新增|補)上?一步\s*[:：，,]?\s*(.+)$")


def _edit_draft(message: str, steps: list) -> Optional[list]:
    """The draft's steps after the change the owner asked for; None = not a change."""
    from app.agent import zh_numbers

    msg = unicodedata.normalize("NFKC", str(message or "")).strip()
    msg = re.sub(r"^(?:那|那就|幫我|請)\s*", "", msg)
    msg = msg.rstrip("。.!！~ ")
    steps = list(steps)
    m = _REPLACE_RE.match(msg)
    if m:
        n, text = zh_numbers.to_int(m.group(1)), m.group(2).strip("「」『』\"' ")
        if n and 1 <= n <= len(steps) and text:
            steps[n - 1] = text
            return steps
        return None
    m = _REMOVE_RE.match(msg)
    if m:
        n = zh_numbers.to_int(m.group(1) or m.group(2))
        if n and 1 <= n <= len(steps) and len(steps) > 1:
            del steps[n - 1]
            return steps
        return None
    m = _ADD_RE.match(msg)
    if m:
        from app.agent import flow_intent

        text = m.group(1).strip("「」『』\"' ")
        if text and len(steps) < flow_intent.MAX_STEPS:
            return steps + [text]
    return None


def _open_draft(conversation_id: str) -> Optional[dict]:
    """The draft this conversation is still being asked about, if it has not aged out."""
    import time

    draft = _DRAFTS.get(str(conversation_id or ""))
    if not draft:
        return None
    if time.time() - float(draft.get("at") or 0.0) > DRAFT_GOOD_FOR_S:
        _DRAFTS.pop(str(conversation_id or ""), None)
        return None
    return draft


def _draft(name: str, goal: str, conversation_id: str) -> Optional[dict]:
    """Ask 小言 for the steps. None = it could not, so the caller asks the owner."""
    from app.flows import compose

    if not name or not goal:
        return None
    proposed = compose.propose(goal, name=name)
    steps = proposed.get("steps") or []
    if not steps:
        return None
    import time

    if len(_DRAFTS) >= 32:
        _DRAFTS.pop(next(iter(_DRAFTS)), None)
    _DRAFTS[str(conversation_id or "")] = {"name": name, "steps": steps, "at": time.time()}
    body = _nl().join(f"{i}. {s}" for i, s in enumerate(steps, 1))
    return _reply(
        f"我把「{name}」拆成這幾步：{_nl()}{body}{_nl()}"
        "這樣可以嗎？說「可以」我就記起來；要改的話，說「第 2 步換成…」、「刪掉第 3 步」或「再加一步…」。",
        "flow_drafted")


def _resolve_draft(message: str, conversation_id: str) -> Optional[dict]:
    from app.flows import store

    draft = _open_draft(conversation_id)
    if not draft:
        return None
    answer = _answer_to_draft(message)
    if not answer:
        edited = _edit_draft(message, draft.get("steps") or [])
        if edited is None:
            return None
        import time

        draft.update(steps=edited, at=time.time())
        body = _nl().join(f"{i}. {s}" for i, s in enumerate(edited, 1))
        return _reply(f"改好了，「{draft['name']}」現在是這幾步：{_nl()}{body}{_nl()}"
                      "這樣可以嗎？說「可以」我就記起來。", "flow_draft_changed")
    _DRAFTS.pop(str(conversation_id or ""), None)
    if answer == "no":
        return _reply("好，那就不存了。你想要哪幾步，直接跟我說。", "flow_draft_declined")
    try:
        saved = store.save(name=draft["name"], steps=draft["steps"])
    except ValueError as e:
        return _reply(f"這個流程存不起來：{e}。", "flow_invalid")
    return _reply(
        f"好，「{saved['name']}」流程記起來了：{_nl()}{_describe(saved)}{_nl()}"
        f"之後你說「跑{saved['name']}流程」我就照這個順序做。", "flow_saved")


def _create(decision: dict, conversation_id: str = "") -> dict:
    from app.flows import store

    if decision.get("reason") == "missing_name":
        return _reply("這個流程要叫什麼名字？講一個好記的，之後你說名字我就跑。", "flow_needs_name")
    if decision.get("reason") == "needs_at_least_two_steps":
        got = decision.get("steps") or []
        # 「也要會自己建立工作流」: a goal is what the owner has. 小言 drafts the steps
        # and shows them; nothing is stored until they say yes.
        drafted = _draft(decision.get("name", ""), " ".join(got), conversation_id)
        if drafted is not None:
            return drafted
        only = f"我只聽到一步：{got[0]}。" if got else ""
        return _reply(
            only + "流程是把好幾件事串起來，只有一步的話直接跟我說就好，不用取名字。"
            "要建流程的話，把每一步分開講，例如「第一步…，第二步…」。",
            "flow_needs_more_steps")
    try:
        saved = store.save(name=decision["name"], steps=decision["steps"])
    except ValueError as e:
        return _reply(f"這個流程存不起來：{e}。", "flow_invalid")
    verb = "換成" if saved.get("replaced") else "記起來了"
    return _reply(
        f"好，「{saved['name']}」流程{verb}：{_nl()}{_describe(saved)}{_nl()}"
        f"之後你說「跑{saved['name']}流程」我就照這個順序做。",
        "flow_saved")


def _list() -> dict:
    from app.flows import store

    flows = store.list_flows()
    if not flows:
        return _reply(
            "你還沒有建過流程。流程是把幾件常做的事串成一個名字，例如"
            "「教你一個流程叫週報，第一步…，第二步…」，之後說一次名字就整套跑完。",
            "flow_none")
    body = []
    for f in flows:
        body.append(f"・{f['name']}（{len(f['steps'])} 步）")
        body.extend(f"    {i}. {s}" for i, s in enumerate(f["steps"], 1))
    return _reply("你目前有這些流程：" + _nl() + _nl().join(body), "flow_listed")


def _delete(decision: dict) -> dict:
    from app.flows import store

    if not decision.get("name"):
        return _reply("要刪哪一個流程？跟我說名字。", "flow_needs_name")
    res = store.delete(decision["name"])
    if not res.get("ok"):
        return _reply(f"我沒有找到叫「{res.get('name')}」的流程。說「有哪些流程」我列給你看。",
                      "flow_not_found")
    return _reply(f"好，「{res['name']}」流程刪掉了。", "flow_deleted")


def _report(flow: dict, report: dict) -> str:
    """Say what happened, in the tense it happened in."""
    from app.flows import runner

    name = flow.get("name") or "這個"
    total = report.get("total_steps") or 0
    done = report.get("completed_steps") or []
    stopped = report.get("stopped_at") or {}
    outcome = report.get("outcome")
    body = _nl().join(f"{d['index']}. {d['instruction']}"
                      + (f" — {d['summary']}" if d.get("summary") else "")
                      for d in done)

    if outcome == runner.COMPLETED:
        return f"「{name}」流程跑完了，{total} 步都完成：{_nl()}{body}"
    head = f"「{name}」流程做到第 {len(done)} 步（共 {total} 步）："
    if body:
        head += _nl() + body + _nl()
    where = stopped.get("instruction") or ""
    if outcome == runner.WAITING:
        return head + f"第 {stopped.get('index')} 步「{where}」要你點頭我才能做，我先停在這裡。"
    if outcome == runner.CANCELLED:
        return head + "你喊停了，我停在這裡，後面的沒做。"
    if outcome == runner.FAILED:
        return head + f"第 {stopped.get('index')} 步「{where}」出錯了，我沒有往下做。"
    detail = stopped.get("summary") or ""
    return (head + f"第 {stopped.get('index')} 步「{where}」沒有做完"
            + (f"（{detail}）" if detail else "") + "，所以我沒有往下做。")


def _run(decision: dict, conversation_id: str) -> dict:
    from app.flows import runner, store

    if not decision.get("name"):
        return _reply("要跑哪一個流程？跟我說名字，或說「有哪些流程」我列給你看。",
                      "flow_needs_name")
    flow = store.find(decision["name"])
    if not flow:
        return _reply(
            f"我沒有叫「{store.normalize_name(decision['name'])}」的流程。"
            "說「有哪些流程」我列給你看，或現在教我一個。",
            "flow_not_found")
    report = runner.run(flow, owner_conversation_id=conversation_id)
    envelope = _reply(_report(flow, report), "flow_run")
    envelope["meta"]["flow_outcome"] = report.get("outcome")
    envelope["meta"]["flow_steps_done"] = len(report.get("completed_steps") or [])
    envelope["meta"]["flow_steps_total"] = report.get("total_steps")
    if report.get("outcome") != runner.COMPLETED:
        from app.agent import progress

        envelope["status"] = progress.PARTIAL
    return envelope


def run(message: str, conversation_id: str) -> Optional[dict]:
    from app.agent import flow_intent

    if _inside_a_flow(conversation_id):
        return None          # a flow step is an instruction; carry it out
    answered = _resolve_draft(message or "", conversation_id)
    if answered is not None:
        return answered
    decision = flow_intent.classify(message or "")
    kind = decision.get("kind")
    if kind == flow_intent.CREATE:
        return _create(decision, conversation_id)
    if kind == flow_intent.LIST:
        return _list()
    if kind == flow_intent.DELETE:
        return _delete(decision)
    if kind == flow_intent.RUN:
        return _run(decision, conversation_id)
    return None          # not ours after all — the waterfall continues


SKILL = SkillSpec(
    name="flow_command",
    intent_description=(
        "使用者要建立、執行、列出或刪除一個具名的多步驟流程"
        "(例:教你一個流程叫週報、第一步…第二步…;跑我的週報流程;有哪些流程)。"
        "流程只是把小言已經會的事照順序做一遍,不新增任何權限。"
    ),
    trigger_examples={
        "positive": ["教你一個流程叫週報，第一步讀桌面的成交.xlsx，第二步做成表格",
                     "跑我的週報流程", "我有哪些流程", "週報流程不要了"],
        "negative": ["每天9點提醒我吃藥", "幫我查今天的天氣", "教你一個技能叫早報"],
    },
    preconditions=Preconditions(custom=_eligible),
    required_tools=(),
    steps=Steps.deterministic(HANDLER),
    output_contract="flow",
    safety=Safety(risk="low", external_side_effect=False),
    priority_hint=82,
    enabled=True,
    # Its replies are bare envelopes: the dispatcher saves them and dresses them
    # (display text, voice). Marked as finishing itself, every flow reply reached the
    # owner empty and was never saved to the conversation (2026-10-18).
    executor_finishes=False,
)
# Registration is performed explicitly by registry.ensure_loaded().
