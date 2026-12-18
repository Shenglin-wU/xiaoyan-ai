from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.agent import user_memory
from app.db import database


@pytest.fixture(autouse=True)
def _clean_memory():
    database.clear_user_memories()
    database.set_setting("user_default_region", None)
    yield
    database.clear_user_memories()
    database.set_setting("user_default_region", None)


def test_extract_home_region():
    p = user_memory.extract("我住在桃園市楊梅區，幫我查附近房價")
    facts = {(f["kind"], f["key"]): f["value"] for f in p["facts"]}
    assert facts[("profile", "home_region")] == "桃園市楊梅區"


def test_extract_name_narrow():
    assert any(f["key"] == "name" and f["value"] == "建宏"
               for f in user_memory.extract("我叫建宏")["facts"])
    assert not user_memory.extract("我是來問問題的")["facts"]


def test_extract_habit_and_preference():
    hab = user_memory.extract("我習慣用 Edge 瀏覽器")["facts"]
    assert any(f["kind"] == "habit" and f["value"] == "Edge 瀏覽器" for f in hab)
    pref = user_memory.extract("我喜歡簡短的回覆")["facts"]
    assert any(f["kind"] == "preference" and f["value"] == "簡短的回覆" for f in pref)


def test_extract_common_tools_memory_entry():
    facts = user_memory.extract("我常用網站是 ChatGPT、YouTube、Google Drive")["facts"]
    assert any(f["kind"] == "habit" and f["key"] == "common_tools"
               and "ChatGPT" in f["value"] for f in facts)


def test_explicit_remember():
    p = user_memory.extract("記住 我的車牌是 ABC-1234")
    assert any(f["source"] == "explicit" for f in p["facts"])


def test_secret_is_refused_not_stored():
    p = user_memory.extract("記住 我的密碼是 hunter2")
    assert p["facts"] == []
    assert p["refused"]


def test_id_like_value_refused():
    assert user_memory._looks_secret("A123456789")
    assert user_memory._looks_secret("1234567890123456")
    assert not user_memory._looks_secret("楊梅區")


def test_forget_command_targets_key():
    p = user_memory.extract("忘記我的名字")
    assert {"kind": "profile", "key": "name"} in p["forget"]
    assert p["facts"] == []


def test_clear_all_command():
    assert user_memory.extract("請清除所有記憶")["clear_all"] is True


def test_capture_stores_and_mirrors_region():
    res = user_memory.capture("我住在桃園市楊梅區")
    assert res["stored"]
    assert database.get_setting("user_default_region") == "桃園市楊梅區"
    mems = database.list_user_memories("profile")
    assert any(m["key"] == "home_region" for m in mems)


def test_capture_never_stores_secret():
    user_memory.capture("我的密碼是 superSecret99")
    assert database.list_user_memories() == []


def test_restated_fact_bumps_mention_count_not_duplicate():
    user_memory.capture("我住在台北市大安區")
    user_memory.capture("我住在台北市大安區")
    homes = [m for m in database.list_user_memories("profile") if m["key"] == "home_region"]
    assert len(homes) == 1
    assert homes[0]["mention_count"] >= 2


def test_forget_deletes_and_clears_region_setting():
    user_memory.capture("我住在新竹市東區")
    assert database.get_setting("user_default_region")
    user_memory.capture("忘記我家在哪")
    assert not any(m["key"] == "home_region" for m in database.list_user_memories())
    assert database.get_setting("user_default_region") is None


def test_clear_all_also_clears_region_setting():
    user_memory.capture("我住在桃園市楊梅區")
    assert database.get_setting("user_default_region")
    user_memory.capture("請清除所有記憶")
    assert database.list_user_memories() == []
    assert database.get_setting("user_default_region") is None


def test_recall_includes_profile_always():
    user_memory.capture("我叫小明")
    note = user_memory.recall("幫我寫一封信")
    assert "小明" in note
    assert "長期記憶" in note


def test_recall_empty_when_no_memory():
    assert user_memory.recall("隨便問個問題") == ""


def test_select_relevant_matches_value_in_message():
    mems = [{"kind": "entity", "key": "x", "value": "媽媽"},
            {"kind": "fact", "key": "y", "value": "不相關"}]
    chosen = user_memory.select_relevant("幫我打給媽媽", mems, limit=8)
    assert any(m["value"] == "媽媽" for m in chosen)


def _client() -> TestClient:
    from app.main import create_app

    return TestClient(create_app())


def test_api_list_add_delete_clear():
    c = _client()
    assert c.get("/api/memory").json()["memories"] == []

    added = c.post("/api/memory", json={"kind": "fact", "value": "喜歡喝美式咖啡"}).json()
    assert added["ok"] and added["memory"]["value"] == "喜歡喝美式咖啡"
    mid = added["memory"]["id"]

    listed = c.get("/api/memory").json()["memories"]
    assert any(m["id"] == mid for m in listed)

    assert c.delete(f"/api/memory/{mid}").json()["ok"] is True
    assert c.get("/api/memory").json()["memories"] == []


def test_api_refuses_secret_value():
    c = _client()
    r = c.post("/api/memory", json={"value": "我的 api key 是 sk-abc123456789"}).json()
    assert r["ok"] is False and r["reason"] == "refused_secret"
