"""browser_close_tab on the real, normal browser.

Opens local test pages (unique titles) in the owner's browser through the one
browser runtime, then closes them by name: two pages that both match are refused as
ambiguous, each is then closed on its own, and the tab strip is read again to show
it is gone. Skipped where there is no desktop browser with a readable tab strip.
"""

from __future__ import annotations

import time
import uuid

import pytest

from app import paths
from app.agent import executor
from app.tools import manifest


def _ready() -> bool:
    try:
        from app.browser import existing_browser_executor as executor_
        from app.browser import windows_uia_bridge as bridge

        return bridge.full_tree_available() and bool(executor_.find_normal_browser_window())
    except Exception:  # noqa: BLE001
        return False


pytestmark = pytest.mark.skipif(not _ready(), reason="needs a normal desktop browser with a UIA tab strip")


def _page(marker: str) -> str:
    folder = paths.UPLOADS_PATH / "close_tab_test"
    folder.mkdir(parents=True, exist_ok=True)
    page = folder / f"{marker}.html"
    page.write_text(f"<!doctype html><meta charset=utf-8><title>{marker}</title><p>{marker}</p>",
                    encoding="utf-8")
    return page.as_uri()


def _titles() -> list[str]:
    from app.browser import runtime_router

    return [t.get("title", "") for t in runtime_router.execute("list_tabs", {}).get("tabs", [])]


def test_a_named_tab_is_closed_and_gone_and_two_matches_are_refused(monkeypatch):
    from app.browser import runtime_router

    # The owner's own browser (the test suite defaults to the isolated one).
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")

    stem = f"小言關分頁測試{uuid.uuid4().hex[:4]}"
    for n in (1, 2):
        r = runtime_router.execute("open_url_new_tab", {"url": _page(f"{stem}-{n}")})
        assert r.get("success"), r
    deadline = time.time() + 8
    while time.time() < deadline and sum(stem in t for t in _titles()) < 2:
        time.sleep(0.3)
    assert sum(stem in t for t in _titles()) == 2

    both = executor.run_tool("browser_close_tab", {"tab": stem}, confirmed=True)
    assert not both.success and both.error_type == "ambiguous_tab"
    assert sum(stem in t for t in _titles()) == 2              # nothing closed on a guess

    for n in (1, 2):
        r = executor.run_tool("browser_close_tab", {"tab": f"{stem}-{n}"}, confirmed=True)
        assert r.success and r.verified, r.error_message
    assert not any(stem in t for t in _titles())

    none = executor.run_tool("browser_close_tab", {"tab": stem}, confirmed=True)
    assert not none.success and none.error_type == "tab_not_found"

    # 「都關掉」: two tabs with the same title go one after the other.
    same = f"{stem}-same"
    url = _page(same)
    for _ in range(2):
        assert runtime_router.execute("open_url_new_tab", {"url": url}).get("success")
    deadline = time.time() + 8
    while time.time() < deadline and sum(same in t for t in _titles()) < 2:
        time.sleep(0.3)
    both_gone = executor.run_tool("browser_close_tab", {"tab": same, "all": True}, confirmed=True)
    assert both_gone.success and both_gone.data["closed_count"] == 2, both_gone.summary
    assert not any(same in t for t in _titles())
    manifest.record([{"tool_name": "browser_close_tab",
                      "test_name": "test_a_named_tab_is_closed_and_gone_and_two_matches_are_refused",
                      "passed": True}])
