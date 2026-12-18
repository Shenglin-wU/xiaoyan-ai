"""The presentation layer may remove internals; it may never damage the content.

The jargon scrub replaced substrings (「refer」 lost its ref, `config.json` its json,
「the weather」 became 「the 這個動作」), and the formatter flattened code, ate `*`
and `__dunder__`, dropped a real last line that began with 好的, cut URLs at `?`,
threw away link addresses and counted arrows as emoji.
"""

from __future__ import annotations

from app.agent import response_composer as rc
from app.agent import response_formatter as rf
from app.agent import voice_response_planner as vp

ENGLISH = "Please refer to the reference guide. We prefer a full refund; the weather is nice."


def test_ordinary_english_survives_the_scrub():
    assert rc.sanitize(ENGLISH) == ENGLISH
    assert "refer to the reference guide" in rf.format_reply(ENGLISH)["display_text"]
    spoken = vp.to_speakable(ENGLISH)
    assert "refer to the reference guide" in spoken and "the weather is nice" in spoken


def test_urls_and_file_names_are_never_scrubbed():
    for text in ("設定在 config.json?ref=main 這裡", "檔案是 reference_list.xlsx",
                 "看 https://x.com/a?ref=main&json=1 這頁", "清單在 file_list.txt 裡"):
        assert rc.sanitize(text) == text
        assert rf._clean_preserving_newlines(text) == text


def test_internal_tokens_still_go():
    cleaned = rc.sanitize("點擊 [ref=e12] 的按鈕，data-xiaoyan-ref=\"x3\" 沒有反應，stale_element_ref")
    for bad in ("ref", "e12", "data-xiaoyan-ref", "stale_element_ref"):
        assert bad not in cleaned
    assert "點擊" in cleaned and "的按鈕" in cleaned


def test_a_word_named_like_a_tool_is_scrubbed_only_as_a_tool():
    assert "weather" not in rc.sanitize("我用 weather 查了一下")
    assert rc.strip_tool_names("the weather is nice") == "the weather is nice"
    assert rc.strip_tool_names("天氣（weather）") == "天氣（weather）"


def test_code_blocks_are_kept_verbatim():
    code = "# 計算平均\ndef avg(xs):\n    return sum(xs) / len(xs)  # __init__ 3 * 4 * 5"
    out = rf.format_reply("程式如下：\n\n```python\n" + code + "\n```\n\n這樣就好。")
    blocks = [b for b in out["content_blocks"] if b.get("code")]
    assert len(blocks) == 1 and blocks[0]["text"] == code
    assert blocks[0]["language"] == "python"
    assert not any(b["type"] == "heading" for b in out["content_blocks"])
    assert code in out["display_text"] and "python" not in out["display_text"]
    assert "程式如下" in out["speakable_text"]          # code is not read aloud


def test_emphasis_is_stripped_only_where_it_is_emphasis():
    text = rf._strip_inline_md("算式 3 * 4 * 5 = 60，`__init__` 與 __init__ 與 2**10，**重點**、*斜體*")
    assert "3 * 4 * 5" in text and text.count("__init__") == 2 and "2**10" in text
    assert "重點" in text and "**" not in text.replace("2**10", "")
    assert "*斜體*" not in text and "斜體" in text


def test_a_real_line_starting_with_haode_is_kept():
    answer = "我幫你找了幾家。\n好的咖啡廳有：木子咖啡、山小孩、晨光"
    assert "好的咖啡廳有：木子咖啡、山小孩、晨光" in rf.format_reply(answer)["display_text"]
    # ...while a reflexive sign-off still goes
    assert rf.format_reply("完成了。\n好的，有需要再跟我說！")["display_text"] == "完成了。"


def test_urls_are_not_split_and_links_keep_their_address():
    long = ("這裡整理了一段很長的說明，" * 8 + "請看 https://example.com/search?q=a&b=2 這一頁。"
            "還有 [官方文件](https://docs.python.org/3/?q=1) 可以參考！")
    display = rf.format_reply(long)["display_text"]
    assert "https://example.com/search?q=a&b=2" in display
    assert "官方文件 https://docs.python.org/3/?q=1" in display


def test_arrows_are_not_emoji():
    out = rf.format_reply("流程：A → B → C ⇒ D ✨✨")["display_text"]
    assert out.count("→") == 2 and "⇒" in out
    assert out.count("✨") == 1                     # the emoji cap still applies
