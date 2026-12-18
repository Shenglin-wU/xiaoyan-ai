from app.agent import (
    channel_selector,
    execution_strategy,
    loop,
    strategy_planner,
    tool_access_policy,
    understanding,
)
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider


def _advice_understanding():
    return understanding.understand(
        "我是仲介業務，想免費推廣物件，FB 有做了，還有哪些人流多、觸及率高的平台？",
        {},
    )


def test_decision_support_exposes_only_read_only_research_tools():
    policy = tool_access_policy.decide(_advice_understanding())
    schemas = [
        {"name": "web_search"},
        {"name": "web_fetch"},
        {"name": "data_analyze"},
        {"name": "browser_navigate"},
        {"name": "desktop_open_app"},
        {"name": "file_write"},
    ]

    filtered = tool_access_policy.filter_schemas(schemas, policy)

    assert policy["mode"] == "read_only_research"
    assert [item["name"] for item in filtered] == [
        "web_search",
        "web_fetch",
        "data_analyze",
    ]


def test_explicit_computer_operation_keeps_general_tool_access():
    u = understanding.understand("幫我打開 Chrome", {})
    policy = tool_access_policy.decide(u)
    schemas = [{"name": "web_search"}, {"name": "desktop_open_app"}]

    assert policy["mode"] == "unrestricted"
    assert tool_access_policy.filter_schemas(schemas, policy) == schemas


def test_financial_guidance_is_read_only_across_tools_and_strategy():
    u = understanding.understand("現在適合買台積電嗎？", {})
    policy = tool_access_policy.decide(u)
    plan = strategy_planner.plan(u)

    assert u["intent"] == "financial_guidance"
    assert policy["mode"] == "read_only_research"
    assert set(policy["allowed_tools"]) == {
        "web_search",
        "web_fetch",
        "data_analyze",
    }
    assert strategy_planner.BROWSER_FORM not in plan["channel_ladder"]
    assert strategy_planner.DESKTOP_UI not in plan["channel_ladder"]
    assert strategy_planner.VISION not in plan["channel_ladder"]
    assert strategy_planner.COORDINATES not in plan["channel_ladder"]


def test_pure_conversation_exposes_no_tools_or_operation_fallbacks():
    u = understanding.understand("有聽到我說話嗎？", {})
    resolution = {
        "target_type": "pure_chat",
        "task_type": "general",
        "action_stage": "pure_chat",
    }
    u["execution_strategy"] = execution_strategy.decide(resolution, understanding=u)

    policy = tool_access_policy.decide(u)
    plan = strategy_planner.plan(u)

    assert policy["mode"] == "conversation_only"
    assert policy["allowed_tools"] == []
    assert tool_access_policy.filter_schemas(
        [{"name": "web_search"}, {"name": "browser_navigate"}],
        policy,
    ) == []
    assert plan["channel_ladder"] == [strategy_planner.CONVERSATION]


def test_platform_mentioned_as_context_does_not_force_browser_operation():
    u = _advice_understanding()
    resolution = {
        "target_type": "web_app",
        "platform": "facebook",
        "task_type": "social_post",
        "action_stage": "web_query",
        "target_url": "https://www.facebook.com/",
    }

    strategy = execution_strategy.decide(resolution, understanding=u)
    channels = channel_selector.select(u)

    assert strategy["web_first"] is False
    assert strategy["strategy"] == execution_strategy.DATA_SOURCE_FIRST
    assert strategy["reason"] == "read_only_reasoning_before_operation"
    assert channels["primary"] == channel_selector.OFFICIAL_API
    assert all(
        item["channel"] not in {
            channel_selector.BROWSER_DOM,
            channel_selector.DESKTOP_UIA,
        }
        for item in channels["ranked"]
    )
    plan = strategy_planner.plan(u)
    assert strategy_planner.BROWSER_FORM not in plan["channel_ladder"]
    assert strategy_planner.DESKTOP_UI not in plan["channel_ladder"]


def test_loop_blocks_hallucinated_browser_action_for_advice(monkeypatch):
    provider = ScriptedProvider([
        ProviderResponse(
            tool_calls=[ToolCall("browser_navigate", {"url": "https://example.com"}, "bad")]
        ),
        ProviderResponse(text="建議優先經營 Instagram、Threads 與 Google 商家檔案。"),
    ])
    executed = []

    def fail_if_executed(name, arguments, **kwargs):
        executed.append((name, arguments))
        raise AssertionError("excluded tool must not execute")

    monkeypatch.setattr(loop.executor, "run_tool", fail_if_executed)
    policy = tool_access_policy.decide(_advice_understanding())

    result = loop.run_tool_loop(
        provider,
        "還有哪些免費推廣管道？",
        conversation_id="read-only-advice",
        task_profile={"tool_access_policy": policy, "task_type": "general"},
    )

    assert result["status"] == "已完成"
    assert executed == []
    assert any(
        step["tool"] == "browser_navigate"
        and step.get("error_type") == "tool_not_available_this_turn"
        for step in result["steps"]
    )
    assert result["context_update"]["tool_access_policy"]["mode"] == "read_only_research"


def test_deliverable_task_keeps_its_tools_despite_pure_chat_fallthrough():
    """`pure_chat` is target_resolver's fall-through, not evidence of chatting.

    Live on 0.1.17 this stripped all 75 tools from 「算完把結果做成一個 Excel 檔」.
    The model still had a system prompt saying it operates this computer, so it
    returned MALFORMED_FUNCTION_CALL with empty text and the user was told
    「這次的回應被截斷了」 — for a task the agent can actually do.
    """
    u = understanding.understand(
        "幫我算這五筆成交價的平均和中位數：120萬、340萬、55萬、780萬、210萬，"
        "算完把結果做成一個 Excel 檔",
        {},
    )
    u["execution_strategy"] = execution_strategy.decide(
        {"target_type": "pure_chat", "task_type": "general",
         "action_stage": "pure_chat"},
        understanding=u,
    )

    policy = tool_access_policy.decide(u)

    assert policy["mode"] == "unrestricted"
    assert policy["allowed_tools"] is None
    assert tool_access_policy.filter_schemas(
        [{"name": "data_analyze"}, {"name": "create_spreadsheet"}], policy,
    ) == [{"name": "data_analyze"}, {"name": "create_spreadsheet"}]


def test_unnamed_intent_still_keeps_tools_when_the_classifier_saw_a_deliverable():
    """understanding falls back to `chat_or_unknown`; that is not evidence either.

    「幫我算 …，算完把結果做成一個 Excel 檔」 was understood as chat_or_unknown while
    task_complexity had positively called it a bounded deliverable. Reading only
    the understanding stripped every tool and the reply was a truncation notice.
    """
    from app.agent import task_semantics

    u = understanding.understand(
        "幫我算 120、340、55、780、210 的平均和中位數，算完把結果做成一個 Excel 檔", {})
    u["execution_strategy"] = execution_strategy.decide(
        {"target_type": "pure_chat", "task_type": "general",
         "action_stage": "pure_chat"},
        understanding=u,
    )

    assert task_semantics.names_real_work(u) is True
    assert tool_access_policy.decide(u)["mode"] == "unrestricted"


def test_plain_conversation_is_still_tool_free():
    u = understanding.understand("早安", {})
    u["execution_strategy"] = execution_strategy.decide(
        {"target_type": "pure_chat", "task_type": "general",
         "action_stage": "pure_chat"},
        understanding=u,
    )

    assert tool_access_policy.decide(u)["allowed_tools"] == []
