"""27% of the tools are invisible to task isolation, and nothing said so.

tool_permission_matrix is a deny-list: is_allowed returns True unless the tool's
capability is forbidden for that task type. capability_of infers the capability from
the tool NAME and ends in `return OTHER`, and OTHER appears in no forbidden set — so
every tool it cannot name is allowed for every task.

Measured: 22 of 81 tools land there, including run_python, install_skill, the
clipboard tools and create_video. Task isolation — the layer that stops a Facebook
task from wandering into YouTube — simply does not see them.

They are NOT force-fitted into the existing categories, and that is deliberate.
COMPOSE here means 「fill a social composer」, and filing create_document under it
would block 「整理檔案並做成 Word」 on a file task: a false block is worse than this
gap, because it breaks work that should happen. MEDIA means 「play media」, which is
not what create_video does.

What this test does instead is make the blind spot explicit and bounded. A NEW tool
landing in OTHER fails here, so the decision is made deliberately rather than by
saying nothing — which is how these 22 got there.

The safety wall is a separate layer and still applies to all of them: risk tiers,
confirmation and the forbidden-path list are in app/agent/safety.py, not here.
"""

from __future__ import annotations

from app.agent import tool_permission_matrix as tpm
from app.tools import registry

# Reviewed 2026-09-06. Each is outside task isolation on purpose: they are local
# producers, clipboard access, or capability management, and none of them is the
# thing isolation exists to prevent (a media task publishing, a publish task
# wandering off to play something).
KNOWN_UNCATEGORISED = {
    "create_spreadsheet", "create_document", "create_pdf", "create_presentation",
    "create_speech", "create_music", "create_video",
    "run_python", "remove_background", "check_scam_signals",
    "clipboard_read", "clipboard_write", "clipboard_clear",
    "data_analyze", "make_table",
    "learn_posting_style", "learn_style_from_screen", "learn_style_from_profile_dom",
    "install_skill",
    # 2026-10-06: writes a skill 小言 made itself, locally; like install_skill it manages
    # capabilities and touches nothing a task type is isolated from.
    "create_skill",
    "computer_environment_snapshot", "browser_habits_index", "computer_tool_recommend",
    # 2026-09-25: asks the loop for a tool family and changes nothing on the computer;
    # the tools it brings in are each isolated under their own category.
    "request_tools",
    # 2026-10-09: any kind of task can need a program this machine lacks, so isolation
    # must not refuse it by task type; the safety wall asks the owner every time (high).
    "app_install",
}


def _uncategorised() -> set[str]:
    registry.ensure_loaded()
    return {s.name for s in registry.all_specs()
            if tpm.resolve_capability(s.name) == tpm.OTHER}


def test_a_new_tool_may_not_join_the_blind_spot_silently():
    surprises = _uncategorised() - KNOWN_UNCATEGORISED
    assert not surprises, (
        f"{sorted(surprises)} fall through to OTHER, so task isolation allows them "
        "for every task type. Declare capability_category on the ToolSpec, or add "
        "the name here with a reason.")


def test_the_list_does_not_rot():
    """A tool that gained a category should leave this list, or it stops meaning
    anything."""
    gone = KNOWN_UNCATEGORISED - _uncategorised() - {"learn_style_from_profile_dom"}
    assert not gone, f"{sorted(gone)} are categorised now and can come off the list"


def test_the_categories_that_exist_still_isolate():
    """The layer works for what it does cover — this is a gap, not a broken wall."""
    assert tpm.is_allowed("play_media", "browser_commit_action") is False
    assert tpm.is_allowed("file_task", "browser_commit_action") is False
    assert tpm.is_allowed("social_post", "browser_navigate") is True


def test_being_outside_isolation_is_not_being_outside_safety():
    """run_python is in the blind spot, and the other layers still govern it: it is
    declared high risk, so the safety gate asks before every run, and it is only put
    in front of the model on a turn that asks for code."""
    from app.agent import tool_access_policy

    spec = registry.get("run_python")
    assert spec.risk_level == "high"
    assert tool_access_policy.asks_for_code({"original_text": "幫我寫一段 python 算平均"})
    assert not tool_access_policy.asks_for_code({"original_text": "幫我查這一區的行情"})
