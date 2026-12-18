"""通用 Agent 核心 §三 (整合層): a pending social_post action ("OK 再發") may only be
resumed by a same-family task — never by a media/query task."""

from __future__ import annotations

from app.agent import task_isolation as ti
from app.agent import tool_permission_matrix as tpm


def test_social_pending_not_resumed_by_media():
    assert ti.can_resume_pending("social_post", "social_post") is True
    assert ti.can_resume_pending("social_post", "play_media") is False
    assert ti.can_resume_pending("social_post", "real_price_query") is False


def test_real_price_forbids_media_tools():
    assert tpm.is_allowed("real_price_query", "media_entry_play") is False


def test_web_query_forbids_publish():
    assert tpm.is_allowed("web_query", "browser_commit_action") is False
