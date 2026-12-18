from app.agent import executor
from app.tools import manifest


def _run(name, args=None):
    return executor.run_tool(name, args or {}, confirmed=False)


def _run_confirmed(name, args=None):
    return executor.run_tool(name, args or {}, confirmed=True)


def test_computer_environment_tools_record_manifest():
    snap = _run("computer_environment_snapshot", {
        "include_apps": True,
        "include_browser": True,
        "include_tabs": True,
        "app_limit": 40,
    })
    assert snap.success and snap.verified
    assert snap.data["privacy"]["reads_browser_history"] is False
    assert snap.data["privacy"]["reads_passwords_or_cookies"] is False
    assert "web_tools" in snap.data and snap.data["web_tools"]
    assert "task_routes" in snap.data and snap.data["task_routes"]
    if "installed_apps" in snap.data:
        assert "apps" in snap.data["installed_apps"]
        assert not any("path" in a for a in snap.data["installed_apps"]["apps"])

    rec = _run("computer_tool_recommend", {"task": "幫我整理成 PDF"})
    assert rec.success and rec.verified
    assert rec.data["recommendations"][0]["task"] == "document_output"

    manifest.record([
        {"tool_name": "computer_environment_snapshot",
         "test_name": "test_computer_environment_tools_record_manifest",
         "passed": True},
        {"tool_name": "computer_tool_recommend",
         "test_name": "test_computer_environment_tools_record_manifest",
         "passed": True},
    ])


def test_browser_habits_index_requires_confirmation_and_records_manifest():
    blocked = _run("browser_habits_index", {
        "include_bookmarks": True,
        "include_history": False,
        "include_current_tabs": True,
        "save": True,
        "max_items": 40,
    })
    assert not blocked.success and blocked.needs_confirmation

    indexed = _run_confirmed("browser_habits_index", {
        "include_bookmarks": True,
        "include_history": False,
        "include_current_tabs": True,
        "save": True,
        "max_items": 40,
    })
    assert indexed.success and indexed.verified
    assert indexed.data["privacy"]["reads_browser_history"] is False
    assert indexed.data["privacy"]["reads_cookies"] is False
    assert indexed.data["privacy"]["reads_passwords"] is False
    assert "saved_to" in indexed.data

    manifest.record([
        {"tool_name": "browser_habits_index",
         "test_name": "test_browser_habits_index_requires_confirmation_and_records_manifest",
         "passed": True},
    ])
