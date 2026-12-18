"""Persistent execution graph for L2-L4 tasks.

The graph is descriptive state used by the existing router/loop.  It does not
schedule work and therefore does not introduce a second execution engine.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _step_id(task_id: str, index: int, action: str) -> str:
    raw = f"{task_id}:{index}:{action}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def build(task_id: str, goal: str, complexity: str, understanding: dict) -> dict:
    actions = list(understanding.get("requested_actions") or [])
    execution_required = bool(actions)
    success = list(understanding.get("success_conditions") or [])
    if not actions:
        actions = ["complete_goal"]
    subtasks = []
    for index, action in enumerate(actions):
        condition = success[index] if index < len(success) else (
            success[-1] if success else "observable result satisfies the requested goal"
        )
        subtasks.append({
            "step_id": _step_id(task_id, index, str(action)),
            "action": str(action),
            "dependencies": [] if index == 0 else [_step_id(task_id, index - 1, str(actions[index - 1]))],
            "success_condition": condition,
            "status": "pending",
            "tool": "",
            "input_hash": "",
            "executed": False,
            "verified": False,
            "evidence": [],
            "error": "",
            "duration_ms": None,
            "tool_signatures": [],
            "verification": None,
            "failure_reason": "",
            "retries": 0,
        })
    return {
        "task_id": task_id,
        "goal": goal,
        "complexity": complexity,
        "subtasks": subtasks,
        "dependencies": {s["step_id"]: list(s["dependencies"]) for s in subtasks},
        "current_step": subtasks[0]["step_id"] if subtasks else "",
        "completed_steps": [],
        "artifacts": [],
        "verification": {"status": "pending", "evidence": []},
        "failure_reason": "",
        "status": "pending",
        "execution_required": execution_required,
        "created_at": _now(),
        "updated_at": _now(),
    }


def current(graph: dict) -> dict | None:
    current_id = graph.get("current_step")
    return next((s for s in graph.get("subtasks", []) if s.get("step_id") == current_id), None)


def note_tool_result(graph: dict, *, signature: str, success: bool, verified: bool,
                     evidence=None, error: str = "", artifacts=None,
                     tool: str = "", input_hash: str = "",
                     executed: bool = False, duration_ms: int | None = None) -> dict:
    out = deepcopy(graph)
    step = current(out)
    if step is None:
        return out
    if signature not in step["tool_signatures"]:
        step["tool_signatures"].append(signature)
    step["tool"] = str(tool or step.get("tool") or "")
    step["input_hash"] = str(input_hash or step.get("input_hash") or "")
    step["executed"] = bool(executed)
    step["verified"] = bool(verified)
    step["evidence"] = list(evidence or [])
    step["error"] = str(error or "")
    step["duration_ms"] = max(0, int(duration_ms)) if duration_ms is not None else None
    step["verification"] = {
        "success": bool(success),
        "verified": bool(verified),
        "evidence": evidence or [],
    }
    if artifacts:
        for artifact in artifacts:
            if artifact not in out["artifacts"]:
                out["artifacts"].append(artifact)
    chain = _WHOLE_CHAIN.get(str(tool or ""), ())
    if success and executed and verified and (step_accepts(step, tool) or step.get("action") in chain):
        step["status"] = "completed"
        if step["step_id"] not in out["completed_steps"]:
            out["completed_steps"].append(step["step_id"])
        for later in out["subtasks"]:
            if later["status"] == "pending" and later.get("action") in chain:
                later.update(status="completed", verified=True, executed=True, tool=str(tool))
                if later["step_id"] not in out["completed_steps"]:
                    out["completed_steps"].append(later["step_id"])
        pending = next((s for s in out["subtasks"] if s["status"] == "pending"), None)
        out["current_step"] = pending["step_id"] if pending else ""
        if pending is None:
            out["status"] = "completed"
            out["verification"] = {"status": "verified", "evidence": evidence or []}
        else:
            out["status"] = "in_progress"
            out["failure_reason"] = ""
    elif success and executed and verified:
        # A sound step of another kind (looking at the page before typing) is not a
        # failure of this one: it used to mark the step blocked 「verification failed」,
        # and the progress shown to the model flipped back and forth between rounds.
        step["verified"] = False
        out["updated_at"] = _now()
        return out
    else:
        from app.agent import recovery_policy

        step["status"] = "blocked"
        step["failure_reason"] = error or (
            "post_execution_verification_failed" if success else "tool_failed"
        )
        step["recovery"] = recovery_policy.next_action(step.get("retries", 0))
        step["retries"] = int(step.get("retries", 0)) + 1
        out["failure_reason"] = step["failure_reason"]
        out["status"] = "blocked"
    out["updated_at"] = _now()
    return out


_ACTION_WORDS = {
    "open_service": "打開使用者指名的網站",
    "ask_question": "把問題輸入並送出",
    "read_answer": "讀回網站給的答案",
    "compose": "寫出內容",
    "show_preview": "把草稿呈現給使用者看",
    "fill_editor": "填進發文框",
    "publish": "真的送出並驗證",
    "research": "查資料",
    "read_document": "讀檔案",
    "file_browse": "找檔案",
    "complete_goal": "你交代的這件事",
}


# Which tools can satisfy a step. A step used to advance on ANY verified tool, so
# three steps meant 「three verified tool calls happened」 - a task finished in two
# would be reported unfinished, and a tool unrelated to the step ticked it off. Kept
# deliberately loose (substring match): the point is that a read cannot stand in for
# a submit, not to enumerate a tool registry that changes.
# Which tools can satisfy a step. Loose enough not to enumerate a registry that
# changes, tight enough that the wrong kind of evidence cannot tick a step off.
#
# Measured on a live run: 小言 opened ChatGPT, pressed keys, took screenshots and
# never typed the question - and all three steps showed done, because press_key
# matched 「把問題輸入並送出」. A keypress with nothing entered submits nothing,
# and a snapshot is perception, not having read an answer.
_ACTION_TOOLS: dict[str, tuple[str, ...]] = {
    "open_service": ("navigate", "open", "bring_to_front", "focus"),
    "ask_question": ("type", "set_field", "fill", "commit", "submit"),
    "read_answer": ("read_page", "read_text", "extract", "get_text", "get_page"),
}


# Tools that do a whole chain of steps in one call: ask_other_ai opens the chat, sends
# the question and reads the answer back. Counted as one step, the graph kept the model
# 「on step 2」 after the answer was in hand; it redid everything by hand for 15 rounds
# and the turn ended 「stuck at sending」 (2026-10-18).
_WHOLE_CHAIN: dict[str, tuple[str, ...]] = {
    "ask_other_ai": ("open_service", "ask_question", "read_answer"),
}


def step_accepts(step: dict | None, tool: str) -> bool:
    """Can this tool satisfy this step? True when the step declares nothing."""
    expected = _ACTION_TOOLS.get(str((step or {}).get("action") or ""))
    if not expected:
        return True
    name = str(tool or "").lower()
    return any(part in name for part in expected)


def step_label(step: dict | None) -> str:
    """A step in words a person recognises, never the internal action name."""
    action = str((step or {}).get("action") or "")
    # The fallback used to be the raw action, which contradicts the line above it:
    # 「第三個是什麼」 was answered 「我停在「file_browse」這一步」. Actions are
    # English identifiers - research / fill_editor / file_browse - so an unmapped one
    # is jargon by definition. Technical names live behind 「查看執行過程」.
    return _ACTION_WORDS.get(action) or "這件事"


def public_steps(graph: dict) -> list[dict]:
    """The plan as blocks for the 「查看執行過程」 panel: label + state only.

    No tool names, no signatures, no payloads - the panel is where technical
    detail is allowed to live, not where raw internals are dumped."""
    if not graph or not graph.get("execution_required", True):
        return []
    current_id = str(graph.get("current_step") or "")
    out = []
    for step in graph.get("subtasks") or []:
        out.append({
            "label": step_label(step),
            "done": bool(step.get("verified")),
            "current": str(step.get("step_id") or "") == current_id,
        })
    return out


def progress_note(graph: dict) -> str:
    """Where this task stands, for the model to read before it decides again.

    The graph tracked every step and the model never saw any of it, so it had no
    way to know it was two steps into a three-step job. That is how a run ended
    with the question typed into ChatGPT and never sent - nothing in front of it
    said a step was outstanding. Short and plain: a long dump would just crowd out
    the rest of the context."""
    if not graph or not graph.get("execution_required", True):
        return ""
    steps = list(graph.get("subtasks") or [])
    if not steps:
        return ""
    step = current(graph)
    done = [s for s in steps if s.get("verified")]
    index = steps.index(step) + 1 if step in steps else len(done) + 1
    names = [_ACTION_WORDS.get(str(s.get("action")), str(s.get("action"))) for s in steps]
    lines = ["進度：這件事共 " + str(len(steps)) + " 步——" + " → ".join(names) + "。"]
    if done:
        lines.append("已完成並驗證：" + "、".join(
            _ACTION_WORDS.get(str(s.get("action")), str(s.get("action"))) for s in done) + "。")
    if step:
        label = _ACTION_WORDS.get(str(step.get("action")), str(step.get("action")))
        lines.append("目前在第 " + str(index) + " 步：" + label + "。")
        lines.append("這一步沒有真的完成並被驗證之前，不要收尾、也不要說稍後處理。"
                     "真的做不下去就說卡在哪一步。")
    return chr(10).join(lines)


def completion_decision(graph: dict) -> dict:
    """Single honest completion gate for non-publish Task Graphs."""
    if not graph.get("execution_required", True):
        return {"completed": True, "status": "response_completed", "next_action": ""}
    if graph.get("status") == "completed":
        return {"completed": True, "status": "completed", "next_action": ""}
    step = current(graph)
    recovery = (step or {}).get("recovery") or {}
    return {
        "completed": False,
        "status": str(graph.get("status") or "pending"),
        "current_step": str((step or {}).get("step_id") or ""),
        "failure_reason": str((step or {}).get("failure_reason") or graph.get("failure_reason") or ""),
        "next_action": str(recovery.get("action") or "continue_verified_steps"),
        "stop": bool(recovery.get("stop")),
    }


def public_view(graph: dict) -> dict:
    """Return stable graph data without tool payloads or private content."""
    return json.loads(json.dumps(graph, ensure_ascii=False))
