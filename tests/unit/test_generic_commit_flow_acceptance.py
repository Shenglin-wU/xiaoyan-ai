from __future__ import annotations

from app.agent import commit_flow as cf
from app.agent import publish_intent as pi
from app.agent import router
from app.db import database

_DRAFT = "\u7236\u89aa\u7bc0\u5feb\u6a02\uff01\u8b1d\u8b1d\u7238\u7238\u9577\u671f\u7684\u966a\u4f34\u8207\u4ed8\u51fa\uff0c\u795d\u5927\u5bb6\u7236\u89aa\u7bc0\u5feb\u6a02\u3002"


def _seed(conv, state):
    database.save_task_state(conv, {
        "draft_body": _DRAFT,
        "target_platform": "facebook",
        "pending_state": state,
    })


def test_A_draft_request_is_not_publish():
    r = pi.classify("\u6211\u60f3\u5728FB\u767c\u6587 \u5e6b\u6211\u6253\u4e00\u4efd\u7a3f \u95dc\u65bc\u53f0\u7063\u7aef\u5348\u7bc0")
    assert r["level"] == pi.DRAFT_CONTENT
    assert r["publish_authorized"] is False


def test_B_publish_command_from_draft_fills_then_commits(monkeypatch):
    conv = "t_acc2_B"
    _seed(conv, cf.DRAFT_PREVIEW)
    captured = {}
    monkeypatch.setattr("app.browser.web_task_entry.run",
                        lambda **k: {"result": "observed", "obstructions_handled": []})
    monkeypatch.setattr("app.browser.web_composer_agent.fill",
                        lambda content, **k: {"intent": "form_fill", "platform": "facebook",
                                              "result": "success", "commit_action_label": "publish",
                                              "verification_evidence": ["editable_focused",
                                                                        "paste_executed",
                                                                        "readback_text_matched"]})
    monkeypatch.setattr("app.browser.external_commit_executor.commit",
                        lambda **k: captured.update(k) or
                        {"result": "success", "clicked": True, "action_label": "publish",
                         "evidence": ["composer_dialog_closed"], "reason": ""})

    res = router.handle_chat("OK\uff0c\u5e6b\u6211\u767c\u5e03", conv)

    assert res["meta"]["reason"] == "commit_executed_verified"
    assert captured["content"] == _DRAFT
    assert captured["live_commit_authorized"] is True
    assert database.get_task_state(conv)["pending_state"] == cf.NONE


def test_C_ok_without_live_consent_is_dry_run(monkeypatch):
    conv = "t_acc2_C"
    _seed(conv, cf.COMMIT_CONFIRMATION_REQUIRED)
    called = {"commit": False}

    def _fake_commit(**k):
        called["commit"] = True
        assert k["commit_authorized"] is True
        assert k["live_commit_authorized"] is False
        return {"result": "dry_run", "dry_run": True, "action_label": "publish",
                "reason": "live_commit_not_authorized", "evidence": []}

    monkeypatch.setattr("app.browser.external_commit_executor.commit", _fake_commit)
    res = router.handle_chat("OK", conv)
    assert called["commit"] is True
    assert res["meta"]["reason"] == "commit_dry_run_needs_live_consent"


def test_Cp_live_consent_executes_and_verifies(monkeypatch):
    conv = "t_acc2_Cp"
    _seed(conv, cf.COMMIT_CONFIRMATION_REQUIRED)
    captured = {}

    def _fake_commit(**k):
        captured.update(k)
        assert k["commit_authorized"] is True
        assert k["live_commit_authorized"] is True
        return {"result": "success", "clicked": True, "action_label": "publish",
                "evidence": ["composer_dialog_closed"], "reason": ""}

    monkeypatch.setattr("app.browser.external_commit_executor.commit", _fake_commit)
    res = router.handle_chat("OK\uff0c\u6211\u540c\u610f\u6e2c\u8a66\u771f\u5be6\u767c\u5e03", conv)
    assert res["meta"]["reason"] == "commit_executed_verified"
    assert captured["content"] == _DRAFT
    assert database.get_task_state(conv)["pending_state"] == cf.NONE


def test_Cp_simple_publish_word_executes_current_verified_editor(monkeypatch):
    conv = "t_acc2_simple_publish"
    _seed(conv, cf.COMMIT_CONFIRMATION_REQUIRED)
    captured = {}

    def _fake_commit(**k):
        captured.update(k)
        assert k["commit_authorized"] is True
        assert k["live_commit_authorized"] is True
        return {"result": "success", "clicked": True, "action_label": "publish",
                "evidence": ["composer_dialog_closed"], "reason": ""}

    monkeypatch.setattr("app.browser.external_commit_executor.commit", _fake_commit)
    res = router.handle_chat("\u767c\u4f48", conv)
    assert res["meta"]["reason"] == "commit_executed_verified"
    assert captured["content"] == _DRAFT
    assert database.get_task_state(conv)["pending_state"] == cf.NONE


def test_C_needs_user_attention_when_locked(monkeypatch):
    conv = "t_acc2_attn"
    _seed(conv, cf.COMMIT_CONFIRMATION_REQUIRED)
    database.set_setting("live_commit_enabled", True)
    try:
        monkeypatch.setattr("app.browser.external_commit_executor.commit",
                            lambda **k: {"result": "needs_user_attention",
                                         "reason": "browser_locked",
                                         "action_label": "publish",
                                         "evidence": []})
        res = router.handle_chat("OK", conv)
        assert res["status"] == router.progress.NEEDS_USER_ATTENTION
    finally:
        database.set_setting("live_commit_enabled", False)


def test_D_hold_cancels_keeps_draft(monkeypatch):
    conv = "t_acc2_D"
    _seed(conv, cf.COMMIT_CONFIRMATION_REQUIRED)
    called = {"commit": False}
    monkeypatch.setattr("app.browser.external_commit_executor.commit",
                        lambda **k: called.__setitem__("commit", True) or {})
    res = router.handle_chat("\u5148\u4e0d\u8981\u767c", conv)
    assert called["commit"] is False
    assert res["meta"]["reason"] in ("commit_flow_held", "abort_publish")
    assert database.get_task_state(conv)["draft_body"] == _DRAFT
