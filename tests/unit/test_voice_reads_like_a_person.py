"""What the voice actually says, from real replies of the live rounds.

Every spoken path (web, orb, voice standby) goes through to_speakable; these were
the replies it read out wrong: markdown stars, full paths, a 251-item listing, a
sentence ending on 「如下：」, and file names with the assistant's name swapped in.
"""

from __future__ import annotations

from app.agent import voice_response_planner as v


def say(text, **kw):
    return v.to_speakable(text, assistant_name=kw.pop("name", "Friday"), user_title="", **kw)


def test_markdown_is_not_read_aloud():
    spoken = say("B 欄分數的總和是 **319** 分。")
    assert "*" not in spoken and "319" in spoken


def test_a_path_is_read_as_the_file_or_folder_it_names():
    spoken = say("已合併完成，檔案儲存在：`C:\\Users\\example\\Documents\\sheets-dd9b\\合併.xlsx`。")
    assert "合併.xlsx" in spoken and "C:" not in spoken and "Users" not in spoken
    assert "下載資料夾" in say("已打開 C:\\Users\\example\\Downloads 了。")


def test_a_long_list_is_counted_not_read():
    listing = "您的下載資料夾有 251 個項目：\n" + "\n".join(
        f"{i}. [資料夾] 檔案{i}" for i in range(1, 252)) + "\n要看哪一個，跟我說檔名。"
    spoken = say(listing)
    assert "251 個項目，清單在畫面上" in spoken and "檔案3" not in spoken and "[" not in spoken
    assert "共 3 項，清單在畫面上" in say("找到這些：1. 甲 2. 乙 3. 丙")
    assert "「「" not in say("在「C:\\Users\\example\\Downloads\\photos-1」有 3 個項目。")
    two = say("有兩個狀況：1. 印表機卡單。2. 記憶體偏高。")
    assert "印表機" in two, "a short list is still said"


def test_a_sentence_ending_on_a_colon_points_to_the_screen():
    spoken = say("總共要付 8,400 元。明細如下：\n- 影印紙 7,000 元\n- 原子筆 1,200 元")
    assert spoken.endswith("在畫面上。") and "如下：" not in spoken


def test_file_names_keep_their_letters_but_a_leaked_name_is_corrected():
    spoken = say("已經存到文件資料夾的 xiaoyan-learn-fd9d.txt 了。")
    assert "xiaoyan-learn-fd9d.txt" in spoken
    assert say("我是小言，已經做好了。").startswith("我是Friday")
    assert "小研究" in say("這是一個小研究。"), "a homophone of the wake word is an ordinary word"


def test_times_dates_and_ranges_are_said_the_spoken_way():
    assert "12點59分" in say("現在是 12:59。")
    assert "7點" in say("明天早上 07:00 提醒你帶傘。")
    assert "2026年9月12日" in say("今天是 2026/09/12，星期六。")
    assert "25到31.5度" in say("氣溫 25–31.5°C。")
    assert "9/16" in say("9/16 下午有會議。"), "ambiguous 9/16 is left alone"
