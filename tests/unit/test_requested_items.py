"""What the owner listed vs what the turn typed (a Google Form ended five times half done)."""

from __future__ import annotations

from app.agent import loop, requested_items as r

FORM = ("幫我設個GOOGLE表單 我要收集社區想參加 2026歲末聖誕派對的名單 需要人可以 "
        "輸入社區名子、戶別、參加小朋友姓名、家長姓名、家長電話、備註等")


def test_the_listed_fields_are_read_from_the_owners_sentence():
    assert r.listed_items(FORM) == ["社區名子", "戶別", "參加小朋友姓名", "家長姓名", "家長電話", "備註"]


def test_no_list_no_items():
    assert r.listed_items("幫我查明天台北的天氣") == []
    assert r.listed_items("打開 YouTube，我要看最新新聞") == []


def test_what_is_still_missing():
    items = r.listed_items(FORM)
    assert r.missing(items, ["社區名稱", "戶別", "參加小朋友姓名", "家長姓名"]) == ["家長電話", "備註"]
    assert r.missing(items, ["社區名稱", "戶別", "參加小朋友姓名", "家長姓名", "家長電話", "備註"]) == []


def test_one_shared_word_does_not_count_as_done():
    assert r.missing(["小朋友姓名", "家長姓名"], ["小朋友姓名"]) == ["家長姓名"]


def test_the_first_item_keeps_the_request_words():
    items = r.listed_items("幫我買牛奶、雞蛋、吐司")
    assert r.missing(items, ["牛奶 雞蛋 吐司"]) == []


def test_the_loop_checks_the_listed_items():
    import inspect

    src = inspect.getsource(loop._drive)
    assert "requested_items.missing" in src and "_ITEMS_NUDGE" in src
    assert "{left}" in loop._ITEMS_NUDGE


def test_a_resumed_turn_reads_the_typing_back():
    gemini = [{"role": "user", "parts": [{"text": FORM}]},
              {"role": "model", "parts": [{"functionCall": {"name": "browser_type",
                                                             "args": {"text": "社區名稱"}}}]}]
    claude = [{"role": "user", "content": [{"type": "text", "text": FORM}]},
              {"role": "assistant", "content": [{"type": "tool_use", "name": "browser_type",
                                                  "input": {"text": "戶別"}}]}]
    openai = [{"role": "user", "content": FORM},
              {"role": "assistant", "tool_calls": [{"function": {
                  "name": "desktop_type_text", "arguments": "{\"text\": \"家長姓名\"}"}}]}]
    assert r.typed_in(gemini, loop._TYPING_TOOLS) == ["社區名稱"]
    assert r.typed_in(claude, loop._TYPING_TOOLS) == ["戶別"]
    assert r.typed_in(openai, loop._TYPING_TOOLS) == ["家長姓名"]


# ---- clauses of a spoken sentence are not items (installed log, 2026-11-10) -----------

import pytest as _pytest

from app.agent import requested_items as _ri


@_pytest.mark.parametrize("said", [
    "你幫我開個粉專吧，這專業有你，你自己設定，本市專業，名字你自己設定",
    "對，我確定，決定建立，可以的",
    "不是不是，是你之前好像有來電，我不知道",
    "那可以啊，可以啊，請問您什麼時候",
    "我放音樂吧，我今天，我今天心情不好",
    "今天先這樣，沒事了你先去休息吧，明天再繼續",
])
def test_a_sentence_with_commas_between_its_clauses_lists_nothing(said):
    """The turn typed a page name, so the model was told 「對」「我確定」「決定建立」「可以的」
    had not been filled in yet."""
    assert _ri.listed_items(said) == []


@_pytest.mark.parametrize("said,items", [
    ("幫我設個表單 需要人可以 輸入社區名子、戶別、參加小朋友姓名、家長姓名、家長電話、備註等",
     ["社區名子", "戶別", "參加小朋友姓名", "家長姓名", "家長電話", "備註"]),
    ("幫我做一個表單 要填姓名，戶別，參加人數，聯絡電話，備註", ["姓名", "戶別", "參加人數", "聯絡電話", "備註"]),
    ("表單要有你的姓名、你的電話、你的地址", ["你的姓名", "你的電話", "你的地址"]),
])
def test_things_to_fill_in_are_still_a_list(said, items):
    assert _ri.listed_items(said) == items


def test_where_the_result_goes_is_not_something_to_type():
    items = _ri.listed_items("打開記事本，輸入「小言操作測試 123」，然後存到桌面，檔名叫 test.txt")
    assert _ri.missing(items, ["小言操作測試 123"]) == []
