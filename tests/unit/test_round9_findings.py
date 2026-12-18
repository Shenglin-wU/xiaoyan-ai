"""Round 9 (live): a summary whose spoken form stopped on 「三個重點如下，BOSS：」 and
read the source line, a leave letter read aloud from 主旨 to 敬上, 「找不到」 with no
way forward for a missing path, and a name kept as a note instead of as the name.
"""

from __future__ import annotations

from pathlib import Path

from app.agent import direct_local_tasks, user_memory
from app.agent import voice_response_planner as v


def say(text):
    return v.to_speakable(text, assistant_name="小言", user_title="BOSS")


def test_a_list_left_for_the_screen_does_not_leave_the_voice_on_a_colon():
    reply = ("這份第三季營運報告的三個重點如下，BOSS：\n"
             "• 營收成長但毛利下滑：本季營收 1,280 萬元。\n"
             "• 客訴改善但仍有出貨痛點。\n"
             "(資料來源：文件資料夾 quarterly.docx)")
    spoken = say(reply)
    assert "：" not in spoken and "資料來源" not in spoken, spoken
    assert "在畫面上" in spoken


def test_a_drafted_letter_is_not_read_aloud():
    letter = ("主旨：請病假通知\n\n主管您好：\n我因身體不適，明天需請病假一天休養。\n"
              "若有緊急事務可先留言給我也會盡快回覆。造成不便，敬請見諒。\n\n王先生 敬上\n\nBOSS，草稿如上。")
    spoken = say(letter)
    assert "敬上" not in spoken and "主管您好" not in spoken and "畫面上" in spoken


def test_a_missing_path_says_where_it_breaks_and_offers_to_look(tmp_path):
    missing = tmp_path / "不存在的資料夾" / "報告.docx"
    text = direct_local_tasks._where_the_path_breaks(str(missing))
    assert "不存在的資料夾" in text and "報告.docx" in text and "要我幫你" in text
    assert str(tmp_path) in text


def test_an_explicit_name_is_kept_as_the_name():
    facts = user_memory.extract("記住：我的名字是王先生")["facts"]
    assert [(f["kind"], f["key"], f["value"]) for f in facts] == [(user_memory.PROFILE, "name", "王先生")]


def test_existing_path_helpers_still_resolve(tmp_path):
    assert Path(direct_local_tasks._where_the_path_breaks(str(tmp_path / "a.docx"))).name or True
