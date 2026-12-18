"""A skill that declares it needs the desktop, and cannot be given a desktop tool.

Bundled skills hand-write allowed_tools. A skill generated from a lesson or a
demonstration had none — only permissions — and tool_access_policy.with_skill_tools
reads allowed_tools. So it could be selected for a turn and then have nothing to
act with, which is the shape that has cost this project the most: a field written
in one place and read from another that never receives it.
"""

from __future__ import annotations

import shutil

import pytest

from app import paths
from app.agent import tool_access_policy
from app.skills import catalog, store


def test_permissions_name_the_tools_they_need():
    assert "desktop_open_app" in catalog.tools_for_permissions(["desktop"])
    assert "web_search" in catalog.tools_for_permissions(["web_research"])


def test_writing_prose_is_given_no_tools():
    """The model composes text. Handing every note-taking skill a file writer
    would be granting it something it never asked for."""
    assert catalog.tools_for_permissions(["content_write"]) == []
    assert catalog.tools_for_permissions(["routine_memory"]) == []


def test_an_unknown_permission_grants_nothing():
    assert catalog.tools_for_permissions(["something_invented"]) == []


@pytest.mark.parametrize("forbidden", [
    "browser_commit_action", "run_python", "file_move_to_recycle_bin",
])
def test_no_permission_can_reach_publishing_code_or_deletion(forbidden):
    """These turn on the user's intent for that turn; a skill does not opt in
    on their behalf."""
    every = catalog.tools_for_permissions(list(catalog._PERMISSION_TOOLS))
    assert forbidden not in every


def test_a_generated_skill_widens_a_restricted_turn():
    candidate = catalog.generate_candidate(
        prompt="按這個順序做：1. 打開 Chrome 2. 打開 Excel",
        name="擴權測試", triggers=["擴權測試"])
    installed = store.install_from_local(candidate["candidate_dir"], owner_confirmed=True)
    skill_id = (installed.get("installed") or {}).get("id") or candidate["skill"]["id"]
    try:
        restricted = {"mode": "read_only_research",
                      "allowed_tools": ["web_search", "web_fetch"]}
        widened = tool_access_policy.with_skill_tools(restricted, "擴權測試", {})
        gained = set(widened["allowed_tools"]) - set(restricted["allowed_tools"])
        assert "desktop_open_app" in gained, "the skill said it opens applications"
    finally:
        shutil.rmtree(candidate["candidate_dir"], ignore_errors=True)
        shutil.rmtree(paths.SKILLS_PATH / skill_id, ignore_errors=True)
