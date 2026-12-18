"""Before filling a real post (2026-12-13, step 2 after option A): a draft may have line breaks,
what the composer holds is read back line by line and with its emoji, and an emoji typed key by
key is not dropped. Offline: stand-in screens and a stand-in for Windows' SendInput."""

from __future__ import annotations

import pytest

from app.social import observation
from app.social import page_composer as pc

POST = "週末看屋小提醒 🏠" + chr(10) + "1. 打開水龍頭聽排水" + chr(10) + "2. 看天花板有沒有水漬 👀"


def _composer_with(inside: list[dict], value=None) -> list[dict]:
    els = [{"role": "window", "name": "建立貼文", "bounds": [400, 100, 901, 529], "runtime_id": "D1", "dialogs": []},
           {"role": "edit", "name": "在想些什麼？", "bounds": [416, 240, 885, 380], "dialogs": ["D1"],
            **({"value": value} if value is not None else {})}]
    for e in inside:
        els.append({**e, "dialogs": ["D1"]})
    return [{**e, "ref": f"r{i}"} for i, e in enumerate(els)]


# ── the draft the owner writes ───────────────────────────────────────────────
def test_a_draft_may_have_line_breaks_but_not_tabs_or_control_characters():
    assert observation.draft_problem(POST) == ""
    assert observation.draft_problem("第一行" + chr(13) + chr(10) + "第二行") == ""
    assert observation.normal_draft("a" + chr(13) + chr(10) + "b" + chr(13) + "c") == "a" + chr(10) + "b" + chr(10) + "c"
    assert "控制字元" in observation.draft_problem("有" + chr(9) + "定位")
    assert "控制字元" in observation.draft_problem("鈴" + chr(7))
    assert "行數" in observation.draft_problem(chr(10).join(["行"] * (observation.DRAFT_MAX_LINES + 1)))
    assert observation.DRAFT_MAX_CHARS == 63206 and observation.draft_problem("字" * 5000) == ""
    assert "太長" in observation.draft_problem("字" * (observation.DRAFT_MAX_CHARS + 1))


# ── reading it back ──────────────────────────────────────────────────────────
def test_a_field_that_reports_its_value_with_line_breaks_is_exact():
    got = pc.fill_state(_composer_with([], value=POST), POST)
    assert got["verdict"] == "in_the_box" and got["exact_match"] and got["line_breaks_read"] is True


def test_paragraphs_read_as_separate_pieces_keep_their_line_breaks_and_emoji_pictures():
    lines = POST.split(chr(10))
    inside = [{"role": "text", "name": "週末看屋小提醒 ", "bounds": [430, 250, 560, 270]},
              {"role": "image", "name": "🏠", "bounds": [562, 250, 580, 270]},
              {"role": "text", "name": lines[1], "bounds": [430, 274, 700, 294]},
              {"role": "text", "name": "2. 看天花板有沒有水漬 ", "bounds": [430, 298, 640, 318]},
              {"role": "image", "name": "👀", "bounds": [642, 298, 660, 318]}]
    got = pc.fill_state(_composer_with(inside), POST)
    assert got["verdict"] == "in_the_box", got


def test_every_character_there_but_no_line_breaks_read_is_said_as_such():
    flat = POST.replace(chr(10), "")
    got = pc.fill_state(_composer_with([], value=flat), POST)
    assert got["verdict"] == "in_the_box_line_breaks_not_read" and got["exact_match"] is False
    assert got["line_breaks_read"] is False


def test_a_missing_emoji_is_not_called_a_match():
    got = pc.fill_state(_composer_with([], value=POST.replace("👀", "")), POST)
    assert got["verdict"] == "in_the_box_with_other_text" or got["verdict"] == "not_in_the_box"
    assert not got["exact_match"]


def test_a_picture_that_is_not_an_emoji_is_not_read_as_text():
    assert not pc._is_emoji_picture({"role": "image", "name": "大頭貼"})
    assert not pc._is_emoji_picture({"role": "text", "name": "🏠"})
    assert pc._is_emoji_picture({"role": "image", "name": "👨‍👩‍👧"})


# ── typing key by key ────────────────────────────────────────────────────────
def test_an_emoji_typed_key_by_key_goes_as_its_two_halves(monkeypatch):
    from app.desktop.drivers import keyboard
    from app.runtime import input_gate

    real = keyboard._structs()
    sent: list[list[int]] = []

    class U:
        @staticmethod
        def SendInput(n, arr, size):
            sent.append([arr[i].u.ki.wScan for i in range(n)])
            return n

    monkeypatch.setattr(keyboard, "_AVAILABLE", True)
    monkeypatch.setattr(keyboard, "_structs", lambda: (real[0], real[1], real[2], U))
    monkeypatch.setattr(input_gate, "dispatch", lambda kind, what, fn, sent_ok=None: sent_ok(fn()))
    n, stopped = keyboard.send_text_guarded("家🏠")
    assert (n, stopped) == (2, "")
    assert sent[0] == [ord("家"), ord("家")]
    assert sent[1] == [0xD83C, 0xDFE0, 0xD83C, 0xDFE0]          # 🏠 = U+1F3E0: high, low (down), high, low (up)


# ── a wall is looked for in what the page says, not in the words just typed ───
WORDY = "遇到這些立刻停：出現登入、驗證碼、兩步驟驗證就停" + chr(10) + "一定不會發文"


def _filled_look(extra_text: str = "") -> dict:
    els = _composer_with([{"role": "text", "name": WORDY.split(chr(10))[0], "bounds": [430, 250, 880, 270]},
                          {"role": "text", "name": "一定不會發文", "bounds": [430, 274, 600, 294]}])
    return {"url": "https://www.facebook.com/profile.php?id=1", "elements": els,
            "text": "建立貼文" + chr(10) + WORDY + chr(10) + extra_text}


def test_the_drafts_own_verification_words_are_not_a_wall():
    from app.social import recognize

    before = recognize.recognize(_filled_look(), {})
    assert before["challenges"]          # what happened on 2026-12-13 (a security check there)
    after = recognize.recognize(pc.without_own_words(_filled_look(), WORDY), {})
    assert not after["challenges"]


def test_a_real_verification_page_after_typing_is_still_a_wall():
    from app.social import recognize

    real = _filled_look("為了保護你的帳號，請輸入我們傳送到你手機的驗證碼完成兩步驟驗證")
    after = recognize.recognize(pc.without_own_words(real, WORDY), {})
    assert after["challenges"]


def test_without_own_words_leaves_the_rest_of_the_page_alone():
    look = _filled_look("其他頁面文字")
    got = pc.without_own_words(look, WORDY)
    assert "其他頁面文字" in got["text"] and "兩步驟驗證" not in got["text"]
    assert any(e.get("name") == "在想些什麼？" for e in got["elements"])


LONG = ("會保留：只留在這台電腦，讀完即刪" + chr(10) + "一定不會：發文、上傳、切換身分" + chr(10)
        + "遇到這些立刻停：出現登入、驗證碼、兩步驟驗證或帳號警告；頁面不是同意的那個網址")


def _joined_look(extra: str = "") -> dict:
    """How the page shows a long draft: its lines joined with spaces, split elsewhere, and as one
    text control holding two lines at once (the 4th live try, 2026-12-13)."""
    joined = LONG.replace(chr(10), " ")
    els = _composer_with([{"role": "text", "name": joined[:30], "bounds": [430, 250, 880, 270]},
                          {"role": "text", "name": joined[30:], "bounds": [430, 274, 880, 294]}],
                         value=LONG)
    return {"url": "https://www.facebook.com/profile.php?id=1", "elements": els,
            "text": "建立貼文" + chr(10) + joined[:25] + chr(10) + joined[25:] + chr(10) + extra}


def test_a_long_draft_shown_joined_and_split_is_still_its_own_words():
    from app.social import recognize

    assert recognize.recognize(_joined_look(), {})["challenges"]
    assert not recognize.recognize(pc.without_own_words(_joined_look(), LONG), {})["challenges"]


def test_a_real_wall_beside_a_long_draft_is_still_seen():
    from app.social import recognize

    real = _joined_look("請輸入我們傳送到你手機的 6 位數驗證碼，以完成兩步驟驗證並確認是你本人")
    assert recognize.recognize(pc.without_own_words(real, LONG), {})["challenges"]


def test_a_wall_that_stays_is_recorded_with_where_it_was_seen():
    real = _joined_look("請輸入我們傳送到你手機的 6 位數驗證碼，以完成兩步驟驗證並確認是你本人")
    ev = pc.wall_evidence(pc.without_own_words(real, LONG), LONG)
    assert ev["checkpoint"]["checkpoint"] and ev["lines"]
    row = ev["lines"][0]
    assert row["source"] == "text" and row["line_in_draft"] is False and len(row["near"]) <= 30


def test_a_draft_line_the_page_changed_a_little_is_still_its_own_words():
    """The 5th live try: the last draft line ended in digits, and the page showed that line a
    little differently (134 characters, not a piece of the draft) - it still read as a wall."""
    from app.social import recognize

    draft = LONG + "4651987987/79798788999999"
    shown = LONG.replace(chr(10), " ")[:-6] + " 4651987987 / 79798788999999 連結"
    look = {"url": "https://www.facebook.com/profile.php?id=1", "elements": _composer_with([], value=draft),
            "text": "建立貼文" + chr(10) + shown}
    assert recognize.recognize(look, {})["challenges"]
    assert not recognize.recognize(pc.without_own_words(look, draft), {})["challenges"]
    real = {**look, "text": look["text"] + chr(10) + "請輸入傳送到你手機的驗證碼，完成兩步驟驗證"}
    assert recognize.recognize(pc.without_own_words(real, draft), {})["challenges"]


def _structured_look(inside_name: str, page_extra: str = "", extra_els=()) -> dict:
    """The composer read by the accessibility tree: what the field shows is a control inside it."""
    els = _composer_with([{"role": "group", "name": inside_name, "bounds": [430, 250, 880, 300]}, *extra_els])
    return {"url": "https://www.facebook.com/profile.php?id=1", "elements": els, "containment": "ancestry",
            "text": "建立貼文" + chr(10) + inside_name + chr(10) + page_extra}


def test_whatever_the_field_shows_is_never_a_wall_however_the_page_changed_it():
    from app.social import recognize

    draft = "遇到這些就停：出現驗證碼或兩步驟驗證"
    shown = "停：兩步驟驗證 www.example.com 驗證碼 #標籤"       # shares no six characters with the draft
    look = _structured_look(shown)
    assert recognize.recognize(look, {})["challenges"]
    assert not recognize.recognize(pc.without_own_words(look, draft), {})["challenges"]


def test_a_wall_outside_the_field_is_still_seen_and_a_short_button_word_is_kept():
    from app.social import recognize

    draft = "遇到這些就停：出現驗證碼或兩步驟驗證，按登入"
    wall = {"role": "text", "name": "請輸入傳送到你手機的驗證碼，完成兩步驟驗證", "bounds": [300, 600, 900, 630],
            "dialogs": ["D9"]}
    look = _structured_look("遇到這些就停：出現驗證碼或兩步驟驗證，按登入", wall["name"], [wall])
    assert recognize.recognize(pc.without_own_words(look, draft), {})["challenges"]
    signin = {"role": "button", "name": "登入", "bounds": [300, 650, 400, 680], "dialogs": []}
    got = pc.without_own_words(_structured_look(draft, "", [signin]), draft)
    assert any(e.get("name") == "登入" for e in got["elements"])


def test_the_model_is_shown_only_the_start_of_a_long_field():
    from app.browser import page_accessibility_service as pas

    post = "長文" * 5000
    groups, *_ = pas.group_elements([{"ref": "a", "role": "edit", "name": "在想些什麼？", "value": post,
                                  "bounds": [0, 0, 10, 10]}])
    shown = [i for g in groups.values() if isinstance(g, list) for i in g if i.get("ref") == "a"][0]["value"]
    assert len(shown) < 400 and shown.endswith("（共 10000 字）")
    assert pas.shown_value("短的") == "短的"
