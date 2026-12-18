from app.context import browser_habits as bh
from app.context import computer_environment as ce


def test_environment_snapshot_privacy_boundary(monkeypatch):
    monkeypatch.setattr(ce, "active_window_snapshot", lambda: {"available": True})
    monkeypatch.setattr(ce, "browser_snapshot", lambda include_tabs=True: {
        "available": True,
        "tabs_available": True,
        "tab_count": 1,
        "tabs": [{"title": "Example", "domain": "example.com"}],
        "domains": ["example.com"],
    })
    monkeypatch.setattr(ce, "installed_apps_snapshot", lambda **kw: {
        "available": True,
        "count": 2,
        "returned": 2,
        "apps": [
            {"name": "Google Chrome", "category": "browser", "source": "start_menu"},
            {"name": "Microsoft Excel", "category": "office", "source": "start_menu"},
        ],
        "categories": {"browser": 1, "office": 1},
    })

    snap = ce.snapshot()
    assert snap["privacy"] == {
        "reads_file_contents": False,
        "reads_browser_history": False,
        "reads_passwords_or_cookies": False,
    }
    assert snap["installed_apps"]["apps"][0]["category"] == "browser"
    assert "path" not in snap["installed_apps"]["apps"][0]
    assert snap["browser"]["domains"] == ["example.com"]
    assert any(t["name"] == "web_search" for t in snap["web_tools"])


def test_tool_recommendation_prioritizes_task_type():
    assert ce.tool_recommendations("幫我整理成 PDF")[0]["task"] == "document_output"
    assert ce.tool_recommendations("打開 Excel")[0]["task"] == "open_or_control_local_app"
    assert ce.tool_recommendations("查桃園楊梅房價")[0]["task"] == "taiwan_local_query"
    assert ce.tool_recommendations("切到 Facebook 分頁")[0]["task"] == "logged_in_website_work"
    assert ce.tool_recommendations("用 ChatGPT 幫我產生簡報")[0]["task"] == "ai_web_tool_operation"
