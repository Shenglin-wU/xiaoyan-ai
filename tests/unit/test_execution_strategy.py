"""Execution mode policy: data-source-first by default, human operation only
when the task must manipulate a visible app/site."""

from __future__ import annotations

from app.agent import execution_strategy as es
from app.agent import mode_policy
from app.agent import target_resolver as tr


def test_draft_preview_does_not_open_site():
    r = {
        "target_type": tr.WEB_APP,
        "task_type": "social_post",
        "action_stage": tr.DRAFT_PREVIEW_ONLY,
        "target_url": "https://www.facebook.com/",
    }
    d = es.decide(r)
    assert d["strategy"] == es.DRAFT_PREVIEW
    assert d["web_first"] is False
    assert d["mode_policy"]["mode"] == mode_policy.DATA_SOURCE_FIRST


def test_plain_web_query_is_data_source_first_not_web_first():
    r = {
        "target_type": tr.WEB_APP,
        "task_type": "web_query",
        "action_stage": tr.WEB_QUERY,
        "target_url": "https://www.google.com/",
    }
    d = es.decide(r, understanding={"intent": "research"})
    assert d["strategy"] == es.DATA_SOURCE_FIRST
    assert d["web_first"] is False
    assert d["mode_policy"]["mode"] == mode_policy.DATA_SOURCE_FIRST


def test_fill_publish_and_real_price_are_human_operation():
    cases = [
        {"target_type": tr.WEB_APP, "task_type": "social_post",
         "action_stage": tr.FILL_EDITOR_ONLY, "target_url": "https://www.facebook.com/"},
        {"target_type": tr.WEB_APP, "task_type": "social_post",
         "action_stage": tr.PUBLISH_REQUEST, "target_url": "https://www.facebook.com/"},
        {"target_type": tr.WEB_APP, "task_type": "real_price_query",
         "action_stage": tr.WEB_QUERY, "target_url": "https://lvr.land.moi.gov.tw/"},
    ]
    for r in cases:
        d = es.decide(r)
        assert d["strategy"] == es.WEB_FIRST
        assert d["web_first"] is True
        assert d["mode_policy"]["mode"] == mode_policy.HUMAN_OPERATION


def test_backend_only_when_authorized_verifiable_connector():
    r = {
        "target_type": tr.WEB_APP,
        "task_type": "web_query",
        "action_stage": tr.WEB_QUERY,
        "target_url": "https://example.com/",
    }
    d = es.decide(r, connector_available=True, connector_authorized=True,
                  result_verifiable=True)
    assert d["strategy"] == es.BACKEND_API
    assert d["web_first"] is False
    assert d["mode_policy"]["mode"] == mode_policy.DATA_SOURCE_FIRST


def test_local_and_chat():
    assert es.decide({"target_type": tr.LOCAL_APP, "action_stage": tr.LOCAL_STAGE})[
        "strategy"] == es.LOCAL_APP
    assert es.decide({"target_type": tr.PURE_CHAT, "action_stage": tr.PURE_CHAT_STAGE})[
        "strategy"] == es.PURE_CHAT


def test_directive_only_for_human_operation():
    r = {"target_type": tr.WEB_APP, "task_type": "social_post",
         "action_stage": tr.PUBLISH_REQUEST, "target_url": "https://www.facebook.com/",
         "platform": "facebook"}
    assert es.directive(r, es.decide(r))
    data = {"target_type": tr.WEB_APP, "task_type": "web_query",
            "action_stage": tr.WEB_QUERY, "target_url": "https://www.google.com/"}
    assert es.directive(data, es.decide(data)) == ""

