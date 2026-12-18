from app.agent import router
from app.agent.providers.claude import ClaudeAgentProvider
from app.agent.providers.gemini import GeminiAgentProvider
from app.agent.providers.openai_compat import OpenAIAgentProvider


def test_provider_read_timeouts_cannot_hold_a_task_for_minutes():
    assert ClaudeAgentProvider.TIMEOUT <= 30
    assert OpenAIAgentProvider.TIMEOUT <= 30
    assert GeminiAgentProvider.TIMEOUT <= 30


def test_provider_failover_is_forbidden_after_any_tool_execution():
    assert router._safe_to_failover({"steps": [], "metrics": {"tool_calls": 0}}) is True
    assert router._safe_to_failover({
        "steps": [{"tool": "browser_navigate", "success": False}],
        "metrics": {"tool_calls": 1},
    }) is False
