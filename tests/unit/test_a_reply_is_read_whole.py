"""Review round: replies, remote turns, stale offers and failed fetches.

Every sentence here was reproduced by a reviewer on the real router. Nothing in
this file may reach the network, a browser, a key press or a file: web search,
tool dispatch, the provider and the agent loop are sealed by the fixture below,
and each test asserts on what WOULD have been done.
"""
from __future__ import annotations

import time

import pytest

from app.agent import (confirmation, confirmation_resolver, direct_local_tasks,
                       news_research, progress, router, router_news)
from app.tools.results import ToolResult


@pytest.fixture(autouse=True)
def sealed(monkeypatch):
    """No real search, tool, provider or loop can run from these tests."""
    from app.research import web_search
    from app.tools import registry

    seen = {"search": [], "dispatch": []}

    def no_search(query, **_k):
        seen["search"].append(query)
        return {"ok": False, "error": "sealed_in_test", "results": []}

    def no_dispatch(name, args=None, *a, **k):
        seen["dispatch"].append((name, dict(args or {})))
        return ToolResult(success=False, summary="sealed", error_type="sealed_in_test")

    monkeypatch.setattr(web_search, "search", no_search)
    monkeypatch.setattr(web_search, "_ddgs_backend", lambda *a, **k: [])
    monkeypatch.setattr(registry, "dispatch", no_dispatch)
    monkeypatch.setattr(news_research, "urlopen", _refuse_network)
    monkeypatch.setattr(router, "select_provider", lambda: (None, "no_api_key"))
    monkeypatch.setattr(router.loop, "run_tool_loop", _refuse_loop)
    monkeypatch.setattr(router, "_rebuild_provider", lambda *a, **k: object())
    return seen


def _refuse_network(*_a, **_k):
    raise OSError("network is sealed in this test")


def _refuse_loop(*_a, **_k):
    raise AssertionError("the agent loop must not run in this test")


# ── 1. a pending confirmation is answered by the whole reply ───────────────────

def _pending(cid: str, risk: str = "medium", calls=None) -> confirmation.Pending:
    return confirmation.Pending(
        token_hash=f"tok-{cid}", conversation_id=cid, provider_name="gemini",
        model="m", messages=[], pending_calls=calls or [
            {"id": "c1", "name": "file_move_to_recycle_bin", "args": {"path": "x.txt"}}],
        summary="移到資源回收筒：x.txt", risk=risk)


def _seal_pending(monkeypatch, pending):
    outcome = {"resumed": [], "cancelled": [], "claimed": []}
    monkeypatch.setattr(router.confirmation, "by_conversation",
                        lambda cid: pending if cid == pending.conversation_id else None)
    monkeypatch.setattr(router.confirmation, "claim",
                        lambda h: outcome["claimed"].append(h) or True)
    monkeypatch.setattr(router.confirmation, "cancel",
                        lambda h: outcome["cancelled"].append(h))

    def resume(p, provider, *, approved, **_k):
        outcome["resumed"].append(approved)
        return {"status": progress.DONE, "friendly_message": "resumed", "steps": [],
                "confirmation": None, "context_update": {}, "meta": {}}

    monkeypatch.setattr(router.loop, "resume_with_confirmation", resume)
    return outcome


@pytest.mark.parametrize("reply", [
    "可以不要刪嗎", "是不是會公開給所有人？", "好像不太對，等等", "對了，先別動",
    "可以取消嗎", "youtube 先不要", "notepad 是什麼",
])
def test_a_reply_that_is_not_a_clear_yes_or_no_leaves_the_confirmation_pending(
        monkeypatch, reply):
    pending = _pending("whole-reply")
    outcome = _seal_pending(monkeypatch, pending)

    env = router.handle_chat(reply, "whole-reply")

    assert outcome["resumed"] == [], reply          # neither approved nor refused
    assert outcome["claimed"] == [], reply
    assert outcome["cancelled"] == [], reply        # still pending
    assert env["status"] == progress.WAITING_CONFIRMATION, reply


@pytest.mark.parametrize("reply,approved", [
    ("確認", True), ("好", True), ("好的，繼續", True), ("可以", True),
    ("取消", False), ("不要", False), ("好，取消", False), ("不用了", False),
])
def test_a_clear_yes_or_no_still_resolves_it(monkeypatch, reply, approved):
    pending = _pending("clear-reply")
    outcome = _seal_pending(monkeypatch, pending)

    router.handle_chat(reply, "clear-reply")

    assert outcome["resumed"] == [approved], reply


def test_reply_kind_reads_the_whole_reply():
    rk = confirmation_resolver.reply_kind
    assert rk("好") == rk("OK，發吧") == rk("好，那就發吧") == confirmation_resolver.YES
    assert rk("取消") == rk("先不要") == rk("好，取消") == confirmation_resolver.NO
    for text in ("可以不要刪嗎", "對了，先別動", "notepad 是什麼", "好像不太對，等等",
                 "好 我再想想", "yes but wait"):
        assert rk(text) == confirmation_resolver.UNCLEAR, text


# ── 2. a remote (phone relay) turn never publishes or sends ───────────────────

_DRAFT = "這是一篇要發到臉書的測試草稿，內容超過二十個字，用來測試發布流程。"


def _seed_draft(cid: str, *, stamped_at: float | None = None, state: str = "draft_preview"):
    ts = {"pending_state": state, "draft_body": _DRAFT, "target_platform": "facebook"}
    if stamped_at is not None:
        ts["pending_state_at"] = stamped_at
        ts["pending_state_stamped"] = state
    router.database.save_task_state(cid, ts)


def _seal_commit(monkeypatch):
    done = {"fill": [], "commit": []}

    def fill_impl(cid, ts, draft, platform, profile, *, reason,
                  auto_commit_after_fill=False, commit_message=""):
        done["fill"].append(auto_commit_after_fill)
        return {"status": progress.DONE, "friendly_message": "filled", "steps": [],
                "confirmation": None, "context_update": {}, "meta": {"reason": reason}}

    def commit(*_a, **_k):
        done["commit"].append(True)
        return {"status": progress.DONE, "friendly_message": "published", "steps": [],
                "confirmation": None, "context_update": {}, "meta": {"reason": "commit"}}

    monkeypatch.setattr(router, "_run_fill_with_open_impl", fill_impl)
    monkeypatch.setattr(router, "_execute_commit", commit)
    return done


def test_a_remote_go_ahead_does_not_publish_the_pending_draft(monkeypatch):
    done = _seal_commit(monkeypatch)
    _seed_draft("remote-publish", stamped_at=time.time())

    env = router._resolve_commit_flow("remote-publish", "發吧", source="remote")

    assert True not in done["fill"]                 # never filled-and-committed
    assert done["commit"] == []
    assert env["meta"]["reason"] == "remote_irreversible_action_blocked"
    assert "手機" in env["friendly_message"]


def test_a_remote_go_ahead_through_the_router_does_not_publish(monkeypatch):
    done = _seal_commit(monkeypatch)
    _seed_draft("remote-router", stamped_at=time.time())

    env = router.handle_chat("發吧", "remote-router", source="remote")

    assert True not in done["fill"] and done["commit"] == []
    assert env["meta"]["reason"] == "remote_irreversible_action_blocked"


def _line_in_front(monkeypatch):
    """LINE is the foreground window; every other tool call is recorded, not run."""
    from app.tools import registry

    calls = []

    def dispatch(name, args=None, *a, **k):
        calls.append(name)
        if name == "desktop_get_active_window":
            return ToolResult(success=True, summary="active", verified=True,
                              data={"title": "LINE", "process_name": "LINE.exe"})
        return ToolResult(success=True, summary=name, verified=True,
                          verification_evidence=["key_sent"])

    monkeypatch.setattr(registry, "dispatch", dispatch)
    return calls


def test_a_remote_send_through_the_router_does_not_press_enter(monkeypatch):
    calls = _line_in_front(monkeypatch)
    direct_local_tasks._LINE_PENDING.clear()
    direct_local_tasks._LINE_PENDING["remote-line-router"] = {
        "content_preview": "晚點到", "contact": "", "created_at": time.time()}

    router.handle_chat("確定送出", "remote-line-router", source="remote")

    assert "desktop_press_key" not in calls
    direct_local_tasks._LINE_PENDING.clear()


def test_a_local_go_ahead_still_publishes(monkeypatch):
    done = _seal_commit(monkeypatch)
    _seed_draft("local-publish", stamped_at=time.time())

    router._resolve_commit_flow("local-publish", "發吧")

    assert done["fill"] == [True]


def test_a_remote_ok_does_not_authorize_a_queued_publish(monkeypatch):
    from app.agent import pending_action

    pending = pending_action.make_publish_pending(
        content=_DRAFT, target_platform="facebook", account="me", draft_id="d1")
    router.database.save_task_state("remote-ok", {
        "pending_action": pending, "current_stage": confirmation_resolver.AWAITING_APPROVAL,
        "draft_body": _DRAFT, "publish_after_approval": True})

    out = router._resolve_contextual_approval("remote-ok", "OK", source="remote")

    assert out is not None and out[0] == "reply"
    assert out[2] == progress.WAITING_CONFIRMATION


def test_a_remote_confirmation_of_a_pending_commit_is_refused(monkeypatch):
    pending = _pending("remote-commit", risk="medium", calls=[
        {"id": "c1", "name": "browser_commit_action", "args": {}}])
    outcome = _seal_pending(monkeypatch, pending)

    env = router.handle_chat("確認", "remote-commit", source="remote")

    assert outcome["resumed"] == []
    assert env["meta"]["reason"] == "remote_high_risk_confirm_blocked"


def test_a_remote_send_does_not_press_enter_on_a_line_draft(monkeypatch):
    calls = _line_in_front(monkeypatch)
    direct_local_tasks._LINE_PENDING.clear()
    direct_local_tasks._LINE_PENDING["remote-line"] = {
        "content_preview": "晚點到", "contact": "", "created_at": time.time()}

    env = direct_local_tasks.maybe_handle("確定送出", "remote-line", source="remote")

    assert env["meta"]["reason"] == "remote_irreversible_action_blocked"
    assert "desktop_press_key" not in calls
    assert "remote-line" in direct_local_tasks._LINE_PENDING   # still the owner's to send


def test_a_remote_turn_never_carries_a_publish_authorization(monkeypatch):
    seen = {}

    class _Provider:
        name = "fake"
        model = "fake-model"

    def loop(provider, message, **kw):
        seen["profile"] = kw.get("task_profile")
        return {"status": progress.DONE, "friendly_message": "ok", "steps": [],
                "confirmation": None, "context_update": {}, "meta": {}}

    monkeypatch.setattr(router, "select_provider", lambda: (_Provider(), ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    monkeypatch.setattr(router, "_apply_brain", lambda *a, **k: {})
    monkeypatch.setattr(router, "_dispatch_skill", lambda *a, **k: None)
    monkeypatch.setattr(router.direct_local_tasks, "maybe_handle", lambda *a, **k: None)
    monkeypatch.setattr(router, "_prepare_turn", lambda *a, **k: (
        {"intent": "publish_content", "original_text": "把這篇發到臉書"}, {}, ""))
    monkeypatch.setattr(router, "_understanding_clarification", lambda u: None)
    monkeypatch.setattr(router, "_task_skill_eligible", lambda *a, **k: False)
    monkeypatch.setattr(router, "_web_preflight",
                        lambda *a, **k: {"stop": False, "note_addition": ""})
    monkeypatch.setattr(router, "_run_real_price_if_ready", lambda *a, **k: None)
    monkeypatch.setattr(router, "_task_profile",
                        lambda u: {"publish_authorized": True, "intent": "publish_content"})
    monkeypatch.setattr(router, "_finish_turn", lambda *a, **k: None)
    monkeypatch.setattr(router.loop, "run_tool_loop", loop)

    router.handle_chat("把這篇發到臉書", "remote-loop", source="remote")

    assert seen["profile"]["publish_authorized"] is False


# ── 18. an offer to publish lapses ─────────────────────────────────────────────

def test_a_go_ahead_days_later_does_not_publish_an_old_draft(monkeypatch):
    done = _seal_commit(monkeypatch)
    _seed_draft("stale-publish", stamped_at=time.time() - 3 * 24 * 3600)

    router._resolve_commit_flow("stale-publish", "發吧")

    assert True not in done["fill"]
    assert done["commit"] == []
    ts = router.database.get_task_state("stale-publish")
    assert ts["pending_state"] != "draft_preview"
    assert ts["draft_body"] == _DRAFT                   # the draft itself is kept


def test_saving_a_pending_commit_stamps_when_it_began():
    router._save_task_state("stamp", {"pending_state": "commit_confirmation_required"})
    ts = router.database.get_task_state("stamp")
    assert ts["pending_state_stamped"] == "commit_confirmation_required"
    assert abs(ts["pending_state_at"] - time.time()) < 60


# ── 5. 「不用了」 answers the skill-deletion question ───────────────────────────

def test_no_thanks_cancels_a_pending_skill_deletion_and_a_later_ok_deletes_nothing(
        monkeypatch):
    from app.skills import store

    deleted = []
    monkeypatch.setattr(store, "delete_skill",
                        lambda skill_id, **k: deleted.append(skill_id) or {"ok": True})
    router._PENDING_SKILL_DELETE["skill-del"] = ("skill_x", "下班提醒", time.time())

    env = router.handle_chat("不用了", "skill-del")

    assert env["meta"]["reason"] == "skill_delete_cancelled"
    assert "skill-del" not in router._PENDING_SKILL_DELETE
    router.handle_chat("好", "skill-del")
    assert deleted == []


def test_yes_to_the_skill_deletion_question_deletes_it(monkeypatch):
    from app.skills import store

    deleted = []
    monkeypatch.setattr(store, "delete_skill",
                        lambda skill_id, **k: deleted.append(skill_id) or {"ok": True})
    router._PENDING_SKILL_DELETE["skill-yes"] = ("skill_y", "下班提醒", time.time())

    env = router.handle_chat("好", "skill-yes")

    assert deleted == ["skill_y"]
    assert env["meta"]["reason"] == "skill_deleted"


# ── 16. pausing with nothing running does not claim to stop anything ──────────

def test_a_pause_with_nothing_running_does_not_claim_to_stop_work():
    env = router.handle_chat("先暫停一下，我去倒杯水", "idle-pause")

    assert "正在停止" not in env["friendly_message"]
    assert "停在目前這一步" not in env["friendly_message"]
    assert "沒有" in env["friendly_message"]


def test_a_stop_while_work_runs_still_says_it_is_stopping():
    router.cancellation.start("busy-stop")      # an earlier turn still running
    env = router.handle_chat("停", "busy-stop")
    assert "正在停止" in env["friendly_message"]


# ── 4. news: no topic is the headlines, and a failed fetch is a failure ───────

def test_no_topic_asks_for_the_top_headlines_not_an_empty_query(monkeypatch):
    urls = []

    def fake_urlopen(req, timeout=10):
        urls.append(req.full_url)
        raise OSError("sealed")

    monkeypatch.setattr(news_research, "urlopen", fake_urlopen)
    res = news_research.recent_news("", limit=5)

    assert res["reason"] != "empty_query"
    assert urls and urls[0].startswith("https://news.google.com/rss?")


def test_a_failed_news_fetch_is_not_reported_as_no_news(monkeypatch):
    monkeypatch.setattr("app.agent.news_topic.normalize", lambda t: t)
    router_state_pending = router_news.router_state.PENDING_WIDEN
    router_state_pending.pop("news-fail", None)

    env = router_news._resolve_news_list("news-fail", "列出今天的科技新聞", {})

    assert env["status"] == progress.FAILED
    assert env["meta"]["reason"] == "news_fetch_failed"
    assert "沒有找到" not in env["friendly_message"]
    assert "news-fail" not in router_state_pending      # no offer to widen a failed fetch


# ── 7. 「整理剛剛的結果」 is not a fresh web search ──────────────────────────────

@pytest.mark.parametrize("message", [
    "整理一下剛剛的搜尋結果", "查一下我的健檢結果", "幫我整理這次會議的結果",
])
def test_a_reference_to_existing_results_does_not_search_the_web(sealed, message):
    assert router._resolve_fast_web_search_route("ref-results", message) is None
    assert sealed["search"] == []


def test_filler_is_not_part_of_a_real_query():
    assert "一下" not in router._extract_fast_web_query("幫我查一下台北咖啡廳的評價結果")


# ── 17. the real-price route saves the question once ──────────────────────────

def test_the_real_price_route_saves_the_users_words_once(monkeypatch):
    saved = []

    class _Provider:
        name = "fake"
        model = "fake-model"

    real_save = router._save_message
    monkeypatch.setattr(router, "_save_message",
                        lambda cid, role, text: saved.append((role, text)) or real_save(cid, role, text))
    monkeypatch.setattr(router, "select_provider", lambda: (_Provider(), ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    monkeypatch.setattr(router, "_apply_brain", lambda *a, **k: {})
    monkeypatch.setattr(router, "_dispatch_skill", lambda *a, **k: None)
    monkeypatch.setattr(router.direct_local_tasks, "maybe_handle", lambda *a, **k: None)
    monkeypatch.setattr(router, "_resolve_fast_news_route", lambda *a, **k: None)
    monkeypatch.setattr(router, "_resolve_fast_web_search_route", lambda *a, **k: None)
    monkeypatch.setattr(router, "_prepare_turn", lambda *a, **k: (
        {"intent": "research", "target_resolution": {"task_type": "real_price_query"}}, {}, ""))
    monkeypatch.setattr(router, "_understanding_clarification", lambda u: None)
    monkeypatch.setattr(router, "_task_skill_eligible", lambda *a, **k: False)
    monkeypatch.setattr(router, "_finish_turn", lambda *a, **k: None)
    monkeypatch.setattr("app.agent.router_real_price.answer_from_open_data",
                        lambda message, cid, trace: {
                            "status": progress.DONE, "friendly_message": "均價 30 萬/坪",
                            "steps": [], "confirmation": None, "context_update": {},
                            "meta": {"reason": "real_price_open_data"}})

    message = "楊梅區民生街大樓實價登錄均價多少"
    env = router.handle_chat(message, "rp-once")

    assert env["meta"]["reason"] == "real_price_open_data"
    assert [t for role, t in saved if role == "user"].count(message) == 1


# ── 15. a LINE draft waiting for 「確定送出」 lapses, and Enter is not delivery ──

def test_an_old_line_draft_is_not_sent(monkeypatch):
    calls = _line_in_front(monkeypatch)
    direct_local_tasks._LINE_PENDING.clear()
    direct_local_tasks._LINE_PENDING["old-line"] = {
        "content_preview": "晚點到", "contact": "", "created_at": time.time() - 3 * 24 * 3600}

    env = direct_local_tasks.maybe_handle("確定送出", "old-line")

    assert env["meta"]["reason"] == "direct_line_reply_expired"
    assert "desktop_press_key" not in calls
    assert "old-line" not in direct_local_tasks._LINE_PENDING


def test_pressing_enter_is_not_reported_as_delivered(monkeypatch):
    from app.tools import registry

    def dispatch(name, args=None, *a, **k):
        if name == "desktop_get_active_window":
            return ToolResult(success=True, summary="active", verified=True,
                              data={"title": "LINE", "process_name": "LINE.exe"})
        return ToolResult(success=True, summary=name, verified=True,
                          verification_evidence=["key_sent"])

    monkeypatch.setattr(registry, "dispatch", dispatch)
    direct_local_tasks._LINE_PENDING.clear()
    direct_local_tasks._LINE_PENDING["fresh-line"] = {
        "content_preview": "晚點到", "contact": "", "created_at": time.time()}

    env = direct_local_tasks.maybe_handle("確定送出", "fresh-line")

    assert env["status"] != progress.DONE
    assert "已送出" not in env["friendly_message"]
    assert "Enter" in env["friendly_message"]
    assert env["meta"]["verified"] is False


# ── 14. 「大概多久之後？」 lapses, and a question about the feature is a question ──

def test_the_when_question_is_dropped_after_an_unrelated_turn(monkeypatch):
    from app.agent import router_routines
    from app.routines import store

    booked = []
    monkeypatch.setattr(store, "create_once", lambda **k: booked.append(k) or {
        "title": k.get("title", ""), "id": 1})
    cid = "when-lapses"
    asked = router_routines._resolve_routine_command(cid, "待會提醒我倒垃圾")
    assert "大概多久" in asked["friendly_message"]
    router._save_message(cid, "user", "今天天氣如何")
    router._save_message(cid, "assistant", "今天晴天。")

    assert router_routines._complete_pending_reminder(cid, "半小時後") is None
    assert booked == []


def test_the_when_question_lapses_after_ten_minutes(monkeypatch):
    from app.agent import router_routines
    from app.routines import store

    booked = []
    monkeypatch.setattr(store, "create_once", lambda **k: booked.append(k) or {
        "title": k.get("title", ""), "id": 1})
    cid = "when-ttl"
    router_routines._resolve_routine_command(cid, "待會提醒我倒垃圾")
    ts = router.database.get_task_state(cid)
    ts["pending_reminder"]["asked_at"] = time.time() - 3600
    router.database.save_task_state(cid, ts)

    assert router_routines._complete_pending_reminder(cid, "半小時後") is None
    assert booked == []


def test_the_when_question_answered_right_away_still_books(monkeypatch):
    from app.agent import router_routines
    from app.routines import store

    booked = []
    monkeypatch.setattr(store, "create_once", lambda **k: booked.append(k) or {
        "title": k.get("title", ""), "id": 1})
    cid = "when-answered"
    router_routines._resolve_routine_command(cid, "待會提醒我倒垃圾")

    env = router_routines._complete_pending_reminder(cid, "半小時後")

    assert env is not None and len(booked) == 1


def test_asking_how_the_reminder_feature_works_books_nothing():
    from app.agent import router_routines

    assert router_routines._resolve_routine_command("how-to", "提醒功能怎麼用") is None
    ts = router.database.get_task_state("how-to") or {}
    assert not ts.get("pending_reminder")
