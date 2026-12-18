"""Real-machine multi-tab integration test for the BUNDLED worker.

The bundled (isolated) worker used to hold a single page (navigate = replace), so a task
could never keep one page while opening another. These tools add real tabs via
context.new_page(): open_new_tab / list_tabs / switch_tab. Drives them through the
registry/executor and records the manifest so the three tools are exposed to the LLM.
Skips if Chromium is missing.
"""

from pathlib import Path

import pytest

from app.agent import executor
from app.browser import runtime_router
from app.browser import service
from app.tools import manifest

pytestmark = pytest.mark.skipif(not service.installed(), reason="Playwright not installed")

PAGE1 = (Path(__file__).resolve().parents[1] / "fixtures" / "test_page.html").as_uri()
PAGE2 = (Path(__file__).resolve().parents[1] / "fixtures" / "social_feed.html").as_uri()


@pytest.fixture(scope="module", autouse=True)
def _browser():
    warm = service.execute("warm", timeout=30)
    if not warm.get("success"):
        pytest.skip(f"Chromium not available: {warm.get('error_type')}")
    # Pin the runtime to the bundled worker for the whole module (a saved browser_runtime
    # setting otherwise overrides the env and routes these to the normal-browser path).
    token = runtime_router.set_mode_override(runtime_router.ISOLATED)
    yield
    runtime_router.reset_mode_override(token)
    service.shutdown()


def _run(name, args=None):
    return executor.run_tool(name, args or {}, confirmed=False)


def test_open_new_tab_list_switch_and_write_manifest():
    # tab 0: the first fixture
    nav = _run("browser_navigate", {"url": PAGE1})
    assert nav.success, f"navigate: {nav.error_type} / {nav.summary}"

    # open a SECOND tab — the first page must NOT be replaced
    opened = _run("browser_open_new_tab", {"url": PAGE2})
    assert opened.success and opened.verified, f"open_new_tab: {opened.error_type} / {opened.summary}"
    assert opened.data.get("tab_count", 0) >= 2, opened.data
    assert "social_feed" in (opened.data.get("actual_url") or ""), opened.data

    # list tabs — both pages coexist; exactly one is active (the new one)
    listed = _run("browser_list_tabs")
    assert listed.success and listed.verified, f"list_tabs: {listed.error_type} / {listed.summary}"
    tabs = listed.data.get("tabs") or []
    assert len(tabs) >= 2, tabs
    urls = " ".join(t.get("url", "") for t in tabs)
    assert "test_page" in urls and "social_feed" in urls, urls
    assert sum(1 for t in tabs if t.get("active")) == 1, tabs

    # switch back to the first tab by domain — later ops would act on it
    switched = _run("browser_switch_tab", {"domain": "test_page"})
    assert switched.success and switched.verified, f"switch_tab: {switched.error_type} / {switched.summary}"
    assert "test_page" in (switched.data.get("switched_to") or ""), switched.data

    # switch by index too (0 = first tab)
    by_index = _run("browser_switch_tab", {"index": 0})
    assert by_index.success, f"switch by index: {by_index.error_type}"

    manifest.record([
        {"tool_name": "browser_open_new_tab",
         "test_name": "test_open_new_tab_list_switch_and_write_manifest", "passed": True},
        {"tool_name": "browser_list_tabs",
         "test_name": "test_open_new_tab_list_switch_and_write_manifest", "passed": True},
        {"tool_name": "browser_switch_tab",
         "test_name": "test_open_new_tab_list_switch_and_write_manifest", "passed": True},
    ])


def test_switch_tab_missing_target_is_honest():
    _run("browser_navigate", {"url": PAGE1})
    r = _run("browser_switch_tab", {"domain": "no-such-domain-xyz.example"})
    assert not r.success and r.error_type in ("switch_failed", "tab_not_found"), r.error_type
