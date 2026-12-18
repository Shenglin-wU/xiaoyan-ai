"""A skill's declared tools have to actually be available to it.

Every installed skill names what it needs — the research brief names web_search,
web_fetch and data_analyze; the web operator names the browser set — and nothing
read the field. It was validated on install and then ignored, so a skill could be
selected for a turn whose policy had already removed the tools it exists to use,
and it would have had to talk about the job instead of doing it. That is the
failure shape that has cost this product the most.

Widening only. A skill saying what it needs is a statement about itself, not
permission to reach past the turn's own limits.
"""

from __future__ import annotations

from app.agent import tool_access_policy as policy


def test_a_selected_skill_gets_the_tools_it_declares():
    message = "幫我做一份房市研究簡報"
    before = {"mode": "read_only_research", "allowed_tools": ["web_search"],
              "reason": "read_only"}
    after = policy.with_skill_tools(before, message, {"original_text": message})
    assert "web_fetch" in after["allowed_tools"]
    assert "web_search" in after["allowed_tools"], "existing tools are kept"
    assert "skill_declared_tools" in after["reason"]


def test_a_skill_cannot_reinstate_a_withheld_tool():
    """Code execution is opt-in and a skill may not opt in for the user."""
    message = "幫我做一份房市研究簡報"
    before = {"mode": "read_only_research", "allowed_tools": ["web_search"],
              "denied_tools": ["run_python"], "reason": "read_only"}
    after = policy.with_skill_tools(before, message, {"original_text": message})
    assert "run_python" not in after["allowed_tools"]


def test_an_unrestricted_turn_is_left_alone():
    before = {"mode": "unrestricted", "allowed_tools": None, "reason": "general"}
    assert policy.with_skill_tools(before, "幫我做一份簡報", {})["allowed_tools"] is None


def test_a_turn_with_no_matching_skill_is_unchanged():
    before = {"mode": "read_only_research", "allowed_tools": ["web_search"],
              "reason": "read_only"}
    after = policy.with_skill_tools(before, "早安", {"original_text": "早安"})
    assert after["allowed_tools"] == ["web_search"]


def test_the_router_applies_it():
    from pathlib import Path

    source = Path("app/agent/router.py").read_text(encoding="utf-8")
    assert "tool_access_policy.with_skill_tools(" in source
