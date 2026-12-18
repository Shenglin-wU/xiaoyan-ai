"""Single-owner registry for user intents.

Owners name the existing execution boundary.  They are not handlers and do not
create another router.
"""

from __future__ import annotations

from app.agent.task_complexity import TaskComplexity


ROUTE_OWNERSHIP_MATRIX = (
    ("greeting", TaskComplexity.L0.value, "local_conversation"),
    ("hearing_check", TaskComplexity.L0.value, "local_conversation"),
    ("capability_inquiry", TaskComplexity.L0.value, "local_conversation"),
    ("vague_request", TaskComplexity.L0.value, "local_conversation"),
    ("interrupt", TaskComplexity.L1.value, "interrupt_controller"),
    ("time", TaskComplexity.L1.value, "direct_local_tasks"),
    ("weather", TaskComplexity.L1.value, "weather_direct"),
    ("screenshot", TaskComplexity.L1.value, "direct_local_tasks"),
    ("local_file_search", TaskComplexity.L1.value, "direct_local_tasks"),
    ("open_app", TaskComplexity.L1.value, "direct_local_tasks"),
    ("play_media", TaskComplexity.L1.value, "direct_local_tasks"),
    ("youtube_play", TaskComplexity.L1.value, "youtube_play_skill"),
    ("open_result", TaskComplexity.L1.value, "direct_local_tasks"),
    ("file_browse", TaskComplexity.L1.value, "file_browse_skill"),
    ("calculation", TaskComplexity.L1.value, "calculate_skill"),
    ("media_control", TaskComplexity.L1.value, "media_control"),
    ("standby", TaskComplexity.L1.value, "standby_intent"),
    ("browser_window_mode", TaskComplexity.L1.value, "browser_window_control"),
    ("product_version_inquiry", TaskComplexity.L1.value, "product_control"),
    ("product_update", TaskComplexity.L1.value, "product_control"),
    ("release_status_inquiry", TaskComplexity.L1.value, "product_control"),
    ("attached_material", TaskComplexity.L2.value, "agent_loop"),
    ("save_result", TaskComplexity.L2.value, "agent_loop"),
    ("organize", TaskComplexity.L2.value, "agent_loop"),
    ("make_table", TaskComplexity.L2.value, "agent_loop"),
    ("read_document", TaskComplexity.L2.value, "agent_loop"),
    ("creative_generation", TaskComplexity.L2.value, "agent_loop"),
    ("image_generation", TaskComplexity.L2.value, "image_asset_skill"),
    ("style_learning", TaskComplexity.L2.value, "style_learning_skill"),
    ("social_draft", TaskComplexity.L2.value, "social_draft_controller"),
    ("chat_or_unknown", TaskComplexity.L2.value, "agent_loop"),
    ("research", TaskComplexity.L3.value, "agent_loop"),
    ("decision_support", TaskComplexity.L3.value, "agent_loop"),
    ("financial_guidance", TaskComplexity.L3.value, "agent_loop"),
    ("read_webpage", TaskComplexity.L3.value, "read_webpage_skill"),
    ("news_list", TaskComplexity.L3.value, "news_controller"),
    ("publish_content", TaskComplexity.L4.value, "agent_loop"),
    ("fill_editor", TaskComplexity.L4.value, "agent_loop"),
    ("social_post", TaskComplexity.L4.value, "agent_loop"),
    ("delete_files", TaskComplexity.L4.value, "agent_loop"),
    ("line_send", TaskComplexity.L4.value, "line_confirmation_controller"),
)


def as_dict() -> dict[str, dict[str, str]]:
    return {intent: {"complexity": level, "owner": owner}
            for intent, level, owner in ROUTE_OWNERSHIP_MATRIX}


def validate() -> list[str]:
    seen: set[str] = set()
    errors: list[str] = []
    for intent, level, owner in ROUTE_OWNERSHIP_MATRIX:
        if intent in seen:
            errors.append(f"duplicate route owner: {intent}")
        seen.add(intent)
        if not level or not owner:
            errors.append(f"incomplete route owner: {intent}")
    return errors
