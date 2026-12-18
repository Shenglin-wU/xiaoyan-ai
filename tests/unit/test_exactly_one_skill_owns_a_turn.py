"""No two skills may claim the same message.

The project settles overlaps at the PRECONDITION layer so the router never has to
break a tie. Each skill's own tests check its own turns, which is exactly why they
cannot see a collision: 「看一下 …\合約.pdf 的重要日期」 was claimed by BOTH
contract_watch and read_document, and only a sweep across the whole registry showed
it. Asking what the dates in a contract are is an analysis of the file, not a request
to have it read out.

This is the sweep, kept as a test so the next skill added has to face it.
"""

from __future__ import annotations

import pytest

from app.agent.skills import registry as skill_registry

B = chr(92)
MESSAGES = [
    "1250萬的房子，貸八成、利率2.1%、30年，月付多少",
    "看一下 C:" + B + "案件" + B + "合約.pdf 的重要日期",
    "教你一個流程叫週報，第一步讀檔，第二步做表",
    "跑我的週報流程",
    "我有哪些流程",
    "每週一提醒我開會",
    "三天後提醒我回王先生",
    "每天九點提醒我吃藥",
    "幫我看一下桌面有哪些 pdf",
    "幫我寫一封開發信給屋主",
    "記住我不吃辣",
    "幫我做一份防詐講義",
    "播周杰倫的稻香",
    "讀 C:" + B + "案件" + B + "報表.xlsx",
    "幫我查一下今天的天氣",
    "這是詐騙簡訊嗎",
    "總價1250萬，自備款要準備多少",
    "教你一個技能叫早報",
]


@pytest.mark.parametrize("message", MESSAGES)
def test_at_most_one_skill_is_eligible(message):
    skill_registry.ensure_loaded()
    names = [s.name for s in skill_registry.eligible_skills(
        message, {"conversation_id": "sweep"})]
    assert len(names) <= 1, f"{message} -> {names}"


@pytest.mark.parametrize("message, owner", [
    ("1250萬的房子，貸八成、利率2.1%、30年，月付多少", "loan_calc"),
    ("看一下 C:" + B + "案件" + B + "合約.pdf 的重要日期", "contract_watch"),
    ("讀 C:" + B + "案件" + B + "報表.xlsx", "read_document"),
    ("跑我的週報流程", "flow_command"),
    ("每週一提醒我開會", "routine_reminder"),
    ("幫我看一下桌面有哪些 pdf", "file_browse"),
    ("播周杰倫的稻香", "youtube_play"),
])
def test_the_right_skill_owns_it(message, owner):
    skill_registry.ensure_loaded()
    names = [s.name for s in skill_registry.eligible_skills(
        message, {"conversation_id": "sweep"})]
    assert names == [owner], f"{message} -> {names}"
