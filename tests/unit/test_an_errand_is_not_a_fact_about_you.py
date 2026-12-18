"""「幫我做一張 Excel」 was learned as: your job is 「一張 Excel」.

Found by reading what the memory store actually held after a few ordinary turns.
A spreadsheet request had produced two durable facts about who the owner is —
occupation=「一張 Excel」 and work_region=「一張」 — and those get recalled into later
prompts, so 小言 would go on believing them.

Same shape as the fall-through rule the health check already enforces: a pattern
matched, and the match was treated as a positive finding. 我做 opens both the
occupation and the work-region patterns, and _BARE_PLACE accepts ANY two to four
Chinese characters, which is a shape rather than evidence. What separates an
errand from a self-description is the character in front of 我: an errand is handed
over (幫/請/替/麻煩), a fact about yourself is not.

A memory store that invents facts is worse than one that learns nothing, because
the invention is confident and durable.
"""

from __future__ import annotations

import pytest

from app.agent import user_memory


def _facts(message: str) -> list[tuple[str, str]]:
    return [(f["key"], f["value"]) for f in user_memory.extract(message)["facts"]]


@pytest.mark.parametrize("message", [
    "幫我做一張 Excel，記錄這個月的帶看紀錄，欄位要有日期、物件、客戶、結果",
    "請幫我做兩份報表",
    "麻煩你做三個表格",
    "幫我查一下行情",
    "幫我開一個資料夾",
    "叫我做這件事",
])
def test_an_errand_teaches_nothing_about_who_you_are(message):
    assert _facts(message) == [], message


@pytest.mark.parametrize("message, key, value", [
    ("我是房仲", "occupation", "房仲"),
    ("我是做房仲的", "occupation", "房仲"),
    ("我住桃園市楊梅區", "home_region", "桃園市楊梅區"),
    ("我主要跑楊梅", "work_region", "楊梅"),
    ("我負責楊梅區", "work_region", "楊梅區"),
])
def test_actually_telling_it_about_yourself_still_works(message, key, value):
    assert (key, value) in _facts(message), message


def test_one_span_is_one_fact():
    """「我做房仲」 was filed as the job AND as the district he covers."""
    assert _facts("我做房仲") == [("occupation", "房仲")]


def test_a_measure_word_is_never_a_place_or_a_job():
    assert user_memory._place_value("一張") == ""
    assert user_memory._place_value("兩份") == ""
    assert user_memory._occupation_value("一張 Excel") == ""
    assert user_memory._place_value("楊梅區") == "楊梅區"


def test_the_handed_over_test_reads_the_character_in_front():
    text = "幫我做一張"
    assert user_memory._is_handed_over(text, text.index("我")) is True
    assert user_memory._is_handed_over("我做房仲", 0) is False


# --------------------------------------------------------- remembering on request

def _explicit(message: str) -> list[str]:
    return [f["value"] for f in user_memory.extract(message)["facts"]]


@pytest.mark.parametrize("message, value", [
    ("記住我喜歡精簡直接的回答", "我喜歡精簡直接的回答"),
    # 「幫我記」 was its own alternative, and re.search scans left to right, so it
    # matched at 「幫」 before 「記住」 could and the 「住」 leaked into the stored fact.
    ("幫我記住每週五要交報表", "每週五要交報表"),
    ("請記住住院手續要帶健保卡", "住院手續要帶健保卡"),
    ("幫我記一下我兒子叫小明", "我兒子叫小明"),
    ("你要記得我不吃辣", "我不吃辣"),
])
def test_the_whole_verb_stays_out_of_the_remembered_fact(message, value):
    assert _explicit(message) == [value]


def test_a_half_formed_question_is_not_remembered_as_an_answer():
    """A dictated fragment behind 「記住」 became a durable fact about the owner."""
    assert _explicit("記住我們上次學說 它是不是也可以收益然後 會不會 那個") == []
    assert _explicit("記住這個是不是可以用？") == []
    assert _explicit("我記住了") == []


# ------------------------------------------------------------------- unlearning

def test_it_can_unlearn_what_the_rules_would_no_longer_learn():
    """The store could learn and forget on request, but never re-examined what it
    held - so a fact captured by a rule since corrected was believed forever."""
    from app.db import database
    from app.db.models import UserMemory

    database.init_db()
    with database.get_session() as session:
        session.add(UserMemory(kind="profile", key="occupation", value="一張 Excel",
                               source="stated"))
        session.add(UserMemory(kind="profile", key="work_region", value="一張",
                               source="stated"))
        session.add(UserMemory(kind="profile", key="home_region", value="桃園市楊梅區",
                               source="stated"))
        session.add(UserMemory(kind="profile", key="occupation", value="我自己說的",
                               source="explicit"))
        session.commit()

    result = user_memory.drop_unsupported_profile_facts()
    assert result["dropped"] == 2
    assert {i["value"] for i in result["items"]} == {"一張 Excel", "一張"}

    from sqlmodel import select
    with database.get_session() as session:
        left = {(r.key, r.value) for r in session.exec(select(UserMemory)).all()}
    assert ("home_region", "桃園市楊梅區") in left, "a real fact survives"
    assert ("occupation", "我自己說的") in left, (
        "what the owner stated explicitly is not ours to overrule")


def test_unlearning_never_breaks_startup(monkeypatch):
    from app.db import database

    def boom():
        raise RuntimeError("db down")

    # Undone as the test ends: the conftest fixture that clears chat idempotency is torn
    # down before monkeypatch, and its own database call met this broken init_db.
    with monkeypatch.context() as m:
        m.setattr(database, "init_db", boom)
        assert user_memory.drop_unsupported_profile_facts() == {"dropped": 0, "items": [], "default_region": ""}


# ------------------------------------------------------- asking is not telling

@pytest.mark.parametrize("message", [
    "你記得我平常用什麼做表格嗎",
    "你還記得我住哪嗎",
    "你知道我住哪嗎",
    "我平常都用什麼？",
    "你記得我叫什麼嗎",
])
def test_asking_whether_it_remembers_teaches_it_nothing(message):
    """「你記得我平常用什麼做表格嗎」 was stored as the habit 「什麼做表格嗎」.

    The name branch already had this test; every other inferring branch needed it.
    Checking the extracted VALUE cannot catch it - the question mark is in the
    sentence, not in the fragment the pattern captured.
    """
    assert _facts(message) == [], message


@pytest.mark.parametrize("message, key, value", [
    ("我習慣用 Excel", "Excel", "Excel"),
    ("我喜歡精簡的回答", "精簡的回答", "精簡的回答"),
    ("我叫小陳", "name", "小陳"),
])
def test_telling_it_still_teaches_it(message, key, value):
    assert (key, value) in _facts(message), message


def test_one_sentence_does_not_produce_a_fact_and_a_broken_copy_of_it():
    """「我常用的工具是 Excel、Word」 also stored the habit 「的工具是 Excel」."""
    assert _facts("我常用的工具是 Excel、Word") == [
        ("common_tools", "Excel、Word")]


def test_the_statement_test_speaks_traditional_chinese():
    """The rule was written with the SIMPLIFIED 吗 (U+5417); this product's users type
    the traditional 嗎 (U+55CE), so it matched nothing they would ever say."""
    assert user_memory._is_a_statement("什麼做表格嗎") is False
    assert user_memory._is_a_statement("什么做表格吗") is False
    assert user_memory._is_a_statement("我不吃辣") is True
    assert user_memory._is_a_statement("桃園市楊梅區") is True


def test_where_i_live_is_kept_as_the_home_not_as_a_note():
    """「請記住我住X」 is the owner's home, so a later correction can replace it."""
    facts = user_memory.extract("請記住我住楊梅")["facts"]
    assert len(facts) == 1 and facts[0]["key"] == "home_region"
    assert "楊梅" in facts[0]["value"] and not facts[0]["value"].startswith("住")


def test_the_material_of_something_to_write_is_not_about_the_owner():
    """2026-10-06: 「幫我寫一份履歷…：我叫王小明」 made the owner 王小明."""
    from app.agent import user_memory

    for text in ("幫我寫一份履歷，做成 Word：我叫王小明，3年行銷經驗，想應徵社群經理",
                 "幫我寫一段自我介紹，我叫陳大文，住台北，是工程師"):
        assert user_memory.extract(text)["facts"] == [], text
    assert ("name", "李志豪") in [(f["key"], f["value"]) for f in user_memory.extract("我叫李志豪")["facts"]]


def test_an_occupation_has_to_read_like_a_job():
    """2026-10-28: a misheard 「播 YouTube 工作音樂直播」 became 「我是YouTube工作音樂直播」 and
    the owner's occupation."""
    from app.agent import user_memory

    assert user_memory.extract("我是YouTube工作音樂直播")["facts"] == []
    for text, job in (("我是房仲", "房仲"), ("我是退休老師", "退休老師"), ("我是家庭主婦", "家庭主婦"),
                      ("我是做房仲的", "房仲"), ("我是學生", "學生")):
        facts = [(f["key"], f["value"]) for f in user_memory.extract(text)["facts"]]
        assert ("occupation", job) in facts, text
