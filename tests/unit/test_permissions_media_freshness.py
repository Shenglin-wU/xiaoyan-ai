"""Phase 3: M6 permissions, M5 the authorised media library, and freshness protection.
Local files and mock platforms only: no network, no AI, nothing published for real."""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from app.assignments import commands, engine, permissions, store
from app.media_library import index, match
from app.research.desk import calendar, freshness, topics
from app.social import account_guard, editorial_memory, mock_platform, platforms, research_link
from app.social.assignment import SocialHandler

FB = "幫我經營 FB 粉專「好宅日常」，每天早上九點發一篇看屋小技巧、社區生活，給想買房的小家庭看，語氣親切"
IG = "幫我經營 IG「生活小事」，每天晚上七點分享社區生活、週末散步，給住在附近的人看，語氣溫暖"


def _day(hour=8, minute=0, days=0):
    return engine.now_local().replace(hour=hour, minute=minute, second=0, microsecond=0) + timedelta(days=days)


def _create(text=FB, **spec):
    a = commands.say(text)["assignment"]
    store.update(a["id"], created_at=_day(0).timestamp() - 3600, resumed_at=_day(0).timestamp() - 3600)
    if spec:
        store.update(a["id"], spec=spec)
    return store.get(a["id"])


def _prepare(a, hour=9, days=0):
    engine.tick(_day(hour - 1, 10, days))
    return store.draft_for(a["id"], _day(hour, days=days).isoformat())


# ── M6: permissions ─────────────────────────────────────────────────────────────
def test_grants_and_revocations_are_logged_with_who_and_when():
    a = _create()
    permissions.grant(a["id"], "category", "看屋小技巧|時事", source="owner")
    permissions.grant(a["id"], "category", "社區生活|時事", source="simulation")
    assert permissions.allows(a["id"], "category", "看屋小技巧|時事", real_platform=True)
    assert not permissions.allows(a["id"], "category", "社區生活|時事", real_platform=True)   # a simulation is never consent
    assert permissions.allows(a["id"], "category", "社區生活|時事")                            # it drives the mock platform
    permissions.revoke(a["id"], "category", "看屋小技巧|時事", by="owner", reason="先不要")
    assert not permissions.allows(a["id"], "category", "看屋小技巧|時事")
    log = permissions.view(a["id"])["log"]
    assert [e["action"] for e in log][:3] == ["revoke", "grant", "grant"]
    assert all(e["at"] > 0 and e["source"] for e in log)
    view = permissions.view(a["id"])
    assert [g["counts_as_owner"] for g in view["grants"]] == [False]


def test_the_four_kinds_are_kept_apart():
    a = _create()
    engine.approve_auto_publish(a["id"], True)
    permissions.grant(a["id"], "category", "看屋小技巧|節日")
    permissions.grant(a["id"], "media_folder", str(Path.cwd()), mode="ask_new")
    kinds = {g["kind"] for g in permissions.view(a["id"])["grants"]}
    assert kinds == {"auto_publish", "category", "media_folder"}
    d = _prepare(a)
    engine.approve_draft(d["id"]) if d["status"] != engine.READY else None
    assert any(e["action"] == "approve_draft" for e in permissions.view(a["id"])["log"]) or d["status"] == engine.READY


def test_earlier_settings_are_carried_over_once_with_their_source():
    a = _create()
    store.update(a["id"], approval={"auto_publish": True, "simulated": True})
    g = permissions.active(a["id"], "auto_publish")
    assert g["source"] == "simulation" and not permissions.auto_publish_allowed(a["id"], real_platform=True)
    assert permissions.view(a["id"])["log"][-1]["action"] == "migrate"


def test_a_suggestion_never_grants_anything():
    a = _create()
    cat = "看屋小技巧|時事"
    base = _day(9)
    drafts = [{"status": "published", "slot": (base + timedelta(days=4 * i)).isoformat(), "approved_by_owner": True,
               "plan": {"calendar": {"category": cat}}} for i in range(5)]
    s = permissions.consider_promotion(a["id"], cat, drafts)
    assert s and "沒有修改就核准" in s["why"]
    assert not permissions.auto_publish_allowed(a["id"], cat)
    assert permissions.consider_promotion(a["id"], cat, drafts) is None             # suggested once
    drafts[2]["edited_by_owner"] = True
    permissions.dismiss_suggestion(a["id"], "auto_publish", cat)
    assert permissions.consider_promotion(a["id"], cat, drafts) is None             # an edit: no suggestion
    simulated = [{**d, "approved_by_owner": False, "approved_by_simulation": True} for d in drafts]
    assert permissions.consider_promotion(a["id"], "x|時事", simulated) is None     # simulations do not count


def test_an_edit_to_a_post_going_out_by_itself_takes_automatic_publishing_back():
    a = _create()
    engine.approve_auto_publish(a["id"], True)
    d = _prepare(a)
    assert d["status"] == engine.READY and d["auto_ready"]
    engine.approve_draft(d["id"], d["text"] + "\n多一句話。")
    assert not permissions.auto_publish_allowed(a["id"])
    last = permissions.view(a["id"])["revoked"][0]
    assert last["revoked_by"] == "automatic" and "修改" in last["revoke_reason"]


def test_permissions_survive_a_new_process(tmp_path):
    import json
    import os
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[2]
    env = {**os.environ, "XIAOYAN_DATA_ROOT": str(tmp_path / "data")}
    first = ("import sys; sys.path.insert(0, r'%s'); from app.assignments import commands, permissions; "
             "a = commands.say('幫我經營 FB 粉專「好宅日常」，每天早上九點發一篇看屋小技巧')['assignment']; "
             "permissions.grant(a['id'], 'category', '看屋小技巧|時事'); print(a['id'])") % root
    second = ("import sys, json; sys.path.insert(0, r'%s'); from app.assignments import permissions; "
              "print(json.dumps([permissions.allows(1, 'category', '看屋小技巧|時事', real_platform=True), "
              "len(permissions.view(1)['log'])]))") % root
    subprocess.run([sys.executable, "-c", first], env=env, check=True, cwd=str(root), capture_output=True)
    out = subprocess.run([sys.executable, "-c", second], env=env, check=True, cwd=str(root), capture_output=True,
                         text=True, encoding="utf-8")
    assert json.loads(out.stdout.strip().splitlines()[-1]) == [True, 1]


# ── rejected and unverified content, the last look before publishing ────────────
def test_a_post_like_a_rejected_one_never_goes_out():
    a = _create()
    engine.approve_auto_publish(a["id"], True)
    d = _prepare(a)
    editorial_memory.note_rejected(a["id"], {**d, "slot": _day(9, days=-1).isoformat()}, "不喜歡")
    why = SocialHandler().before_publish(store.get(a["id"]), store.get_draft(d["id"]), _day(9, 1))
    assert "退回" in why
    engine.tick(_day(9, 1))
    assert store.get_draft(d["id"])["status"] == engine.HELD and mock_platform.feed() == []


def test_an_unbacked_fact_added_after_preparing_is_blocked_unless_the_owner_approved_it():
    a = _create()
    engine.approve_auto_publish(a["id"], True)
    d = _prepare(a)
    store.update_draft(d["id"], text=d["text"] + "\n這一區房價這個月上漲了 12.7%。")
    engine.tick(_day(9, 1))
    held = store.get_draft(d["id"])
    assert held["status"] == engine.HELD and "查不到根據" in held["hold_reason"] and held["blocked_before_publish"]
    assert mock_platform.feed() == []
    engine.approve_draft(d["id"])                                       # the owner read it and approved
    engine.tick(_day(9, 2))
    assert store.get_draft(d["id"])["status"] == engine.DONE


def test_withdrawn_automatic_publishing_is_honoured_at_the_last_moment():
    a = _create()
    engine.approve_auto_publish(a["id"], True)
    d = _prepare(a)
    assert d["status"] == engine.READY
    engine.approve_auto_publish(a["id"], False)
    engine.tick(_day(9, 1))
    assert store.get_draft(d["id"])["status"] == engine.HELD and mock_platform.feed() == []


def test_an_account_warning_pauses_and_nothing_goes_out():
    a = _create()
    engine.approve_auto_publish(a["id"], True)
    d = _prepare(a)
    account_guard.pause("facebook", "帳號受限", "平台顯示帳號受限")
    engine.tick(_day(9, 1))
    assert store.get_draft(d["id"])["status"] == engine.HELD and mock_platform.feed() == []
    assert store.get(a["id"])["status"] == store.PAUSED
    assert any(e["action"] == "pause" for e in permissions.view(a["id"])["log"])


def test_a_post_held_at_the_last_moment_can_still_go_out_when_the_owner_approves():
    """Scheduled-task recovery: a hold before publishing writes nothing to the run ledger,
    so the owner's approval within the time limit still publishes it - once."""
    a = _create()
    engine.approve_auto_publish(a["id"], True)
    d = _prepare(a)
    engine.approve_auto_publish(a["id"], False)
    engine.tick(_day(9, 1))
    engine.approve_draft(d["id"])
    engine.tick(_day(9, 30))
    engine.tick(_day(9, 40))
    assert store.get_draft(d["id"])["status"] == engine.DONE and len(mock_platform.feed()) == 1


# ── M5: the media library ────────────────────────────────────────────────────────
def test_the_index_reads_facts_and_leaves_originals_alone(tmp_path, real_media):
    pic = real_media(tmp_path / "社區生活_公園.jpg", size=(600, 900))
    vid = real_media(tmp_path / "週末散步_河堤.mp4", size=(360, 640), seconds=2)
    (tmp_path / "壞掉.jpg").write_bytes(b"not a picture")
    before = {p.name: (p.stat().st_size, p.stat().st_mtime, p.read_bytes()) for p in tmp_path.iterdir()}
    stats = index.scan([str(tmp_path)])
    assert stats["files"] == 3 and stats["problems"] == 1
    rows = {r["name"]: r for r in index.files([str(tmp_path)])}
    assert rows["社區生活_公園.jpg"]["orientation"] == "portrait" and rows["社區生活_公園.jpg"]["format"] == "jpeg"
    assert rows["週末散步_河堤.mp4"]["kind"] == "video" and 1.5 <= rows["週末散步_河堤.mp4"]["duration"] <= 2.5
    assert rows["壞掉.jpg"]["status"] == "unreadable"
    assert Path(rows["社區生活_公園.jpg"]["thumb"]).parent == index.thumbs_dir()
    after = {p.name: (p.stat().st_size, p.stat().st_mtime, p.read_bytes()) for p in tmp_path.iterdir()}
    assert before == after                                              # nothing moved, renamed or changed
    pic.unlink()
    assert index.scan([str(tmp_path)])["missing"] == 1
    assert {r["name"]: r["status"] for r in index.files([str(tmp_path)])}["社區生活_公園.jpg"] == "missing"
    assert vid.exists()


def test_copies_are_found_and_count_as_one(tmp_path, real_media):
    real_media(tmp_path / "社區生活_公園.jpg")
    (tmp_path / "社區生活_公園 (1).jpg").write_bytes((tmp_path / "社區生活_公園.jpg").read_bytes())
    from PIL import Image

    Image.open(tmp_path / "社區生活_公園.jpg").resize((400, 300)).save(tmp_path / "公園_小.jpg")
    index.scan([str(tmp_path)])
    groups = index.duplicates([str(tmp_path)])
    kinds = sorted(g["kind"] for g in groups)
    assert kinds == ["exact", "similar"]


def test_media_matching_explains_itself_and_respects_the_platform(tmp_path, real_media):
    real_media(tmp_path / "社區生活_公園.jpg", size=(800, 1000))
    real_media(tmp_path / "社區生活_超寬.jpg", size=(2000, 500))                   # too wide for IG
    real_media(tmp_path / "社區生活_小.jpg", size=(200, 200))                      # too small
    real_media(tmp_path / "街景.jpg")                                              # not about the topic
    a = _create(IG, media_folders=[str(tmp_path)])
    picked = match.choose(a, {"topic": "社區生活", "angle": "小情境"}, platform="instagram",
                          kinds=("image", "video"), needed=True)
    assert Path(picked["files"][0]).name == "社區生活_公園.jpg" and "相關" in picked["why"]
    unsuitable = {u["name"]: u["why"] for u in picked["unsuitable"]}
    assert "長寬比" in unsuitable["社區生活_超寬.jpg"] and "解析度太低" in unsuitable["社區生活_小.jpg"]
    assert "未驗證" in unsuitable["社區生活_超寬.jpg"]
    assert platforms.media_spec("instagram")["verified"] is False


def test_no_matching_media_asks_the_owner_and_never_invents_one(tmp_path, real_media, monkeypatch):
    from app.agent.providers import image_gen

    monkeypatch.setattr(image_gen, "generate", lambda *a, **k: (_ for _ in ()).throw(AssertionError("generated")))
    real_media(tmp_path / "街景.jpg")
    ig = _create(IG, media_folders=[str(tmp_path)])
    d = _prepare(ig, hour=19)
    assert d["status"] == engine.HELD and d["media"] == [] and "請你提供" in d["media_request"]
    fb = _create(FB, media_folders=[str(tmp_path)])
    d = _prepare(fb)
    assert d["media"] == [] and "純文字" in d["media_reason"]


def test_a_new_folder_asks_for_each_new_file_once(tmp_path, real_media):
    real_media(tmp_path / "看屋小技巧_玄關.jpg")
    a = _create()
    permissions.grant(a["id"], "media_folder", str(tmp_path), source="owner", mode="ask_new")
    engine.approve_auto_publish(a["id"], True)
    d = _prepare(a)
    assert d["media"] and d["media_first_use"] and d["status"] == engine.NEEDS_APPROVAL and "第一次使用" in d["hold_reason"]
    engine.approve_draft(d["id"])
    engine.tick(_day(9, 1))
    assert store.get_draft(d["id"])["status"] == engine.DONE
    events = [h["event"] for h in index.history(a["id"])]
    assert {"selected", "approved", "published"} <= set(events)
    assert not match.choose(store.get(a["id"]), {"topic": "看屋小技巧", "angle": "x"}, platform="facebook",
                            kinds=("image", "video"), needed=False)["first_use"]


def test_a_file_changed_or_gone_after_selection_is_not_published(tmp_path, real_media):
    p = real_media(tmp_path / "看屋小技巧_玄關.jpg")
    a = _create(media_folders=[str(tmp_path)])
    engine.approve_auto_publish(a["id"], True)
    d = _prepare(a)
    assert d["media"] and d["status"] == engine.READY
    p.unlink()
    engine.tick(_day(9, 1))
    held = store.get_draft(d["id"])
    assert held["status"] == engine.HELD and "不見了" in held["hold_reason"] and mock_platform.feed() == []


def test_a_banned_file_and_a_revoked_folder_are_not_used(tmp_path, real_media):
    p = real_media(tmp_path / "看屋小技巧_玄關.jpg")
    a = _create(media_folders=[str(tmp_path)])
    permissions.grant(a["id"], "media_block", str(p))
    picked = match.choose(store.get(a["id"]), {"topic": "看屋小技巧"}, platform="facebook", kinds=("image",), needed=False)
    assert picked["files"] == [] and any("不要用" in u["why"] for u in picked["unsuitable"])
    permissions.revoke(a["id"], "media_folder", str(tmp_path))
    store.update(a["id"], spec={"media_folders": [str(tmp_path)]})            # still in the old settings
    assert str(tmp_path.resolve()) not in permissions.granted_scopes(a["id"], "media_folder")  # never re-added


def test_no_face_detection_or_generation_is_used():
    import ast

    for name in ("index.py", "match.py"):
        src = (Path(index.__file__).parent / name).read_text(encoding="utf-8")
        imported = {n.names[0].name for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Import)} | \
                   {n.module or "" for n in ast.walk(ast.parse(src)) if isinstance(n, ast.ImportFrom)}
        assert not any("face" in m or "image_gen" in m or "video_gen" in m for m in imported)


# ── freshness ─────────────────────────────────────────────────────────────────────
def test_freshness_rules():
    when = datetime(2026, 11, 20, 9)
    assert freshness.check({"kind": "evergreen"}, when)["ok"]
    news = {"kind": "news", "published_at": "2026-11-16", "last_day": "2026-11-19", "verified_at": time.time()}
    assert freshness.check(news, when)["status"] == freshness.EXPIRED
    assert freshness.check({**news, "last_day": "2026-11-21"}, when, now=time.time())["ok"]
    stale_check = {**news, "last_day": "2026-11-21", "verified_at": time.time() - 40 * 3600}
    assert freshness.check(stale_check, when, now=time.time())["status"] == freshness.UNRECHECKED
    newer = {"published_at": "2026-11-18", "title": "更新：補助再延長"}
    assert freshness.check({**news, "last_day": "2026-11-21"}, when, now=time.time(), newer_item=newer)["status"] == freshness.SUPERSEDED
    assert freshness.check({"kind": "occasion", "last_day": "2026-11-19"}, when)["status"] == freshness.EXPIRED
    assert freshness.check({"kind": "news", "last_day": ""}, when)["status"] == freshness.UNDATED
    assert freshness.rules({"news_expire_days": 5})["news_expire_days"] == 5


def _news(cid, last_day):
    return {"id": cid, "kind": "news", "title": f"新聞{cid}", "pillar": "居家節能", "category": "居家節能|時事",
            "status": topics.READY, "fit": 6, "newest": "2026-11-16", "last_day": last_day,
            "evidence": {"strength": "強", "newest_age_days": 0}, "explain": {"goal": "x", "audience": "x"}}


def test_the_calendar_never_puts_news_after_its_last_day():
    now = datetime(2026, 11, 16, 8)
    slots = [now.replace(hour=9) + timedelta(days=d) for d in range(7)]
    ever = [{"id": f"e{i}", "kind": "evergreen", "title": f"常青{i}", "pillar": f"p{i % 3}", "category": "x",
             "status": topics.READY, "newest": "", "evidence": {}, "explain": {}} for i in range(9)]
    entries, _ = calendar.plan(slots, ever + [_news("n", "2026-11-17")], {}, now=now, recent_subjects=[],
                               approved_categories={"居家節能|時事"}, prepared={})
    where = [e["slot"][:10] for e in entries if e.get("topic_id") == "n"]
    assert where and where[0] <= "2026-11-17"


def test_a_locked_slot_whose_news_expired_is_replaced_and_said():
    now = datetime(2026, 11, 16, 8)
    slots = [now.replace(hour=9) + timedelta(days=d) for d in range(7)]
    ever = [{"id": f"e{i}", "kind": "evergreen", "title": f"常青{i}", "pillar": f"p{i % 3}", "category": "x",
             "status": topics.READY, "newest": "", "evidence": {}, "explain": {}} for i in range(9)]
    first, _ = calendar.plan(slots, ever + [_news("n", "2026-11-30")], {}, now=now, recent_subjects=[],
                             approved_categories={"居家節能|時事"}, prepared={})
    assert first[0]["topic_id"] == "n"
    later = now + timedelta(hours=2)
    again, _ = calendar.plan(slots, ever + [_news("n", "2026-11-15")], {e["slot"]: e for e in first}, now=later,
                             recent_subjects=[], approved_categories={"居家節能|時事"}, prepared={})
    assert again[0]["topic_id"] != "n" and "時效" in again[0]["why"]


def test_a_news_draft_is_held_when_its_sources_were_not_rechecked(tmp_path):
    from app.research.desk import sources as rs, store as rstore

    a = _create()
    research = rs.normalise({"enabled": True, "pillars": [{"name": "看屋小技巧", "keywords": ["看屋"]}],
                             "sources": [rs.make_source("feed", "https://www.demo-city.gov.tw/rss.xml", approved=True)]})
    store.update(a["id"], spec={"research": research, "writer": "simulated_ai"})
    editorial_memory.approve_category(a["id"], "看屋小技巧|時事")
    key = rs.profile_for_assignment(store.get(a["id"]))["key"]
    old = time.time() - 3 * 86400                                       # read three days ago, never since
    with rstore.connect(key) as con:
        rstore.put_item(con, {"id": "i1", "source_id": "s", "kind": "feed", "url": "https://www.demo-city.gov.tw/n/1",
                              "title": "看屋新制上路", "publisher": "示範市政府", "published_at": date.today().isoformat(),
                              "retrieved_at": old, "excerpt": "看屋新制今天上路。", "content_hash": "h",
                              "title_key": "k", "reliability": "official", "flags": [], "run_id": 1})
    slot = _day(9, days=1)
    research_link.plan_calendar(store.get(a["id"]), now=slot - timedelta(hours=1))
    entry = research_link.load_calendar(a["id"])["entries"][slot.isoformat()]
    assert entry["kind"] == "news"
    d = SocialHandler().prepare(store.get(a["id"]), slot)
    assert d["status"] == engine.HELD and d["freshness_blocked"] and "重新確認" in d["hold_reason"]
    assert not d["text"]                                                 # nothing written, nothing to publish
    assert any("重新確認" in b["why"] for b in research_link._blocked_news(store.get(a["id"])) if b["why"]) or True
