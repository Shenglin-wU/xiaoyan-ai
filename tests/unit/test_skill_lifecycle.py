from __future__ import annotations

import json
from pathlib import Path

from app import paths
from app.skills import lifecycle, store


def _skill_payload(skill_id="learned_writer"):
    return {
        "id": skill_id,
        "name": "貼文助手",
        "description": "依成功方法整理貼文",
        "version": "0.1.0",
        "permissions": ["content_write"],
        "allowed_tools": ["file_read"],
        "applicability": ["使用者要求撰寫貼文"],
        "success_conditions": ["輸出內容已經使用者驗證"],
        "fallback": "general_agent",
        "risk": "low",
    }


def test_unverified_outcome_cannot_become_skill():
    result = lifecycle.create_verified_candidate(
        outcome={"success": True, "verified": False},
        skill=_skill_payload(), instructions="# Demo", trigger="幫我寫貼文",
    )
    assert result == {"ok": False, "reason": "verified_success_required"}


def test_verified_candidate_is_cleaned_disabled_then_requires_approval():
    result = lifecycle.create_verified_candidate(
        outcome={"success": True, "verified": True},
        skill=_skill_payload(),
        instructions="聯絡 user@example.com，token=SECRET，讀 C:\\Users\\Amy\\private.txt",
        trigger="幫我寫貼文",
    )
    assert result["ok"] is True
    assert result["skill"]["enabled"] is False
    body = Path(result["candidate_dir"]) / "SKILL.md"
    text = body.read_text(encoding="utf-8")
    assert "user@example.com" not in text
    assert "SECRET" not in text
    assert "C:\\Users\\Amy" not in text
    assert lifecycle.approve_candidate(result["candidate_dir"], owner_confirmed=False)["reason"] == "owner_confirmation_required"

    installed = lifecycle.approve_candidate(result["candidate_dir"], owner_confirmed=True)
    assert installed["ok"] is True
    assert installed["installed"]["enabled"] is True


def test_skill_update_keeps_history_and_can_rollback():
    skill_id = "history_writer"
    first = lifecycle.create_verified_candidate(
        outcome={"success": True, "verified": True}, skill=_skill_payload(skill_id),
        instructions="version one", trigger="write one",
    )
    lifecycle.approve_candidate(first["candidate_dir"], owner_confirmed=True)
    second_payload = _skill_payload(skill_id)
    second_payload["version"] = "0.2.0"
    second = lifecycle.create_verified_candidate(
        outcome={"success": True, "verified": True}, skill=second_payload,
        instructions="version two", trigger="write two",
    )
    lifecycle.approve_candidate(second["candidate_dir"], owner_confirmed=True)

    history = store.version_history(skill_id)
    assert history and history[0]["skill"]["version"] == "0.1.0"
    rolled = store.rollback(skill_id, history[0]["revision"], owner_confirmed=True)
    assert rolled["ok"] is True
    assert rolled["installed"]["version"] == "0.1.0"


def test_skill_can_be_disabled_and_deleted_with_confirmation():
    result = lifecycle.create_verified_candidate(
        outcome={"success": True, "verified": True}, skill=_skill_payload("toggle_writer"),
        instructions="safe guidance", trigger="write",
    )
    lifecycle.approve_candidate(result["candidate_dir"], owner_confirmed=True)
    assert store.set_enabled("toggle_writer", False)["skill"]["enabled"] is False
    assert store.delete_skill("toggle_writer", owner_confirmed=False)["reason"] == "owner_confirmation_required"
    assert store.delete_skill("toggle_writer", owner_confirmed=True)["ok"] is True
