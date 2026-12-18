from __future__ import annotations

import json


def _formal_identity() -> dict:
    return {
        "release_version": "0.1.16",
        "git_commit": "a" * 40,
        "quality_session_id": "marketplace-test-session",
        "generated_at": "2026-08-12T00:00:00+00:00",
    }


def test_skill_marketplace_status_ready_from_reports(monkeypatch, tmp_path):
    from app.runtime import skill_marketplace_status as sms

    monkeypatch.setattr(
        "app.runtime.quality_session.event_identity",
        lambda create=False: {key: value for key, value in _formal_identity().items() if key != "generated_at"},
    )

    (tmp_path / "skill-marketplace-preflight.json").write_text(json.dumps({
        "passed": True,
        "checks": {
            "upload_ok": True,
            "queue_retry_uploads": True,
            "market_zip_install_ok": True,
            "user_taught_preview_mentions_marketplace": True,
            "user_taught_confirm_installs": True,
            "user_taught_auto_upload_queued_when_logged_out": True,
        },
        "market": {"list_count": 1},
        "user_taught_auto_upload": {"queued_when_logged_out": 1},
    }), encoding="utf-8")
    (tmp_path / "skill-marketplace-live-smoke-current.json").write_text(json.dumps({
        **_formal_identity(),
        "ok": True,
        "cross_user_verified": True,
        "site": "https://twfzai.com",
        "read_only": {"api_ok": True, "download_install_verified": True, "skill_count": 1},
        "publish_test_skill": {"ok": True, "cross_user_verified": True},
        "marketplace_evidence": {
            "visible_public_skill_count": 1,
            "installable_public_skill_count": 1,
            "failed_public_skill_count": 0,
            "read_only_download_install_verified": True,
            "publish_test_skill_verified": True,
            "cleanup_verified": True,
            "cross_user_learning_verified": True,
        },
    }), encoding="utf-8")
    monkeypatch.setattr("app.agent.skill_share.queued_upload_status", lambda: {
        "ok": True,
        "queued": 0,
        "reasons": [],
        "privacy": "counts_and_reason_codes_only_no_token_no_skill_content",
    })

    status = sms.summary(reports_dir=tmp_path)

    assert status["ready"] is True
    assert status["blockers"] == []
    assert status["queue"]["queued"] == 0
    assert status["preflight"]["market_zip_install_ok"] is True
    assert status["live"]["cross_user_verified"] is True
    assert "no_tokens" in status["privacy"]


def test_skill_marketplace_status_flags_queue_and_live_gap(monkeypatch, tmp_path):
    from app.runtime import skill_marketplace_status as sms

    (tmp_path / "skill-marketplace-preflight.json").write_text(json.dumps({
        "passed": True,
        "checks": {"upload_ok": True, "queue_retry_uploads": True, "market_zip_install_ok": True},
    }), encoding="utf-8")
    (tmp_path / "skill-marketplace-live-smoke-current.json").write_text(json.dumps({
        "ok": False,
        "cross_user_verified": False,
        "read_only": {"api_ok": True, "download_install_verified": False, "skill_count": 0},
    }), encoding="utf-8")
    monkeypatch.setattr("app.agent.skill_share.queued_upload_status", lambda: {
        "ok": True,
        "queued": 2,
        "reasons": ["upload_unreachable:TimeoutError"],
        "privacy": "counts_and_reason_codes_only_no_token_no_skill_content",
    })

    status = sms.summary(reports_dir=tmp_path)

    assert status["ready"] is False
    assert "skill_upload_queue_pending" in status["blockers"]
    assert "live_cross_user_marketplace_not_verified" in status["blockers"]
    assert status["queue"]["reasons"] == ["upload_unreachable:TimeoutError"]


def test_runtime_skill_marketplace_status_endpoint(monkeypatch):
    from app.api import runtime

    monkeypatch.setattr("app.runtime.skill_marketplace_status.summary",
                        lambda: {"ready": True, "queue": {"queued": 0}})

    out = runtime.runtime_skill_marketplace_status()

    assert out == {"ok": True, "skill_marketplace_status": {"ready": True, "queue": {"queued": 0}}}


def test_skill_marketplace_status_intent_answers_without_llm(monkeypatch):
    from app.agent import router

    monkeypatch.setattr("app.runtime.skill_marketplace_status.summary", lambda: {
        "ready": True,
        "blockers": [],
        "queue": {"queued": 0},
        "preflight": {"passed": True},
        "live": {"cross_user_verified": True, "site": "https://twfzai.com"},
        "next_actions": ["Skill marketplace pipeline is verified."],
    })
    monkeypatch.setattr(router, "select_provider",
                        lambda: (_ for _ in ()).throw(AssertionError("provider should not be selected")))

    out = router.handle_chat("技能市集狀態", "skill-market-status-router")

    assert out["meta"]["reason"] == "skill_marketplace_status"
    assert out["meta"]["tool_loop"] is False
    assert "目前技能市集鏈路已驗證可用" in out["friendly_message"]
    assert out["context_update"]["skill_marketplace_status"]["ready"] is True
