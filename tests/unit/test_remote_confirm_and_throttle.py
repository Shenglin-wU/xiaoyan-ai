"""上線前安全:遠端(手機)不得核准高風險確認;手機登入節流防 4 碼 PIN 暴力枚舉。"""
from __future__ import annotations

from app.mobile import auth


def test_remote_cannot_approve_high_risk(monkeypatch):
    from app.agent import router

    class _Pending:
        provider_name = "gemini"; model = "m"; risk = "high"; token_hash = "t"

    monkeypatch.setattr(router.confirmation, "by_conversation", lambda cid: _Pending())
    called = {"resumed": False}
    monkeypatch.setattr(router.loop, "resume_with_confirmation",
                        lambda *a, **k: called.__setitem__("resumed", True) or {})
    # 遠端喊「確認」高風險 → 擋掉,不 resume
    env = router.handle_chat("確認", conversation_id="mobile", source="remote")
    assert env["meta"]["reason"] == "remote_high_risk_confirm_blocked"
    assert called["resumed"] is False
    assert env["confirmation"]["requires_local"] is True


def test_local_can_still_approve_high_risk(monkeypatch):
    from app.agent import router

    class _Pending:
        provider_name = "gemini"; model = "m"; risk = "high"; token_hash = "t"

    monkeypatch.setattr(router.confirmation, "by_conversation", lambda cid: _Pending())
    monkeypatch.setattr(router.confirmation, "claim", lambda h: True)
    monkeypatch.setattr(router, "_rebuild_provider", lambda *a: object())
    hit = {"resumed": False}
    monkeypatch.setattr(router, "_run_loop_safely",
                        lambda fn, cid: hit.__setitem__("resumed", True) or
                        {"status": "done", "friendly_message": "ok"})
    router.handle_chat("確認", conversation_id="orb", source="local")
    assert hit["resumed"] is True          # 本機仍可核准


def test_remote_stream_cannot_approve_high_risk(monkeypatch):
    import json
    from app.agent import router

    class _Pending:
        provider_name = "gemini"; model = "m"; risk = "high"; token_hash = "t"

    monkeypatch.setattr(router.confirmation, "by_conversation", lambda cid: _Pending())
    called = {"resumed": False}
    monkeypatch.setattr(router.loop, "resume_with_confirmation",
                        lambda *a, **k: called.__setitem__("resumed", True) or {})
    frames = list(router.handle_chat_stream(
        "確認", conversation_id="mobile-stream", source="remote"))
    payloads = [json.loads(line[6:]) for frame in frames for line in frame.splitlines()
                if line.startswith("data: ")]
    result = next(item["result"] for item in payloads if item.get("event") == "result")
    assert result["meta"]["reason"] == "remote_high_risk_confirm_blocked"
    assert result["confirmation"]["requires_local"] is True
    assert called["resumed"] is False


def test_continue_approves_pending_confirmation(monkeypatch):
    from app.agent import router

    class _Pending:
        provider_name = "gemini"; model = "m"; risk = "medium"; token_hash = "t"

    monkeypatch.setattr(router.confirmation, "by_conversation", lambda cid: _Pending())
    monkeypatch.setattr(router.confirmation, "claim", lambda h: True)
    monkeypatch.setattr(router, "_rebuild_provider", lambda *a: object())
    hit = {"resumed": False}
    monkeypatch.setattr(router, "_run_loop_safely",
                        lambda fn, cid: hit.__setitem__("resumed", True) or
                        {"status": "done", "friendly_message": "ok"})
    router.handle_chat("繼續", conversation_id="orb", source="local")
    assert hit["resumed"] is True


def test_login_throttle_locks_after_failures(monkeypatch):
    auth._reset_login_fails()
    monkeypatch.setattr(auth, "passcode_is_set", lambda: True)
    monkeypatch.setattr(auth, "verify_passcode", lambda p: False)
    monkeypatch.setattr(auth, "pairing_required", lambda: False)
    for _ in range(5):
        assert auth.login(passcode="0000")["reason"] == "wrong_passcode"
    # 第 6 次:已鎖定
    assert auth.login(passcode="0000")["reason"] == "too_many_attempts"
    auth._reset_login_fails()
