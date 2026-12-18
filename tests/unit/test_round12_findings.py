"""Round 12 (precision): a style taken back must replace the one it takes back.

「以後回答我都用英文」 was kept as the reply style; 「算了，還是用中文回答我」 named no 以後
and 中文 was not a style word, so it changed nothing and English stayed.
"""

from __future__ import annotations

from app.agent import user_memory


def _style(text):
    return [f["value"] for f in user_memory.extract(text)["facts"] if f["key"] == "reply_style"]


def test_taking_the_language_back_is_not_a_stop():
    from app.agent import interrupt_intent

    assert interrupt_intent.classify("算了，還是用中文回答我").get("kind") != interrupt_intent.CANCEL
    assert interrupt_intent.classify("算了").get("kind") == interrupt_intent.CANCEL


def test_a_full_date_in_a_spreadsheet_is_a_date():
    from datetime import date

    from app.tools import office

    assert office._cell("2026/9/1") == date(2026, 9, 1)
    assert office._cell("2026-09-07") == date(2026, 9, 7)
    assert office._cell("9/1") == "9/1", "no year, no guess"
    assert office._cell("2026/13/1") == "2026/13/1", "not a real date"
    assert office._cell("150") == 150


def test_one_language_sentence_is_one_preference():
    facts = user_memory.extract("以後回答我都用英文")["facts"]
    assert [f["key"] for f in facts] == ["reply_style"], facts


def test_a_kept_reply_language_outranks_the_chinese_default():
    note = user_memory.recall_note([{"kind": "preference", "key": "reply_style",
                                     "value": "以後回答我都用英文"}])
    assert "都用英文回答" in note and "優先於" in note
    assert user_memory.reply_language([{"key": "reply_style", "value": "還是用中文回答我"}]) == ""
    assert user_memory.reply_language([{"key": "reply_style", "value": "不要用英文了"}]) == ""


def test_an_english_reply_the_user_asked_for_is_not_translated_back(monkeypatch):
    from app.agent import router

    english = "Taipei 101 is a 508-metre skyscraper shaped like stalks of bamboo."
    called = []
    monkeypatch.setattr(router, "_zh_translator", lambda: (lambda t: called.append(t) or "台北101"))

    env = {"display_text": english, "friendly_message": english}
    monkeypatch.setattr(router.database, "list_user_memories",
                        lambda: [{"kind": "preference", "key": "reply_style", "value": "以後回答我都用英文"}])
    router._force_zh_hant(env, asked_text="用一句話介紹台北101")
    assert env["display_text"] == english and not called

    monkeypatch.setattr(router.database, "list_user_memories", lambda: [])
    env = {"display_text": english, "friendly_message": english}
    router._force_zh_hant(env, asked_text="把這句翻成英文：台北101很高")
    assert env["display_text"] == english and not called

    env = {"display_text": english, "friendly_message": english}
    router._force_zh_hant(env, asked_text="用一句話介紹台北101")
    assert env["display_text"] == "台北101", "no English asked for: still made Chinese"


def test_the_keep_it_offer_on_a_direct_route_does_not_crash_the_turn(monkeypatch):
    from app.agent import progress, repetition, router

    monkeypatch.setattr(repetition, "suggestion_for", lambda conv: "要我把它記成一個技能嗎？")
    env = router._with_conv({"status": progress.DONE, "friendly_message": "現在 10:00。",
                             "steps": [], "meta": {"reason": "time_now"}}, "conv-direct")
    assert "記成一個技能" in str(env.get("friendly_message") or env.get("display_text"))


def test_a_header_only_spreadsheet_is_reported_as_an_empty_template(monkeypatch, tmp_path):
    from openpyxl import load_workbook

    from app.tools import office

    target = tmp_path / "記帳.xlsx"
    monkeypatch.setattr(office, "_spreadsheet_target", lambda payload: target)
    r = office._create_spreadsheet({"headers": ["日期", "金額"], "rows": []})
    assert r.success and r.verified
    assert "空白範本" in r.summary and "日期、金額" in r.summary
    assert "rows_read_back:0" in r.verification_evidence
    assert load_workbook(target).active.freeze_panes == "A2"

    r = office._create_spreadsheet({"headers": ["日期", "金額"],
                                    "rows": [["2026/9/1", 0], ["2026/9/2", 5]]})
    assert r.success and "共 2 列資料" in r.summary and "rows_read_back:2" in r.verification_evidence


def test_switching_the_reply_language_back_is_a_reply_style():
    assert _style("以後回答我都用英文")
    back = _style("算了，還是用中文回答我")
    assert back and "中文" in back[0]
    assert _style("改回用中文回覆")
    assert not _style("中文怎麼說？"), "a question is not a preference"
