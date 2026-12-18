"""Phase 1 (owner, 2026-11-15): one instruction, and 小言 keeps managing a social account
every day until paused or stopped - local mock platforms only, simulated writer, no AI.

Covered: creating by a sentence, persistence and restart, preparing ahead, scheduling,
the two-hour rule, duplicate prevention after a crash, approval (per post and automatic),
unverifiable facts held, unsafe content pausing, media from the owner's folders only,
account restrictions and sign-outs pausing, two failures in a row pausing, budgets,
pause / resume / modify / stop by words, and the tool's confirmations.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.assignments import commands, engine, intent, store
from app.runtime import run_ledger
from app.social import account_guard, content_check, mock_platform

SAY = "幫我經營 FB 粉專「楊梅好房」，每天早上九點發一篇看屋小技巧、社區生活，給想在楊梅買房的人看，語氣親切，不要提政治"


def _day(hour=8, minute=0, days=0):
    base = engine.now_local().replace(hour=hour, minute=minute, second=0, microsecond=0)
    return base + timedelta(days=days)


def _create(text=SAY, **spec):
    out = commands.say(text)
    assert out["ok"], out
    a = out["assignment"]
    store.update(a["id"], created_at=_day(0).timestamp() - 3600, resumed_at=_day(0).timestamp() - 3600)
    if spec:
        store.update(a["id"], spec=spec)
    return store.get(a["id"])


def _draft(a, hour=9):
    return store.draft_for(a["id"], _day(hour).isoformat())


# ── creating, remembering ─────────────────────────────────────────────────────────
def test_one_sentence_creates_an_assignment_with_everything_it_said():
    a = _create()
    spec = a["spec"]
    assert a["kind"] == "social" and a["status"] == store.ACTIVE and a["title"] == "楊梅好房"
    assert spec["platform"] == "facebook" and spec["topics"] == ["看屋小技巧", "社區生活"]
    assert spec["audience"] == "想在楊梅買房的人" and spec["style"] == "親切" and spec["avoid"] == ["政治"]
    assert a["schedule"] == {"times": ["09:00"]} and a["approval"]["auto_publish"] is False
    assert a["budget"]["media_generation"] is False


def test_assignments_survive_a_restart(monkeypatch):
    a = _create()
    engine.tick(_day(8, 30))
    # A new process reads everything back from disk.
    monkeypatch.setattr(engine, "_HANDLERS", dict(engine._HANDLERS))
    again = store.get(a["id"])
    assert again["title"] == "楊梅好房" and _draft(again)["status"] == engine.NEEDS_APPROVAL
    assert any(h["kind"] == "prepared" for h in store.history(a["id"]))


# ── preparing and publishing ──────────────────────────────────────────────────────
def test_a_draft_is_prepared_ahead_and_waits_for_the_owner():
    a = _create()
    engine.tick(_day(7, 30))
    assert _draft(a) is None                                    # too early
    engine.tick(_day(8, 10))
    d = _draft(a)
    # Phase 2 (2026-11-16): new assignments write with the simulated AI by default.
    assert d["status"] == engine.NEEDS_APPROVAL and d["writer"] == "simulated_ai" and d["ai"]["simulated"]
    engine.tick(_day(9, 1))
    assert _draft(a)["status"] == engine.NEEDS_APPROVAL and mock_platform.feed() == []


def test_an_approved_draft_goes_out_at_its_time_and_is_read_back():
    a = _create()
    engine.tick(_day(8, 10))
    engine.approve_draft(_draft(a)["id"], "早安！今天聊聊看屋時要注意採光。")
    engine.tick(_day(8, 50))
    assert mock_platform.feed() == []                           # not before its time
    engine.tick(_day(9, 1))
    d = _draft(a)
    assert d["status"] == engine.DONE and d["post_id"]
    assert mock_platform.feed()[0]["text"] == "早安！今天聊聊看屋時要注意採光。"


def test_automatic_publishing_needs_the_owners_one_yes():
    a = _create()
    assert commands.say("楊梅好房可以自動發")["needs_confirmation"]
    assert store.get(a["id"])["approval"]["auto_publish"] is False
    commands.say("楊梅好房可以自動發", confirm=True)
    engine.tick(_day(9, 1))
    assert _draft(a)["status"] == engine.DONE and len(mock_platform.feed()) == 1


def test_a_published_slot_is_never_published_twice():
    a = _create()
    engine.approve_auto_publish(a["id"])
    for minute in (1, 2, 30, 59):
        engine.tick(_day(9, minute))
    assert len(mock_platform.feed()) == 1


def test_a_crash_after_the_press_never_posts_again():
    a = _create()
    engine.approve_auto_publish(a["id"])
    engine.tick(_day(8, 10))                                  # prepared
    key = engine._key(a, _day(9))
    run_ledger.begin(key, job=f"assignment:{a['id']}", kind="post", platform="facebook")
    with run_ledger.running(key):
        run_ledger.mark_outward("publish")                    # pressed, then the process died
    run_ledger._LIVE.clear()
    engine.tick(_day(9, 5))
    assert mock_platform.feed() == []
    assert _draft(a)["status"] == engine.UNCERTAIN
    assert any("結果不確定" in h["message"] for h in store.history(a["id"]))


def test_a_post_more_than_two_hours_late_is_skipped_and_said():
    a = _create()
    engine.approve_auto_publish(a["id"])
    engine.tick(_day(8, 10))
    engine.tick(_day(11, 30))                                  # the computer was off all morning
    assert mock_platform.feed() == [] and _draft(a)["status"] == engine.EXPIRED
    assert any("沒有補發" in h["message"] for h in store.history(a["id"]))


def test_within_two_hours_it_still_goes():
    a = _create()
    engine.approve_auto_publish(a["id"])
    engine.tick(_day(10, 45))
    assert len(mock_platform.feed()) == 1


# ── content held or stopped ───────────────────────────────────────────────────────
def test_an_unverifiable_fact_is_held_for_review():
    a = _create()
    engine.approve_auto_publish(a["id"])
    store.update(a["id"], spec={"test_next": "unverified"})
    engine.tick(_day(9, 1))
    d = _draft(a)
    assert d["status"] == engine.HELD and d["unverified"] and "12.7%" in d["unverified"][0]
    assert mock_platform.feed() == []
    engine.approve_draft(d["id"])                              # the owner checked it
    engine.tick(_day(9, 2))
    assert len(mock_platform.feed()) == 1


def test_a_fact_from_the_owners_material_is_backed(tmp_path):
    (tmp_path / "市場.txt").write_text("今年第三季楊梅區電梯大樓成交均價每坪 28.5 萬元。", encoding="utf-8")
    a = _create(source_folder=str(tmp_path), writer="template")     # the template writer always quotes
    engine.approve_auto_publish(a["id"])
    engine.tick(_day(8, 10))
    d = _draft(a)
    assert not d["unverified"] and d["sources"][0]["title"] == "市場.txt"
    # M8-F: backed or not, a post that states a fact waits for the owner's own approval -
    # the account's auto-publish permission does not send it.
    assert d["status"] == engine.NEEDS_APPROVAL and "本人核准" in d["hold_reason"] and d["has_facts"]
    engine.tick(_day(9, 1))
    assert _draft(a)["status"] != engine.DONE and mock_platform.feed() == []
    engine.approve_draft(d["id"])                       # the owner read it
    engine.tick(_day(9, 2))
    assert _draft(a)["status"] == engine.DONE


def test_unsafe_content_is_never_posted_and_pauses_the_assignment():
    a = _create()
    engine.approve_auto_publish(a["id"])
    store.update(a["id"], spec={"test_next": "unsafe"})
    engine.tick(_day(9, 1))
    assert _draft(a)["status"] == engine.HELD and mock_platform.feed() == []
    assert store.get(a["id"])["status"] == store.PAUSED


def test_a_word_the_owner_said_to_avoid_is_held():
    checked = content_check.check("今天聊聊政治和房價", [], avoid=["政治"])
    assert checked["outside_rules"] == ["政治"]
    assert not content_check.check("今天想跟你聊聊「房價」。", [])["unverified"]      # naming a topic states nothing
    assert content_check.check("房價這個月上漲了 5%。", [])["unverified"]


# ── media ─────────────────────────────────────────────────────────────────────────
def test_media_comes_from_the_owners_folder_only(tmp_path, real_media):
    real_media(tmp_path / "看屋小技巧_客廳.jpg")
    real_media(tmp_path / "b.jpg", color=(10, 200, 10))
    a = _create("幫我經營 IG「楊梅好房」，每天早上九點發一篇看屋小技巧", media_folders=[str(tmp_path)])
    engine.approve_auto_publish(a["id"])
    engine.tick(_day(9, 1))
    assert _draft(a)["status"] == engine.DONE and mock_platform.feed()[0]["media"] == ["看屋小技巧_客廳.jpg"]


def test_missing_media_is_held_and_never_generated(monkeypatch):
    from app.agent.providers import image_gen

    monkeypatch.setattr(image_gen, "generate", lambda *a, **k: (_ for _ in ()).throw(AssertionError("generated")))
    a = _create("幫我經營 IG「楊梅好房」，每天早上九點發一篇看屋小技巧")
    engine.approve_auto_publish(a["id"])
    engine.tick(_day(9, 1))
    d = _draft(a)
    assert d["status"] == engine.HELD and "素材" in d["hold_reason"] and mock_platform.feed() == []


# ── account trouble ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("condition", ["restricted", "login_required"])
def test_account_trouble_pauses_the_account_and_the_assignment(condition):
    a = _create()
    engine.approve_auto_publish(a["id"])
    mock_platform.set_condition("facebook", condition)
    engine.tick(_day(9, 1))
    assert store.get(a["id"])["status"] == store.PAUSED
    assert account_guard.paused("facebook")
    assert _draft(a)["status"] == engine.FAILED


def test_two_failures_in_a_row_pause():
    a = _create()
    store.update(a["id"], schedule={"times": ["09:00", "12:00"]}, budget={"posts_per_day": 2})
    engine.approve_auto_publish(a["id"])
    mock_platform.set_condition("facebook", "fail")
    engine.tick(_day(9, 1))
    assert store.get(a["id"])["status"] == store.ACTIVE
    engine.tick(_day(12, 1))
    assert store.get(a["id"])["status"] == store.PAUSED and account_guard.paused("facebook")


def test_a_post_that_does_not_show_is_uncertain_and_not_retried():
    a = _create()
    engine.approve_auto_publish(a["id"])
    mock_platform.set_condition("facebook", "silent")
    engine.tick(_day(9, 1))
    engine.tick(_day(9, 3))
    assert _draft(a)["status"] == engine.UNCERTAIN
    assert run_ledger.get(engine._key(a, _day(9)))["status"] == run_ledger.UNCERTAIN


# ── the owner's words ─────────────────────────────────────────────────────────────
def test_pause_resume_modify_stop_by_words():
    a = _create()
    assert commands.say("暫停楊梅好房")["ok"] and store.get(a["id"])["status"] == store.PAUSED
    engine.tick(_day(9, 1))
    assert _draft(a) is None                                    # paused: nothing prepared
    assert commands.say("恢復楊梅好房")["ok"] and store.get(a["id"])["status"] == store.ACTIVE
    commands.say("楊梅好房改成每天晚上八點")
    assert store.get(a["id"])["schedule"]["times"] == ["20:00"]
    commands.say("語氣改成正式一點")
    assert store.get(a["id"])["spec"]["style"] == "正式一點"
    out = commands.say("永久停止楊梅好房")
    assert out["needs_confirmation"] and store.get(a["id"])["status"] == store.ACTIVE
    commands.say("永久停止楊梅好房", confirm=True)
    assert store.get(a["id"])["status"] == store.STOPPED
    engine.tick(_day(20, 1))
    assert mock_platform.feed() == []


def test_a_new_time_drops_drafts_written_for_the_old_one():
    a = _create()
    engine.tick(_day(8, 10))
    commands.say("楊梅好房改成每天晚上八點")
    assert _draft(a, 9)["status"] == engine.CANCELLED


def test_ordinary_requests_are_not_assignment_commands():
    for text in ("幫我查明天天氣", "提醒我九點開會", "幫我在 FB 發一篇文", "暫停音樂"):
        parsed = intent.parse(text)
        assert parsed["action"] in ("", "pause"), (text, parsed)
    assert commands.say("暫停音樂")["ok"] is False                 # no assignment to pause


def test_the_tool_asks_before_stopping_or_auto_publishing():
    from app.agent import safety

    _create()
    for text in ("永久停止楊梅好房", "楊梅好房可以自動發"):
        v = safety.evaluate("social_assignment", {"command": text})
        assert v["requires_confirmation"] and "楊梅好房" in v["summary"], text
    for text in (SAY, "暫停楊梅好房", "楊梅好房改成每天晚上八點"):
        assert not safety.evaluate("social_assignment", {"command": text})["requires_confirmation"], text


# ── the preview page may use its own server; other sites still may not ────────────
def test_the_page_posts_to_its_own_server_and_other_sites_are_refused():
    from fastapi.testclient import TestClient

    from app.main import create_app

    client = TestClient(create_app(), base_url="http://127.0.0.1:8820")
    own = client.post("/api/assignments/say", json={"text": "長期任務的狀況"},
                      headers={"Origin": "http://127.0.0.1:8820"})
    assert own.status_code == 200
    foreign = client.post("/api/assignments/say", json={"text": "長期任務的狀況"},
                          headers={"Origin": "https://evil.example"})
    assert foreign.status_code == 403
    other_port = client.post("/api/assignments/say", json={"text": "長期任務的狀況"},
                             headers={"Origin": "http://127.0.0.1:9999"})
    assert other_port.status_code == 403


# ── budget ────────────────────────────────────────────────────────────────────────
def test_the_days_post_limit_holds_extra_slots():
    a = _create()
    store.update(a["id"], schedule={"times": ["09:00", "12:00"]})          # budget still 1 a day
    engine.approve_auto_publish(a["id"])
    engine.tick(_day(9, 1))
    engine.tick(_day(12, 1))
    assert len(mock_platform.feed()) == 1
    assert _draft(a, 12)["status"] == engine.HELD and "上限" in _draft(a, 12)["hold_reason"]
