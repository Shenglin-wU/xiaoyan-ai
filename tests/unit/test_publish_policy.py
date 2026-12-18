"""Publish understanding + external action policy + completion gate + outcome
verification — the deterministic core of work-package A (offline)."""

from app.agent import completion_gate, publish_intent, understanding
from app.browser import outcome_verification as ov
from app.safety import external_action_policy as eap


# --- A1: publish task-level understanding ---
def test_research_and_publish_is_explicit():
    p = publish_intent.classify("幫我研究這個主題，整理成文章後幫我發文。")
    assert p["level"] == publish_intent.PUBLISH
    assert p["intent"] == "research_write_and_publish"
    assert "publish" in p["requested_actions"] and "verify_publication" in p["requested_actions"]
    assert p["publish_authorization"]["explicit"] is True


def test_write_only_is_not_a_publish_task():
    # 研究並寫一篇文章 — no social target (platform / 貼文 / 發文) → a general
    # research/compose task, never a social-post draft and never a publish.
    p = publish_intent.classify("幫我研究並寫一篇文章。")
    assert p["level"] == publish_intent.RESEARCH_ONLY
    assert "publish" not in p["requested_actions"]
    assert p["publish_authorization"] is None


def test_fill_only_does_not_publish():
    p = publish_intent.classify("把這篇文章放進發文框，先不要發。")
    # Fill the composer and stop before the press (2026-12-03: it was read as a cancellation,
    # so nothing was written); never a publish, and any authorization is withdrawn.
    assert p["level"] == publish_intent.FILL_EDITOR
    assert "publish" not in p["requested_actions"]
    assert p["publish_authorization"]["revoke"] is True
    # With a publish already waiting, the same words still cancel it.
    held = publish_intent.classify("把這篇文章放進發文框，先不要發。", has_pending_content=True)
    assert held["level"] == publish_intent.CANCEL


def test_preview_and_hold_and_schedule():
    # a bare review word is a PREVIEW only with a pending draft (or a social target);
    # standalone "讓我先看看" is just "let me look", not a post preview.
    assert publish_intent.classify("讓我先看看", has_pending_content=True)["level"] == publish_intent.PREVIEW
    assert publish_intent.classify("先不要發")["level"] == publish_intent.CANCEL
    assert publish_intent.classify("幫我預約明天早上九點發")["level"] == publish_intent.SCHEDULE


def test_context_publish_uses_pending_content():
    p = publish_intent.classify("可以了，發吧", has_pending_content=True)
    assert p["level"] == publish_intent.PUBLISH and p["publish_authorization"]["explicit"]


def test_understanding_exposes_publish_fields():
    u = understanding.understand("研究這個主題，整理成文章後幫我發文。", context={})
    assert u["content_task_level"] == "publish_content"
    assert u["publish_authorization"]["explicit"] is True
    assert "publish" in u["requested_actions"]


# --- A2: external action policy ---
def _u_publish():
    return understanding.understand("研究後幫我發文。", context={})


def test_explicit_publish_with_clear_context_authorizes_once():
    u = _u_publish()
    d = eap.evaluate(u, {"platform": "demo", "account": "me", "visibility": "public",
                         "content": "文章內容", "content_preview_confirmed": True})
    assert d["authorized"] and not d["needs_confirmation"]
    auth = d["authorization"]
    assert auth["single_use"] and auth["content_hash"]
    assert eap.is_valid(auth, content="文章內容")
    # a DIFFERENT article is NOT covered by the same one-time authorization
    assert not eap.is_valid(auth, content="另一篇文章")


def test_explicit_publish_without_content_preview_still_confirms():
    u = _u_publish()
    d = eap.evaluate(u, {"platform": "demo", "account": "me", "visibility": "public",
                         "content": "x"})
    assert not d["authorized"]
    assert d["needs_confirmation"]
    assert d["reason"] == "content_preview_required"


def test_explicit_publish_defaults_account_and_visibility_no_second_ask():
    """已顯示並確認同一份內容後，平台已知時不再因 account/visibility 空而重複詢問。"""
    u = _u_publish()
    d = eap.evaluate(u, {"platform": "demo", "account": "", "visibility": "",
                         "content": "x", "content_preview_confirmed": True})
    assert d["authorized"] and not d["needs_confirmation"], d
    assert d["authorization"]["single_use"]


def test_genuine_ambiguity_still_confirms_even_when_explicit():
    """真正會發錯地方/內容的情況仍確認:多個帳號可選、多平台、發布前內容又被改過。"""
    u = _u_publish()
    for flag in ("multiple_accounts", "multi_platform", "content_changed"):
        d = eap.evaluate(u, {"platform": "demo", "account": "", "visibility": "",
                             "content": "x", "content_preview_confirmed": True, flag: True})
        assert not d["authorized"] and d["needs_confirmation"], (flag, d)


def test_no_platform_still_confirms():
    """連發去哪都不知道(沒有平台)→ 一定要問一次。"""
    u = _u_publish()
    d = eap.evaluate(u, {"platform": "", "account": "me", "visibility": "public",
                         "content": "x", "content_preview_confirmed": True})
    assert not d["authorized"] and d["needs_confirmation"] and d["reason"] == "platform_unclear"


def test_preview_request_forces_confirmation():
    u = _u_publish()
    d = eap.evaluate(u, {"platform": "demo", "account": "me", "visibility": "public",
                         "content": "x", "content_preview_confirmed": True,
                         "user_wants_preview": True})
    assert d["needs_confirmation"] and d["reason"] == "user_asked_to_preview"


def test_draft_only_is_not_a_publish_task():
    u = understanding.understand("幫我寫一篇文章", context={})
    d = eap.evaluate(u, {})
    assert not d["authorized"] and not d["needs_confirmation"]
    assert d["reason"] == "not_a_publish_task"


def test_secondary_confirmation_within_scope_proceeds():
    auth = eap.make_authorization(platform="demo", account="me", content="x", visibility="public")
    # An empty screen dict used to mean 「proceed」. Nothing produced the keys this reads
    # until the dialog reader was taught to report a screen's controls, so every second
    # confirmation looked option-free - including one offering a visibility choice.
    blind = eap.secondary_confirmation_decision(auth, {})
    assert not blind["may_proceed"] and blind["reason"] == "secondary_screen_not_inspected"

    ok = eap.secondary_confirmation_decision(auth, {"options_inspected": True})
    assert ok["may_proceed"]
    ask = eap.secondary_confirmation_decision(
        auth, {"options_inspected": True, "visibility_choice_required": True})
    assert not ask["may_proceed"] and ask["needs_confirmation"]


# --- A2: completion gate ---
def test_gate_blocks_when_only_filled_not_published():
    g = completion_gate.evaluate(
        ["compose", "fill_editor", "publish", "verify_publication"],
        {"content_composed": True, "correct_editor_target": True, "content_in_editor": True,
         "publish_authorized": True, "publish_action_executed": False})
    assert not g["goal_completed"] and g["next_action"] == "publish"


def test_gate_requires_verification_evidence():
    g = completion_gate.evaluate(
        ["publish"], {"publish_authorized": True, "publish_action_executed": True,
                      "publication_verified": False})
    assert not g["goal_completed"] and g["next_action"] == "verify_or_recover"


def test_gate_complete_with_full_evidence():
    g = completion_gate.evaluate(
        ["compose", "fill_editor", "publish"],
        {"content_composed": True, "correct_editor_target": True, "content_in_editor": True,
         "publish_authorized": True, "publish_action_executed": True,
         "publication_verified": True, "publication_evidence": ["post_url"]})
    assert g["goal_completed"] and g["next_action"] == "done"


def test_gate_draft_task_completes_without_publish():
    g = completion_gate.evaluate(["compose"], {"content_composed": True})
    assert g["goal_completed"]


# --- A2: outcome verification ---
def test_strong_evidence_verifies():
    r = ov.classify_publish_evidence({"post_url": "https://x/p/1"})
    assert r["verified"] and r["strength"] == "strong" and r["post_url"]


def test_two_weak_signals_verify():
    r = ov.classify_publish_evidence({"success_toast": True, "editor_cleared": True})
    assert r["verified"] and r["strength"] == "weak"


def test_single_weak_signal_not_enough():
    r = ov.classify_publish_evidence({"success_toast": True})
    assert not r["verified"] and r["outcome"] == "unverified"
