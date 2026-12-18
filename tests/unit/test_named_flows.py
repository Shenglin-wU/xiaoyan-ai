"""Named flows: the composition layer over the blocks 小言 already has.

「教你一個流程叫週報，第一步…，第二步…」 stores a sequence; 「跑我的週報流程」 runs it.

What these tests are really guarding is that composition did NOT become a second
execution engine. The runner owns no tools, no safety decisions and no planning: it
calls the ONE agent entry once per step and then decides only whether to take the
next one. So the tests are mostly about stopping — a step that did not finish, a step
waiting on the owner, and 停 — because those are the moments where a flow runner is
tempted to carry on and report success it did not have.
"""

from __future__ import annotations

import pytest

from app.agent import flow_intent, progress
from app.flows import runner, store


# --------------------------------------------------------------------------- parsing

def test_teaching_a_flow_names_it_and_orders_the_steps():
    d = flow_intent.classify(
        "教你一個流程叫週報，第一步讀桌面的成交.xlsx，第二步算每坪均價，第三步做成表格存到輸出夾")
    assert d["kind"] == flow_intent.CREATE
    assert d["name"] == "週報"
    assert d["steps"] == ["讀桌面的成交.xlsx", "算每坪均價", "做成表格存到輸出夾"]


@pytest.mark.parametrize("message, steps", [
    ("建立一個流程：叫帶看回報，步驟是：1. 讀今天的帶看紀錄 2. 整理成三行摘要 3. 存成 word",
     ["讀今天的帶看紀錄", "整理成三行摘要", "存成 word"]),
    ("教你一個流程叫早安，先看今天天氣，再念給我聽", ["看今天天氣", "念給我聽"]),
    ("新增流程 開發信，內容是：① 讀客戶名單 ② 依名單寫開發信 ③ 存成 word",
     ["讀客戶名單", "依名單寫開發信", "存成 word"]),
])
def test_people_write_steps_in_more_than_one_way(message, steps):
    assert flow_intent.classify(message)["steps"] == steps


def test_a_date_inside_a_step_is_not_a_step_number():
    """「1. 」 splits; 2026.09 is a date and must survive."""
    d = flow_intent.classify("教你一個流程叫報表，讀 2026.09 的資料，再做成表格")
    assert d["steps"] == ["讀 2026.09 的資料", "做成表格"]


def test_one_step_is_not_a_flow():
    d = flow_intent.classify("教你一個流程叫測試，只做一件事")
    assert d["reason"] == "needs_at_least_two_steps"


@pytest.mark.parametrize("message, kind, name", [
    ("跑我的週報流程", flow_intent.RUN, "週報"),
    ("執行帶看回報流程", flow_intent.RUN, "帶看回報"),
    ("我有哪些流程", flow_intent.LIST, ""),
    ("刪掉週報流程", flow_intent.DELETE, "週報"),
    ("早安流程不要了", flow_intent.DELETE, "早安"),
])
def test_the_other_things_people_say_about_flows(message, kind, name):
    d = flow_intent.classify(message)
    assert (d["kind"], d["name"]) == (kind, name)


@pytest.mark.parametrize("message", ["幫我查楊梅的行情", "每天九點提醒我吃藥", "教你一個技能叫早報"])
def test_ordinary_instructions_are_not_flows(message):
    assert not flow_intent.names_a_flow(message)


# --------------------------------------------------------------------------- storage

def test_a_flow_is_stored_and_found_by_the_name_people_say():
    store.save(name="週報", steps=["讀成交.xlsx", "做成表格"])
    assert store.find("週報")["steps"] == ["讀成交.xlsx", "做成表格"]
    assert store.find("週報流程")["name"] == "週報", "「流程」 is part of how it is said, not the name"


def test_teaching_the_same_name_again_corrects_it_rather_than_duplicating():
    """Two flows called 週報 would make 「跑週報流程」 ambiguous forever."""
    store.save(name="週報", steps=["舊的第一步", "舊的第二步"])
    again = store.save(name="週報", steps=["新的第一步", "新的第二步"])
    assert again["replaced"] is True
    assert [f["name"] for f in store.list_flows()].count("週報") == 1
    assert store.find("週報")["steps"] == ["新的第一步", "新的第二步"]


def test_a_one_step_flow_is_refused_by_the_store_too():
    with pytest.raises(ValueError):
        store.save(name="沒用", steps=["只有一步"])


def test_deleting_a_flow_that_is_not_there_says_so():
    assert store.delete("不存在的")["reason"] == "not_found"


# --------------------------------------------------------------------------- running

def _flow(*steps):
    return store.save(name="測試流程", steps=list(steps))


def _handler(results):
    """A fake agent entry: returns the next canned envelope per call."""
    calls = []

    def handler(instruction, conversation_id, **kw):
        calls.append((instruction, conversation_id))
        return results[len(calls) - 1]

    handler.calls = calls
    return handler


def _done(text="好了"):
    return {"status": progress.DONE, "friendly_message": text}


def test_every_step_goes_through_the_one_agent_entry_in_order():
    flow = _flow("第一件事", "第二件事", "第三件事")
    handler = _handler([_done(), _done(), _done()])
    report = runner.run(flow, handler=handler)
    assert [c[0] for c in handler.calls] == ["第一件事", "第二件事", "第三件事"]
    assert report["outcome"] == runner.COMPLETED
    assert len({c[1] for c in handler.calls}) == 1, "steps share one conversation so they see each other's work"
    assert handler.calls[0][1].startswith(runner.FLOW_CONVERSATION_PREFIX), (
        "and it is not the owner's own chat")


def test_a_step_that_did_not_finish_stops_the_flow():
    """Carrying on would run later steps against a result that is not there."""
    flow = _flow("第一件事", "第二件事", "第三件事")
    handler = _handler([_done(), {"status": progress.FAILED, "friendly_message": "打不開"},
                        _done()])
    report = runner.run(flow, handler=handler)
    assert len(handler.calls) == 2, "the third step never ran"
    assert report["outcome"] == runner.STOPPED
    assert report["stopped_at"]["index"] == 2


def test_a_step_waiting_for_the_owner_pauses_the_flow():
    """The runner never answers a confirmation on the owner's behalf."""
    flow = _flow("第一件事", "刪掉那個檔案", "第三件事")
    handler = _handler([_done(), {"status": progress.WAITING_CONFIRMATION,
                                  "confirmation": {"id": "c1"}}, _done()])
    report = runner.run(flow, handler=handler)
    assert len(handler.calls) == 2
    assert report["outcome"] == runner.WAITING


def test_stop_between_steps_ends_the_flow():
    from app.agent import cancellation

    flow = _flow("第一件事", "第二件事")
    calls = []

    def handler(instruction, conversation_id, **kw):
        calls.append(instruction)
        cancellation.request_cancel("owner-1")   # 停 said while step 1 was running
        return _done()

    report = runner.run(flow, handler=handler, owner_conversation_id="owner-1")
    # A stop is one issued DURING this run. A stale 「cancelled」 left on the owner's
    # conversation by an earlier task used to stop a new flow before step 1.
    assert calls == ["第一件事"], "a stop means no later step runs"
    assert report["outcome"] == runner.CANCELLED


def test_a_raising_step_does_not_take_the_app_down():
    flow = _flow("第一件事", "第二件事")

    def handler(instruction, conversation_id, **kw):
        raise RuntimeError("boom")

    report = runner.run(flow, handler=handler)
    assert report["outcome"] == runner.FAILED
    assert "boom" in report["stopped_at"]["error"]


def test_running_is_recorded_but_never_as_a_success_it_did_not_have():
    flow = store.save(name="記帳流程", steps=["第一件事", "第二件事"])
    runner.run(flow, handler=_handler([_done(), {"status": progress.FAILED}]))
    saved = store.find("記帳流程")
    assert saved["run_count"] == 1
    assert saved["last_outcome"] == runner.STOPPED


# --------------------------------------------------------------------------- the skill

def test_the_skill_answers_teach_run_list_and_delete():
    from app.agent.skills import flow_command

    made = flow_command.run("教你一個流程叫月結，第一步算這個月成交，第二步做成表格", "c1")
    assert "月結" in made["friendly_message"] and made["meta"]["reason"] == "flow_saved"

    listed = flow_command.run("我有哪些流程", "c1")
    assert "月結" in listed["friendly_message"]

    missing = flow_command.run("跑我的不存在流程", "c1")
    assert missing["meta"]["reason"] == "flow_not_found"

    gone = flow_command.run("月結流程不要了", "c1")
    assert gone["meta"]["reason"] == "flow_deleted"
    assert store.find("月結") is None


def test_a_partly_done_flow_is_never_reported_as_finished(monkeypatch):
    from app.agent.skills import flow_command

    store.save(name="半套", steps=["第一件事", "第二件事"])
    monkeypatch.setattr(runner, "run", lambda flow, **kw: {
        "flow": "半套", "outcome": runner.STOPPED, "total_steps": 2,
        "completed_steps": [{"index": 1, "instruction": "第一件事", "summary": "好了"}],
        "stopped_at": {"index": 2, "instruction": "第二件事", "summary": "打不開"},
    })
    env = flow_command.run("跑半套流程", "c1")
    assert env["status"] == progress.PARTIAL
    assert "沒有往下做" in env["friendly_message"]
    assert "跑完" not in env["friendly_message"]


def test_a_flow_is_a_straight_line_by_design():
    """A branch or a loop here would be the plan runner the project forbids.

    Checked on the parse tree rather than the text, so a docstring mentioning a
    loop does not fail it and a real one cannot hide in a comment.
    """
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(runner.run))
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.While)], "no while loop"
    loops = [n for n in ast.walk(tree) if isinstance(n, ast.For)]
    assert len(loops) == 1, "the steps are walked exactly once, in order"
    assert not [n for n in ast.walk(tree) if isinstance(n, (ast.Continue,))], (
        "skipping a step and carrying on is how a flow reports work it did not do")


def test_the_skill_is_registered_and_reachable():
    from app.agent.skills import registry as skill_registry

    skill_registry.ensure_loaded()
    assert skill_registry.get("flow_command") is not None
    assert skill_registry.get_executor("run_flow_command") is not None


@pytest.mark.parametrize("message, owner", [
    ("教你一個流程叫週報，第一步讀檔，第二步做表", "flow_command"),
    ("我教你一個流程叫早安，先看天氣，再念給我聽", "flow_command"),
    ("教你一個技能叫早報，內容是列今天財經五則", "teach_skill"),
    ("每天九點提醒我吃藥", "routine_reminder"),
])
def test_exactly_one_skill_claims_each_of_these(message, owner):
    """Overlapping preconditions are settled at the precondition layer, so the
    router never has to break a tie."""
    from app.agent.skills import registry as skill_registry

    skill_registry.ensure_loaded()
    eligible = [s.name for s in skill_registry.eligible_skills(message, {"conversation_id": "c1"})]
    assert eligible == [owner]


def test_a_folder_whose_name_contains_the_word_flow_is_not_a_flow_command():
    """A real run caught this. The step 「在流程測試區建一個 today.txt」 names a
    workspace whose name contains 「流程」; the loose pattern read 「在」 as a flow name,
    so a step of a running flow was answered by the flow skill instead of being
    carried out. A run needs a run verb, or the message must be the name alone."""
    for message in ("在流程測試區建一個 today.txt 寫「今天開工」",
                    "把流程測試區的檔案整理一下",
                    "流程測試區"):
        assert not flow_intent.names_a_flow(message), message


def test_a_verb_is_not_a_flow_name():
    assert flow_intent.classify("跑流程")["reason"] == "missing_name"


def test_a_step_of_a_running_flow_is_never_another_flow_command():
    """Otherwise a flow can call itself, and a straight line cannot bound recursion."""
    from app.agent.skills import flow_command

    inside = runner.FLOW_CONVERSATION_PREFIX + "abc123"
    assert flow_command.run("跑我的週報流程", inside) is None
    assert not flow_command._eligible("跑我的週報流程",
                                      {"conversation_id": inside})
    assert flow_command._eligible("跑我的週報流程",
                                  {"conversation_id": "owner-1"})
