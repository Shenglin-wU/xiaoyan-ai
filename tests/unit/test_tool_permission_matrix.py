"""The tool permission matrix blocks obvious cross-task tool drift."""

from __future__ import annotations

from app.agent import tool_permission_matrix as tpm


def test_task_type_gates_cross_domain_tools():
    assert tpm.is_allowed("social_post", "media_entry_play") is False
    assert tpm.is_allowed("media_play", "browser_commit_action") is False
    assert tpm.is_allowed("media_play", "fill_composer") is False
    assert tpm.is_allowed("play_media", "browser_commit_action") is False     # alias
    assert tpm.is_allowed("real_price_query", "media_entry_play") is False
    assert tpm.is_allowed("real_price_query", "browser_commit_action") is False
    assert tpm.is_allowed("media_play", "desktop_type_text") is False
    assert tpm.is_allowed("media_play", "desktop_set_text") is False
    assert tpm.is_allowed("media_play", "desktop_press_key") is False


def test_normal_tools_still_allowed():
    assert tpm.is_allowed("social_post", "browser_commit_action") is True
    assert tpm.is_allowed("real_price_query", "query_form_fill") is True
    assert tpm.is_allowed("real_price_query", "browser_navigate") is True
    assert tpm.is_allowed("general", "desktop_type_text") is True


def test_general_allows_everything():
    for name in ("media_play", "browser_commit_action", "fill_composer", "file_write"):
        assert tpm.is_allowed("general", name) is True


def test_capability_mapping():
    assert tpm.capability_of("media_entry_play") == tpm.MEDIA
    assert tpm.capability_of("browser_commit_action") == tpm.EXTERNAL_COMMIT
    assert tpm.capability_of("fill_composer") == tpm.COMPOSE
    assert tpm.capability_of("query_form_run") == tpm.QUERY
    assert tpm.capability_of("file_write") == tpm.FILE
    assert tpm.capability_of("browser_navigate") == tpm.BROWSER


def test_forbidden_reason_is_descriptive():
    r = tpm.forbidden_reason("social_post", "media_entry_play")
    assert "tool_not_allowed_for_task" in r and "social_post" in r and "media" in r
