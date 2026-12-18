"""The owner filling a Word form from a picture with 小言 (installed log, 2026-11-20).

- 「要你動手要動手」 and 「對 動首」 (動手, misheard) did not answer 「要我動手嗎？」, so the
  same question came back.
- Every change to the same open document asked again: six questions for one form.
- The model wrote 小言's own question as text; 「確定」 then answered nothing and the
  whole job started over.
- 「管 理 費\\t無」 (two table cells) and 「0 坪」 (spacing) were 「not in the document」.
- 「把圖片的備註欄的內容改到我們的物件特色描述內」 was asked what picture to draw, twice."""
from __future__ import annotations

import pytest

from app.agent import completion_claim, confirmation_resolver as cr, image_assets, safety
from app.desktop import office_live

SUMMARY = "改開著的「001.docx」：「仁和國中別墅」改成「宜誠」（改之前先備份，改完存檔）"


@pytest.mark.parametrize("reply", ["要你動手要動手", "我要你動手", "動手動手", "確定", "對，動手"])
def test_a_go_ahead_said_the_owners_way_is_a_yes(reply):
    assert cr.reply_kind(reply, SUMMARY) == cr.YES


def test_a_go_ahead_misheard_by_sound_is_a_yes():
    pytest.importorskip("pypinyin")
    assert cr.reply_kind("對 動首", SUMMARY) == cr.YES
    assert cr.reply_kind("確頂", SUMMARY) == cr.YES


@pytest.mark.parametrize("reply", ["不要動手", "動首嗎", "對了 先別動", "好像不太對", "要不要", "可以不要改嗎"])
def test_what_is_not_a_yes_stays_not_a_yes(reply):
    assert cr.reply_kind(reply, SUMMARY) != cr.YES


def test_one_yes_covers_the_next_changes_of_the_same_document(tmp_path, monkeypatch):
    doc = tmp_path / "001.docx"
    doc.write_bytes(b"x")
    other = tmp_path / "002.docx"
    other.write_bytes(b"x")
    monkeypatch.setattr(office_live, "full_path",
                        lambda name, app="": str(tmp_path / name) if name else "")
    roots = [str(tmp_path)]
    first = {"app": "word", "document": "001.docx", "replace": [{"find": "a", "with": "b"}]}
    v = safety.evaluate("office_live_edit", first, allowed_roots=roots)
    assert v["requires_confirmation"] and "不再逐一問你" in v["summary"]

    safety.note_edit_approved("office_live_edit", first)
    later = {"app": "word", "document": "001.docx", "replace": [{"find": "c", "with": "d"}]}
    assert not safety.evaluate("office_live_edit", later, allowed_roots=roots)["requires_confirmation"]
    elsewhere = {"app": "word", "document": "002.docx", "replace": [{"find": "c", "with": "d"}]}
    assert safety.evaluate("office_live_edit", elsewhere, allowed_roots=roots)["requires_confirmation"]

    monkeypatch.setattr(safety, "EDIT_APPROVAL_COVERS_S", -1)
    assert safety.evaluate("office_live_edit", later, allowed_roots=roots)["requires_confirmation"]


def test_the_summary_counts_every_change():
    params = {"document": "001.docx", "replace": [{"find": str(i), "with": "x"} for i in range(7)]}
    assert "等 7 處" in safety._live_edit_summary(params)


def test_the_local_checks_question_written_as_text_is_caught():
    body = "先跟你確認一下：改「001.docx」：\n1. 「64.45坪」改成「26.53坪」\n要我動手嗎？"
    assert completion_claim.imitates_the_check(body)
    assert not completion_claim.imitates_the_check("已經幫你改好了「001.docx」。")


def test_words_are_found_however_they_are_spaced_but_never_across_cells():
    text = "管 理 費\r\x07無\r\x07建物 0 坪\r坪數 27.022坪\r"
    assert office_live._found_as(text, "0 坪") == ("0 坪", "")
    assert office_live._found_as(text, "管理費") == ("管 理 費", "")
    assert office_live._found_as(text, "27.022 坪") == ("27.022坪", "")
    assert office_live._found_as(text, "管 理 費\t無") == ("", "cells")
    assert office_live._found_as(text, "公設比") == ("", "")
    assert office_live._readable(text).startswith("管 理 費\t無\t")


def test_what_goes_into_word_is_written_in_its_own_syntax():
    assert office_live._find_text("a\tb^c") == "a^tb^^c"
    assert office_live._as_typed("社區名稱\\n宜誠禾雅") == "社區名稱\r宜誠禾雅"
    assert office_live._as_typed("一\n二\r\n三") == "一\r二\r三"


def test_moving_what_a_picture_says_into_a_document_is_not_drawing():
    assert not image_assets.wants_image("幫我把圖片的備註欄的內容改到 我們的物件特色描述內")
    assert not image_assets.wants_image("把照片的資料填到表格裡")
    assert image_assets.wants_image("幫我做一張圖")


def test_a_town_said_after_the_address_is_its_district():
    """「幫我 Google 中山路 100 號楊梅」 was asked 「你說的中山路是指哪個縣市呢？」."""
    from app.agent import understanding

    got = understanding.extract_address("幫我 Google 中山路 100 號楊梅")
    assert got.get("district") == "楊梅區" and got.get("number") == "100號"
    assert understanding.extract_address("幫我Google中山路100號，在楊梅").get("district") == "楊梅區"
    assert understanding.extract_address("中山路 3 巷 5 號") == {
        "road": "中山路", "lane": "3巷", "number": "5號", "location_text": "中山路3巷5號"}
    assert "district" not in understanding.extract_address("中山路100號")
    u = understanding.understand("幫我 Google 中山路 100 號楊梅", {})
    assert not u.get("clarification_required")
    assert understanding.understand("幫我 Google 中山路 100 號", {}).get("clarification_required")


def test_the_files_a_turn_read_and_made_are_named_to_the_next_turn(monkeypatch):
    """The pictures read at 18:25 were searched for again at 18:32 and 18:41 - two minutes
    each - and the file a turn made (11-07) never reached the next turn either: each turn's
    state is built afresh, and neither list was carried."""
    import time

    from app.agent import loop, task_state
    from app.tools.results import ToolResult

    ctx: dict = {}
    loop._track_context(ctx, ToolResult(success=True, summary="", data={"path": r"C:\圖\383510_0.jpg"}), "read_image")
    loop._track_context(ctx, ToolResult(success=True, summary="", data={"document": "001.docx"}), "office_live_read")
    loop._track_context(ctx, ToolResult(success=False, summary="", data={"path": r"C:\沒有.jpg"}), "read_image")
    loop._track_context(ctx, ToolResult(success=True, summary="", data={"path": r"C:\x.txt"}), "file_list")
    assert ctx["_read_files"] == [r"C:\圖\383510_0.jpg", "001.docx"]

    after = task_state.update_after_turn({}, {"context_update": {**ctx, "_made_files": [r"C:\報價.xlsx"]}})
    nxt = task_state.build(after, {"goal": "把圖片的備註放到 Word", "intent": "chat_or_unknown"}, "c1")
    note = task_state.compact_context(nxt)
    assert "383510_0.jpg" in note and "001.docx" in note and "報價.xlsx" in note

    monkeypatch.setattr(time, "time", lambda: after["files_at"] + task_state.FILES_KEPT_S + 1)
    stale = task_state.build(after, {"goal": "別的事", "intent": "chat_or_unknown"}, "c1")
    assert "last_read_files" not in stale and "last_made_files" not in stale


@pytest.mark.parametrize("said, action, switched", [
    ("去啊", "listening_off", False),               # to a colleague (20:14), mic went off
    ("幫我換一首音樂", "standby", False),
    ("快點關閉語音接收", "listening_off", True),
    ("把麥克風關掉", "listening_off", True),
    ("先去休息吧", "standby", True),
    ("不要念出來", "replies_off", True),
    ("去啊", "listening_on", True),                  # switching back ON is never refused
])
def test_listening_is_switched_off_only_when_this_sentence_asks(said, action, switched):
    from app.agent import turn_context
    from app.tools import voice_switch

    turn_context.set_owner_text(said)
    try:
        result = voice_switch._switch({"action": action})
    finally:
        turn_context.set_owner_text("")
    assert result.success is switched, (said, action, result.summary)


def test_the_title_is_said_once_in_a_while_not_as_every_opener(monkeypatch):
    """78 of 174 replies opened 「BOSS，」 - the owner called the replies stiff."""
    from app.agent import persona

    monkeypatch.setattr(persona, "_TITLE_SAID_AT", [0.0])
    assert persona.spare_the_title("BOSS，換了。", "BOSS") == "BOSS，換了。"       # first time: kept
    assert persona.spare_the_title("BOSS，換了，現在這首。", "BOSS") == "換了，現在這首。"
    assert persona.spare_the_title("好的，BOSS，我先休息。", "BOSS") == "好的，我先休息。"
    assert persona.spare_the_title("天氣不錯。", "BOSS") == "天氣不錯。"
    assert persona.spare_the_title("BOSS", "BOSS") == "BOSS"                    # nothing else to say
    assert persona.title_now("BOSS") == ""                                      # said lately
    monkeypatch.setattr(persona, "_TITLE_SAID_AT", [-1e9])
    assert persona.title_now("BOSS") == "BOSS"
    assert "不要用「BOSS，」當每則回覆的固定開頭" in persona.address_directive("BOSS")


def test_a_closing_offer_of_more_help_is_dropped_but_a_how_to_is_kept():
    from app.agent import response_formatter as rf

    assert rf._dedupe_filler("你想查什麼？只要直接告訴我具體內容，我隨時動手幫你處理！") == "你想查什麼？"
    assert rf._dedupe_filler("A 案定了。後面隨時接著說，我幫你理成方案比較！") == "A 案定了。"
    assert rf._dedupe_filler("先休息。有需要叫我名字隨時回來。") == "先休息。有需要叫我名字隨時回來。"
    assert rf._dedupe_filler("我隨時都在。") == "我隨時都在。"


def test_a_song_is_named_the_way_a_person_says_it():
    from app.agent.skills import youtube_play as y

    assert y.short_title("Best Music Rock N Roll 🎸 Rock N Ride 🔥 Screaming Wheels | Rock N’ Roll") \
        == "Best Music Rock N Roll Rock N…"
    assert y.short_title("【破億神曲】2026 超好聽的中文歌單 ~ 華語單曲排行週榜 | 甲乙丙丁") == "【破億神曲】2026 超好聽的中文歌單"
    assert y.short_title("周杰倫 Jay Chou【晴天 Sunny Day】Official MV") == "周杰倫 Jay Chou【晴天 Sunny Day】"
    assert y.short_title("五月天 - 倔強 #mayday") == "五月天 - 倔強"


def test_the_ears_note_never_holds_the_words():
    from app.orb import voice_native as v

    note = v._ears_note({"chosen": "gemini", "ears": {"gemini": "FRIDAY，播放音樂", "other": "換一首搖滾樂"}})
    assert note == " chosen=gemini ears=differ gemini_chars=11 other_chars=6"
    assert "播放" not in note and v._ears_note({}) == ""


def test_a_song_asked_for_goes_into_the_youtube_tab_already_playing(monkeypatch):
    """20:50: rock playing in a YouTube tab 24 minutes old, 「放張震嶽的音樂」 opened a
    second tab, closing the old one failed (COMError) and both played."""
    from app.browser import existing_browser_executor as uia, runtime_router as rr
    from app.browser import tab_strip_reader, windows_uia_bridge as bridge

    tabs = {"w1": [{"title": "楊梅段地籍 - Google Chrome", "tab_id": "a", "selected": True},
                   {"title": "Best Rock N Roll - YouTube - 音訊播放中", "tab_id": "rock"}],
            "w2": [{"title": "Gmail - 收件匣", "tab_id": "m"}]}
    monkeypatch.setattr(tab_strip_reader, "read_tabs", lambda h: {"available": True, "tabs": tabs[h]})
    monkeypatch.setattr(rr, "_tabs_in_other_windows", lambda h: [("w2", {"tabs": tabs["w2"]})])
    selected, opened = [], []
    monkeypatch.setattr(bridge, "select_tab_item", lambda h, t: selected.append((h, t)) or {"success": True})
    monkeypatch.setattr(uia, "open_url", lambda h, url, **k: opened.append((h, url, k.get("same_tab"))) or {"success": True})
    monkeypatch.setattr(rr, "_note_opened_tab", lambda h, url: "rock")

    out = rr._open_in_the_playing_tab("w1", "https://www.youtube.com/watch?v=x", "YouTube", "t1")
    assert out["opened_in"] == "playing_tab" and out["tab_id"] == "rock"
    assert selected == [("w1", "rock")] and opened == [("w1", "https://www.youtube.com/watch?v=x", True)]

    tabs["w1"][1]["title"] = "Best Rock N Roll - YouTube"            # paused: nothing to replace
    assert rr._open_in_the_playing_tab("w1", "https://www.youtube.com/watch?v=x", "YouTube", "t1") is None
    tabs["w1"][1]["title"] = "Best Rock N Roll - YouTube - 音訊播放中"
    tabs["w2"].append({"title": "Lofi - YouTube - 音訊播放中", "tab_id": "lofi"})
    assert rr._playing_tab("w1", "YouTube") is None                    # two playing: which is not known


def test_a_collection_of_songs_is_music_but_a_file_put_somewhere_is_not():
    from app.agent.skills import youtube_play as y

    assert y.build_target("幫我放張震嶽合集")["query"] == "張震嶽合集"
    assert y.build_target("放五月天精選")
    assert y.build_target("放精選照片到桌面") is None
    nav = y._map_navigate if hasattr(y, "_map_navigate") else None
    from app.tools import browser as b
    assert b._map_navigate({"url": "u", "reuse_playing_on": "YouTube"})["reuse_playing_on"] == "YouTube"
