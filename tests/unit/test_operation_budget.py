from app.agent import operation_budget as b
from app.tools import web_fetch


def test_model_cannot_extend_web_fetch_timeout():
    assert web_fetch._map({"url": "https://example.com", "timeout": 99})["timeout"] == 8.0
    assert web_fetch._map({"url": "https://example.com", "timeout": 2})["timeout"] == 2.0
    assert "timeout" not in web_fetch._map({"url": "https://example.com", "timeout": 0})


def test_browser_operation_budgets_are_independent():
    assert b.browser_timeout_s("open_url", 40) == 10.0
    assert b.browser_timeout_s("snapshot", 40) == 8.0
    assert b.browser_timeout_s("click_visual_target", 40) == 15.0
    assert b.browser_timeout_s("press_key", 40) == 8.0


def test_timeout_classification_and_channel():
    assert b.timed_out("search_timeout")
    assert b.timed_out("custom_timeout")
    assert not b.timed_out("source_unreachable")
    assert b.tool_channel("web_fetch") == "web_fetch"
    assert b.tool_channel("browser_navigate") == "browser"
    assert b.tool_channel("desktop_open_app") == "uia"
