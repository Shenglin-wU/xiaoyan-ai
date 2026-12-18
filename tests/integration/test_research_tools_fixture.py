"""Blocking, deterministic executor evidence for read-only research tools."""

from __future__ import annotations

from app.agent import executor
from app.browser import web_read
from app.research import web_search as search_backend
from app.tools import manifest


def test_research_tools_use_fixed_transport_fixture(monkeypatch):
    monkeypatch.setattr(search_backend, "search", lambda *args, **kwargs: {
        "ok": True,
        "count": 1,
        "results": [{
            "title": "Taiwan housing fixture",
            "url": "https://fixture.invalid/housing",
            "snippet": "Deterministic integration evidence.",
        }],
    })
    monkeypatch.setattr(web_read, "read", lambda *args, **kwargs: {
        "ok": True,
        "title": "Taiwan housing fixture",
        "final_url": "https://fixture.invalid/housing",
        "text": "Deterministic local transport content for integration verification.",
        "truncated": False,
    })

    searched = executor.run_tool(
        "web_search", {"query": "Taiwan housing"}, confirmed=False
    )
    fetched = executor.run_tool(
        "web_fetch", {"url": "https://fixture.invalid/housing"}, confirmed=False
    )

    assert searched.success and searched.executed and searched.verified, searched
    assert fetched.success and fetched.executed and fetched.verified, fetched
    assert fetched.data["content_is_untrusted_data"] is True
    manifest.record([
        {
            "tool_name": "web_search",
            "test_name": "test_research_tools_use_fixed_transport_fixture",
            "passed": True,
        },
        {
            "tool_name": "web_fetch",
            "test_name": "test_research_tools_use_fixed_transport_fixture",
            "passed": True,
        },
    ])
