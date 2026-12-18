from __future__ import annotations

import uuid

from app.agent import commit_flow as cf
from app.agent import router
from app.db import database

_DRAFT = "\u7aef\u5348\u7bc0\u5feb\u6a02\uff01\u795d\u5927\u5bb6\u7cbd\u9999\u6eff\u6eff\u3001\u5e73\u5b89\u9806\u5fc3\u3002 #\u7aef\u5348"


def _seed(conv: str, *, state=cf.DRAFT_PREVIEW, after_approval=False):
    ts = {"draft_body": _DRAFT, "target_platform": "facebook", "pending_state": state}
    if after_approval:
        ts["pending_after_approval_action"] = "fill_then_confirm_commit"
    database.save_task_state(conv, ts)


def _patch_successful_fill(monkeypatch, called=None, platform="facebook"):
    if called is None:
        called = {}
    # These exercise the ONLINE deterministic-composer path; inject a provider +
    # brain-reachable so they don't depend on a real keystore key (the offline suite
    # uses an empty keystore). The deterministic fill never calls the model.
    from app.agent.providers.scripted import ScriptedProvider
    monkeypatch.setattr("app.agent.router.select_provider", lambda: (ScriptedProvider([]), ""))
    monkeypatch.setattr("app.agent.router._ai_brain_reachable", lambda: True)
    monkeypatch.setattr("app.browser.web_task_entry.run",
                        lambda **k: called.__setitem__("open", True) or
                        {"result": "observed", "obstructions_handled": [],
                         "opened": True})

    def fake_fill(content, **k):
        called["fill"] = True
        called["content"] = content
        called["platform"] = k.get("platform", platform)
        return {"intent": "form_fill", "platform": platform, "result": "success",
                "commit_action_label": "publish",
                "verification_evidence": ["editable_focused",
                                          "paste_executed",
                                          "readback_text_matched"]}

    monkeypatch.setattr("app.browser.web_composer_agent.fill", fake_fill)
    return called


def _patch_successful_commit(monkeypatch, committed=None):
    if committed is None:
        committed = {}

    def fake_commit(**k):
        committed["called"] = True
        committed["live"] = k.get("live_commit_authorized")
        committed["content"] = k.get("content")
        return {"result": "success", "clicked": True, "action_label": "publish",
                "evidence": ["composer_dialog_closed"], "reason": ""}

    monkeypatch.setattr("app.browser.external_commit_executor.commit", fake_commit)
    return committed


def test_ok_with_publish_after_approval_fills_then_publishes(monkeypatch):
    conv = "t_ok_chain_" + uuid.uuid4().hex
    _seed(conv, after_approval=True)
    called = _patch_successful_fill(monkeypatch)
    committed = _patch_successful_commit(monkeypatch)

    res = router.handle_chat("OK", conv)

    assert called["open"] is True
    assert called["fill"] is True
    assert committed["called"] is True
    assert committed["live"] is True
    assert committed["content"] == _DRAFT
    ts = database.get_task_state(conv)
    assert ts["pending_state"] == cf.NONE
    assert "pending_after_approval_action" not in ts
    assert res["meta"]["reason"] == "commit_executed_verified"


def test_plain_ok_without_pending_only_confirms_draft(monkeypatch):
    conv = "t_ok_plain_" + uuid.uuid4().hex
    _seed(conv)
    called = {"open": False, "fill": False}
    monkeypatch.setattr("app.browser.web_task_entry.run",
                        lambda **k: called.__setitem__("open", True) or
                        {"result": "observed"})
    monkeypatch.setattr("app.browser.web_composer_agent.fill",
                        lambda *a, **k: called.__setitem__("fill", True) or {})

    res = router.handle_chat("OK", conv)

    assert called == {"open": False, "fill": False}
    assert database.get_task_state(conv)["pending_state"] == cf.DRAFT_APPROVED
    assert res["meta"]["reason"] == "commit_flow_draft_confirmed"


def test_fill_partial_keeps_draft_and_never_self_paste(monkeypatch):
    conv = "t_ok_partial_" + uuid.uuid4().hex
    _seed(conv, after_approval=True)
    monkeypatch.setattr("app.browser.web_task_entry.run",
                        lambda **k: {"result": "observed", "obstructions_handled": []})
    monkeypatch.setattr("app.browser.web_composer_agent.fill",
                        lambda content, **k: {"intent": "form_fill",
                                              "platform": "facebook",
                                              "result": "partial",
                                              "why_stopped": "editor_not_found"})

    res = router.handle_chat("OK", conv)

    main = (res.get("display_text", "") or "") + (res.get("friendly_message", "") or "")
    assert database.get_task_state(conv)["draft_body"] == _DRAFT
    assert "\u81ea\u5df1\u9ede" not in main
    assert "\u81ea\u5df1\u8cbc" not in main
    assert "\u5df2\u767c\u5e03" not in main


def test_fill_stops_when_target_page_not_foreground(monkeypatch):
    conv = "t_ok_wrong_foreground_" + uuid.uuid4().hex
    _seed(conv, after_approval=True)
    called = {"fill": False}
    monkeypatch.setattr("app.browser.web_task_entry.run",
                        lambda **k: {"result": "open_failed",
                                     "reason": "target_not_foreground",
                                     "current_url": "https://page.line.me/foo"})
    monkeypatch.setattr("app.browser.web_composer_agent.fill",
                        lambda *a, **k: called.__setitem__("fill", True) or {})

    res = router.handle_chat("OK", conv)

    assert called["fill"] is False
    assert database.get_task_state(conv)["pending_state"] == cf.DRAFT_APPROVED
    main = (res.get("display_text", "") or "") + (res.get("friendly_message", "") or "")
    assert "\u6c92\u6709\u8cbc\u5165\u8349\u7a3f" in main
    assert "\u6c92\u6709\u767c\u5e03" in main


def test_ok_after_safe_fill_failure_retries_deterministic_fill(monkeypatch):
    conv = "t_ok_retry_after_fail_" + uuid.uuid4().hex
    _seed(conv, state=cf.DRAFT_APPROVED)
    called = _patch_successful_fill(monkeypatch)

    res = router.handle_chat("OK", conv)

    assert called["open"] is True
    assert called["fill"] is True
    assert database.get_task_state(conv)["pending_state"] == cf.COMMIT_CONFIRMATION_REQUIRED
    assert res["meta"]["reason"] == "approved_draft_retry_fill"


def test_continue_after_safe_fill_failure_retries_deterministic_fill(monkeypatch):
    conv = "t_continue_retry_after_fail_" + uuid.uuid4().hex
    _seed(conv, state=cf.DRAFT_APPROVED)
    called = _patch_successful_fill(monkeypatch)

    res = router.handle_chat("\u7e7c\u7e8c", conv)

    assert called["open"] is True
    assert called["fill"] is True
    assert database.get_task_state(conv)["pending_state"] == cf.COMMIT_CONFIRMATION_REQUIRED
    assert res["meta"]["reason"] == "approved_draft_retry_fill"


def test_short_affirmative_recovers_lost_pending_state_and_uses_deterministic_fill(monkeypatch):
    conv = "t_lost_pending_affirmative_" + uuid.uuid4().hex
    _seed(conv, state=cf.NONE)
    called = _patch_successful_fill(monkeypatch)

    res = router.handle_chat("\u5c0d", conv)

    assert called["open"] is True
    assert called["fill"] is True
    assert database.get_task_state(conv)["pending_state"] == cf.COMMIT_CONFIRMATION_REQUIRED
    assert res["meta"]["reason"] == "recovered_draft_affirmative_fill"


def test_direct_inline_fb_fill_uses_deterministic_composer(monkeypatch):
    conv = "t_direct_inline_fb_fill_" + uuid.uuid4().hex
    called = _patch_successful_fill(monkeypatch)

    msg = ("\u628a\u9019\u7bc7\u7aef\u5348\u7bc0\u8349\u7a3f"
           "\u653e\u9032FB\u767c\u6587\u6846\uff1a"
           "\u7aef\u5348\u7bc0\u5feb\u6a02\uff01#\u7aef\u5348")
    res = router.handle_chat(msg, conv)

    assert called["open"] is True
    assert called["fill"] is True
    assert called["content"] == "\u7aef\u5348\u7bc0\u5feb\u6a02\uff01#\u7aef\u5348"
    assert database.get_task_state(conv)["pending_state"] == cf.COMMIT_CONFIRMATION_REQUIRED
    assert res["meta"]["reason"] == "direct_editor_fill"


def test_direct_inline_threads_fill_uses_same_composer_path(monkeypatch):
    conv = "t_direct_inline_threads_fill_" + uuid.uuid4().hex
    called = _patch_successful_fill(monkeypatch, platform="threads")

    msg = ("\u628a\u9019\u7bc7\u7aef\u5348\u7bc0\u8349\u7a3f"
           "\u653e\u9032\u8106\u767c\u6587\u6846\uff1a"
           "\u7aef\u5348\u7bc0\u5feb\u6a02")
    res = router.handle_chat(msg, conv)

    assert called["open"] is True
    assert called["fill"] is True
    assert called["platform"] == "threads"
    assert database.get_task_state(conv)["target_platform"] == "threads"
    assert res["meta"]["reason"] == "direct_editor_fill"


def test_continue_publish_from_approved_draft_does_not_fall_back_to_llm(monkeypatch):
    conv = "continue-publish-approved-draft"
    database.save_task_state(conv, {
        "draft_body": "台灣房市警訊頻傳，最近房地產市場值得關注。",
        "draft_topic": "房地產",
        "target_platform": "facebook",
        "pending_state": cf.DRAFT_APPROVED,
        "pending_after_approval_action": "fill_then_confirm_commit",
    })
    _patch_successful_fill(monkeypatch)
    committed = _patch_successful_commit(monkeypatch)
    monkeypatch.setattr("app.agent.loop.run_tool_loop",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("tool loop entered")))

    res = router.handle_chat("繼續發布", conv)

    assert committed["content"].startswith("台灣房市")
    assert res["meta"]["reason"] == "commit_executed_verified"
