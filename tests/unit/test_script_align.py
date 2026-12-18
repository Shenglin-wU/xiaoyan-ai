"""Subtitles in the words of the script the speaker read, timed to the voice."""

from __future__ import annotations

from app.media import script_align as sa

SCRIPT = "大家好，我是王經理。今天教大家怎麼備份手機照片！第一步，打開設定。"


def _heard(text, step=0.22):
    t, out = 0.0, []
    for ch in text:
        out.append((round(t, 2), round(t + 0.2, 2), ch))
        t += step
    return out


def test_misheard_words_take_the_scripts_and_an_aside_stays():
    r = sa.align(_heard("大家好我是林經裡今天教大家怎麼燒錄手機照片好那我們開始一步打開設定"), SCRIPT)
    lines = [s[2] for s in r["segments"]]
    assert lines[0] == "大家好，我是王經理。" and lines[1] == "今天教大家怎麼備份手機照片！"
    assert "第一步，打開設定。" in lines[2] and "好那我們開始" in lines[2]       # the aside is still shown
    assert r["unscripted"][0][2] == "好那我們開始"


def test_a_skipped_sentence_is_not_shown_and_a_retake_is_reported():
    skipped = sa.align(_heard("大家好我是王經理第一步打開設定"), SCRIPT)
    assert [s[2] for s in skipped["segments"]] == ["大家好，我是王經理。", "第一步，打開設定。"]
    retake = sa.align(_heard("大家好我是王經理今天教大家怎麼今天教大家怎麼備份手機照片第一步打開設定"), SCRIPT)
    # The first take is the script's words said once more: shown as the script, reported as twice.
    assert retake["repeated"] and retake["repeated"][0][2] == "今天教大家怎麼"
    assert not retake["unscripted"]


def test_a_line_heard_again_takes_the_scripts_words_too():
    """A cold open replays a line the film plays again later: the script has it once, so the
    first pass matched only one of them and the hook kept the misheard 「開架13 80萬」."""
    script = "大家好，我是王經理。民生路這間三房，開價一千三百八十萬，每坪二十八萬。下次見！"
    def run(text, t0):
        return [(t0 + i * 0.2, t0 + i * 0.2 + 0.2, ch) for i, ch in enumerate(text)]
    hook = run("民生路這間三房開架", 0.0) + [(1.8, 2.2, "13"), (2.2, 2.6, "80"), (2.6, 2.8, "萬")] \
        + run("每坪28萬", 2.8)
    body = run("大家好我是王經理", 5.0) + run("民生路這間三房開架", 7.0) \
        + [(8.8, 9.2, "13"), (9.2, 9.6, "80"), (9.6, 9.8, "萬")] + run("每坪28萬下次見", 9.8)
    r = sa.align(hook + body, script)
    lines = [s[2] for s in r["segments"]]
    assert lines[0] == lines[2] == "民生路這間三房，開價一千三百八十萬，每坪二十八萬。"
    assert r["segments"][0][0] == 0.0 and r["segments"][2][0] == 7.0
    assert not r["unscripted"] and r["repeated"][0][0] == 0.0


LONG = ("大家好，我是王經理。今天要帶大家看民生路這間三房兩廳的電梯大樓。"
        "這間房子屋齡十二年，權狀三十八坪，有平面車位。客廳採光非常好，下午不會西曬。"
        "廚房是獨立的，還有一個工作陽台可以放洗衣機。主臥室有獨立衛浴，還有一整面的衣櫃。"
        "另外兩間房間都是正常的雙人房，窗戶都面向中庭，非常安靜。"
        "社區有二十四小時的管理員，還有健身房和閱覽室。走路五分鐘就到楊梅火車站，"
        "旁邊就是全聯和傳統市場，生活機能非常方便。"
        "屋主因為工作調動要搬到台中，所以誠意出售。開價一千三百八十萬，每坪大約三十六萬。"
        "有興趣的朋友歡迎跟我聯絡，我可以帶你來現場看。下次見！")
OTHER_TALK = ("今天我想跟大家分享三個省錢的方法第一個是記帳每天把花的錢寫下來第二個是先存後花薪水一進來就先轉走"
              "第三個是少喝手搖飲一個月可以省下兩三千塊這些方法都很簡單重點是要持續做下去大家一起加油")


def test_a_film_that_uses_part_of_a_long_script_is_still_this_talk():
    """A 30-second highlight of a long talk holds a tenth of the script, every word of it
    in the script: it was refused as 「別段的稿」 because the share was counted of the script."""
    r = sa.align(_heard("屋主因為工作調動要搬到台中所以誠意出售開架1380萬每坪大約36萬"), LONG)
    assert r and r["matched"] < 0.3 and r["heard"] >= 0.5
    assert [s[2] for s in r["segments"]] == ["屋主因為工作調動要搬到台中，所以誠意出售。",
                                              "開價一千三百八十萬，每坪大約三十六萬。"]


def test_characters_that_agree_by_chance_do_not_make_it_this_talk():
    assert sa.align(_heard(OTHER_TALK), LONG) == {}
    # Against a short script an unrelated talk matched a quarter of it, a character at a time.
    assert sa.align(_heard(OTHER_TALK), SCRIPT) == {}


def test_a_script_file_that_cannot_be_used_is_named_not_taken_as_the_words(tmp_path):
    gone = str(tmp_path / "講稿.txt")
    assert sa.problem(gone) == "not_found" and sa.read_script(gone) == ""
    old_word = tmp_path / "講稿.doc"
    old_word.write_bytes(b"\xd0\xcf\x11\xe0")
    assert sa.problem(str(old_word)) == "unsupported"
    blank = tmp_path / "空的.txt"
    blank.write_text("  \n", encoding="utf-8")
    assert sa.problem(str(blank)) == "empty"
    real = tmp_path / "稿.txt"
    real.write_text(SCRIPT, encoding="utf-8")
    assert sa.problem(str(real)) == "" and sa.read_script(f'"{real}"') == SCRIPT
    assert sa.problem(SCRIPT) == "" and sa.read_script(SCRIPT) == SCRIPT       # pasted words


def test_the_hook_line_is_quoted_in_the_scripts_words():
    """The cold open's line is said back in the reply and may title the cover: it read
    「民生路這間三房,開架1380萬,每坪」 beside subtitles that said 開價一千三百八十萬."""
    script = "大家好，我是王經理。民生路這間三房，開價一千三百八十萬，每坪二十八萬。下次見！"
    assert sa.as_written("民生路這間三房,開架1380萬,每坪28萬", script) == "民生路這間三房，開價一千三百八十萬，每坪二十八萬"
    assert sa.as_written("今天天氣真的很好我們出去玩", script) == "今天天氣真的很好我們出去玩"   # not in it: as heard
    from app.tools.video import _quoted

    assert _quoted("民生路這間三房，開價一千三百八十萬，每坪二十八萬") == "民生路這間三房，開價一千三百八十萬…"
    assert _quoted("下次見") == "下次見"


def test_a_number_takes_the_time_it_takes_to_say():
    """Gemini's sentences are spread over their characters; 「1380」 is one token and six
    syllables. With one character's share, 「開價」 before it lasted a third of a second."""
    from app.media import cloud_speech

    words = cloud_speech.spread_words([(0.0, 3.0, "開價1380萬")])
    by_text = {w[2].rstrip("，"): (w[0], w[1]) for w in words}
    assert by_text["1380"][1] - by_text["1380"][0] >= 1.8          # most of the sentence is the number
    assert by_text["開"][1] - by_text["開"][0] <= 0.4
    even = cloud_speech.spread_words([(0.0, 3.0, "今天去台南")])
    assert [round(w[1] - w[0], 2) for w in even] == [0.6] * 5       # plain characters: shared evenly, as before


def test_times_come_from_the_voice():
    r = sa.align(_heard("大家好我是王經理今天"), "大家好，我是王經理。今天。")
    first = r["segments"][0]
    assert first[0] == 0.0 and abs(first[1] - (7 * 0.22 + 0.2)) < 0.01


def test_another_talk_is_refused_and_english_words_are_one_token():
    assert sa.align(_heard("今天天氣很好我們去公園散步吃冰淇淋"), SCRIPT) == {}
    r = sa.align([(0, .3, "我們"), (.3, .6, "用"), (.6, 1.0, "Chat"), (1.0, 1.4, "GTP"), (1.4, 1.8, "寫"),
                  (1.8, 2.2, "文案")], "我們用 ChatGPT 寫文案。")
    assert "ChatGPT" in r["segments"][0][2]


def test_a_script_file_is_read(tmp_path):
    from docx import Document

    txt = tmp_path / "講稿.txt"
    txt.write_text(SCRIPT, encoding="utf-8")
    assert sa.read_script(str(txt)) == SCRIPT
    d = Document()
    d.add_paragraph("大家好，我是王經理。")
    d.save(tmp_path / "講稿.docx")
    assert sa.read_script(str(tmp_path / "講稿.docx")) == "大家好，我是王經理。"
    assert sa.read_script("直接貼上的稿子") == "直接貼上的稿子"
