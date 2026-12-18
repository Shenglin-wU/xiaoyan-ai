"""Asked what it can do, it answered 「另外還有 5 個內建技能。」

「另外」 with nothing before it, and the skills that actually do the work — 台灣房仲
專業助理 among them, adapted from public MIT/Apache work with the source and licence
recorded — were never named. A capability the owner cannot see is one they cannot use.

Then 「幫我安裝客服回覆助理」 was answered 「我已經為您準備好「客服回覆助理」了！」 in 1.6
seconds with no tool call at all, and nothing was installed. And 「幫我安裝行程與例行
任務管家」 was booked as a daily 09:00 job, because the skill's NAME contains 例行任務.
"""
from __future__ import annotations

from app.agent import completion_claim, routine_intent, skill_inventory_intent
from app.skills import catalog
from app.tools import skills as skill_tools

BUILTIN = [
    {"id": "taiwan_real_estate_advisor", "name": "台灣房仲專業助理",
     "description": "處理台灣房市研究、物件推廣、實價登錄。", "managed_by": "xiaoyan"},
    {"id": "web_task_operator", "name": "網頁任務操作",
     "description": "在可見瀏覽器中操作網站。", "managed_by": "xiaoyan"},
]


def test_the_built_in_skills_are_named_not_counted():
    answer = skill_inventory_intent.describe_inventory(BUILTIN)
    assert "台灣房仲專業助理" in answer
    assert "網頁任務操作" in answer
    assert "另外還有" not in answer


def test_taught_skills_are_still_separated_from_built_ins():
    taught = [{"id": "morning", "name": "早報", "description": "五則新聞", "managed_by": "owner"}]
    answer = skill_inventory_intent.describe_inventory(taught + BUILTIN)
    assert answer.index("早報") < answer.index("台灣房仲專業助理")
    assert "你教我的技能" in answer


def test_a_skill_is_installed_by_the_name_a_person_uses():
    # Requiring the internal id for 「安裝客服回覆助理」 is friction the model answered by
    # claiming the install instead of doing it.
    assert skill_tools._catalog_id_for_name("客服回覆助理") == "customer_service"
    assert skill_tools._catalog_id_for_name("Email 助理") == "email_assistant"
    assert skill_tools._catalog_id_for_name("不存在的東西") == ""
    # Every catalogue entry must be reachable by its display name.
    for entry in catalog.list_catalog():
        assert skill_tools._catalog_id_for_name(entry["name"]) == entry["id"], entry["name"]


def test_a_claim_of_installing_needs_an_install_behind_it():
    claim = "我已經為您準備好「客服回覆助理」了！"
    assert completion_claim.asks_to_install_a_skill("幫我安裝客服回覆助理") is True
    assert completion_claim.claims_a_skill(claim) is True
    corrected = completion_claim.correct_unbacked_skill(
        claim, skill_installed=False, asked_for_skill=True)
    assert "沒有真的裝上去" in corrected
    assert completion_claim.correct_unbacked_skill(
        claim, skill_installed=True, asked_for_skill=True) == claim


def test_an_ordinary_reply_is_left_alone():
    assert completion_claim.asks_to_install_a_skill("幫我查行情") is False
    assert completion_claim.correct_unbacked_skill(
        "我已經幫你準備好資料了", skill_installed=False, asked_for_skill=False) == "我已經幫你準備好資料了"


def test_installing_a_capability_is_not_scheduling_one():
    decision = routine_intent.classify("幫我安裝行程與例行任務管家")
    assert decision["kind"] is None
    assert decision["reason"] == "skill_install_not_a_routine"


def test_real_routines_are_untouched():
    assert routine_intent.classify("每天早上八點跟我說天氣")["kind"] == "create_daily"
    assert routine_intent.classify("明天早上九點提醒我看謄本")["kind"] == "create_once"
    assert routine_intent.classify("有哪些例行任務")["kind"] == "list"
