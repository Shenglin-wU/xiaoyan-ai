"""Response formatter unit tests (work-package B presentation layer)."""

from app.agent import response_formatter as rf
from app.agent.persona import Persona


def test_strips_raw_markdown_symbols():
    blocks = rf.markdown_to_blocks("## 標題\n\n這是 **粗體** 與 `code` 文字。")
    types = [b["type"] for b in blocks]
    assert "heading" in types
    text = " ".join(b.get("text", "") for b in blocks)
    assert "**" not in text and "##" not in text and "`" not in text
    assert "粗體" in text


def test_lists_and_quotes():
    blocks = rf.markdown_to_blocks("- 一\n- 二\n\n> 引用一句")
    assert any(b["type"] == "list" and b["items"] == ["一", "二"] for b in blocks)
    assert any(b["type"] == "quote" for b in blocks)


def test_long_paragraph_is_chunked_no_wall():
    wall = "這是一個很長的句子。" * 40  # ~ very long, no breaks
    out = rf.format_reply(wall, persona=Persona())
    paras = [b for b in out["content_blocks"] if b["type"] == "paragraph"]
    assert len(paras) >= 3  # split into multiple readable paragraphs
    assert all(len(p["text"]) <= rf.MAX_PARA_CHARS + 30 for p in paras)


def test_emoji_levels():
    text = "完成了😀😀😀，很棒👍"
    assert rf._limit_emoji(text, "none").count("😀") == 0
    assert "👍" not in rf._limit_emoji(text, "none")
    low = rf._limit_emoji(text, "low")
    assert sum(low.count(e) for e in ("😀", "👍")) == 1


def test_filler_tail_removed():
    out = rf.format_reply("已經幫你完成了。有任何需要隨時告訴我。", persona=Persona())
    assert "隨時告訴我" not in out["display_text"]
    assert "完成" in out["display_text"]


def test_filler_word_midsentence_keeps_real_content():
    # Regression: 「我幫你」is a filler WORD, but here it is embedded mid-sentence in
    # front of the actual result (numbers separated only by 、/：, no 。 before the end).
    # The filler-tail scrubber must NOT eat the result — the calculate-reply truncation.
    raw = "老闆，這 3 筆我幫你算好了：總和 505077、平均 168359、最小 35、最大 505000。"
    out = rf.format_reply(raw, persona=Persona())
    for token in ("我幫你算好了", "505077", "168359", "最大 505000"):
        assert token in out["display_text"], f"lost: {token}"


def test_dedupe_filler_only_strips_a_real_sentence_tail():
    # after 。 -> a sign-off tail, stripped
    assert rf._dedupe_filler("好了。有需要再跟我說。") == "好了。"
    # mid-sentence filler word with content after it -> preserved whole
    assert rf._dedupe_filler("這 3 筆我幫你算好了：總和 60、平均 20。") \
        == "這 3 筆我幫你算好了：總和 60、平均 20。"


def test_article_separated_into_content_block():
    article = {"type": "social_post", "title": "AI Agent 新文章",
               "body": "第一段內容。\n\n第二段內容。", "editable": True}
    out = rf.format_reply("我已經依你的風格整理好文章。", article=article,
                          status="尚未發布", persona=Persona())
    content = next((b for b in out["content_blocks"] if b["type"] == "content"), None)
    assert content and content["title"] == "AI Agent 新文章"
    assert content["editable"] is True
    assert any(b["type"] == "status" for b in out["content_blocks"])
    # the assistant message is NOT mixed into the article content block
    assert "整理好文章" not in content["text"]


def test_speakable_is_short_and_clean():
    out = rf.format_reply("文章已經整理好了。內容在下面。連結是 https://x/p/1 。",
                          persona=Persona())
    assert len(rf._split_sentences(out["speakable_text"])) <= 3
    assert "http" not in out["speakable_text"]


def test_compact_level_is_terse():
    out = rf.format_reply("第一段。\n\n第二段。\n\n第三段。", level="compact", persona=Persona())
    assert len([b for b in out["content_blocks"] if b["type"] == "paragraph"]) == 1


def test_scrubs_self_click_fallback_for_composer():
    out = rf.format_reply(
        "FB 已開好。你可以自己在瀏覽器上點一下那個發文框，它就會展開，然後告訴我，我再貼。",
        persona=Persona(),
    )
    text = out["display_text"]
    assert "自己" not in text
    assert "點一下" not in text
    assert "告訴我" not in text


def test_tool_names_are_scrubbed_for_every_registered_tool():
    """The scrub was a hardcoded prefix list and fell behind the registry.

    It matched browser_/file_/desktop_/system_ only, so a reply naming
    `web_search` or `data_analyze` showed the user an internal identifier.
    """
    from app.agent import response_composer

    cleaned = response_composer.strip_tool_names(
        "已用 data_analyze 算好，再用 create_spreadsheet 產生檔案。")
    assert "data_analyze" not in cleaned and "create_spreadsheet" not in cleaned


def test_bracketed_tool_name_is_dropped_not_substituted():
    """A name in brackets is an aside; substituting left 「（這個動作）」."""
    from app.agent import response_composer

    cleaned = response_composer.strip_tool_names("我無法使用網路搜尋（web_search）來查詢")
    assert cleaned == "我無法使用網路搜尋來查詢"


def test_internal_limitation_talk_becomes_plain_language():
    """Explaining the tool layer to the user leaks implementation and often
    contradicts the steps that actually ran."""
    cleaned = rf._clean_preserving_newlines(
        "BOSS，因為目前系統限制，我無法使用網路搜尋工具（web_search）來查詢最新統計數據。")
    assert "系統限制" not in cleaned
    assert "搜尋工具" not in cleaned
    assert "web_search" not in cleaned
    assert "網路搜尋" in cleaned


def test_tool_name_scrub_works_when_chinese_touches_the_name():
    """`\b` never fires between CJK and ASCII — Python counts both as word chars.

    So 「使用web_search查詢」 kept the internal name while the spaced form was
    scrubbed, and the tests only covered the spaced form.
    """
    from app.agent import response_composer

    assert "web_search" not in response_composer.strip_tool_names("使用web_search查詢")
    assert "data_analyze" not in response_composer.strip_tool_names("用data_analyze算")
    # A longer identifier that merely starts with a tool name is left alone.
    assert response_composer.strip_tool_names("web_searching 沒被切") == "web_searching 沒被切"


def test_traditional_text_is_not_rewritten_into_archaic_variants():
    """OpenCC `s2t` prefers formal variants, so it CORRUPTED already-Traditional
    replies: 才 became 纔 and 小吃 became 小喫, in every message the product sent."""
    from app.agent import language

    assert language.to_zh_hant("那裡才有加密保護") == "那裡才有加密保護"
    assert language.to_zh_hant("超商與小吃林立") == "超商與小吃林立"
    assert language.to_zh_hant("我才剛到台北，想吃小吃") == "我才剛到台北，想吃小吃"


def test_simplified_text_is_still_converted():
    from app.agent import language

    assert language.to_zh_hant("這是简体字的句子，需要转换") == "這是簡體字的句子，需要轉換"
    assert language.to_zh_hant("我想去台中吃东西") == "我想去台中吃東西"


def test_place_names_keep_the_form_the_source_used():
    """Neither 「always 台」 nor 「always 臺」: preserve what was already written.

    Forcing 台 rewrote 臺北醫學大學 into 台北醫學大學 — altering a proper name — while
    leaving the conversion table alone turned everyday 台北 into 臺北.
    """
    from app.agent import language

    assert language.to_zh_hant("臺北醫學大學") == "臺北醫學大學"
    assert language.to_zh_hant("國立臺灣大學") == "國立臺灣大學"
    assert language.to_zh_hant("我想去台中吃东西") == "我想去台中吃東西"


def test_internal_reason_codes_do_not_reach_the_user():
    """A refusal is worth explaining; its identifier is not.

    The safety layer hands the model `protected_path_forbidden_in_code`, and it
    repeated the identifier into the reply verbatim.
    """
    cleaned = rf._clean_preserving_newlines(
        "安全機制攔截了這個動作（受保護的路徑 protected_path_forbidden_in_code）。")
    assert "protected_path_forbidden_in_code" not in cleaned
    assert "（" not in cleaned and "）" not in cleaned      # no orphaned bracket
    assert "安全機制攔截了這個動作" in cleaned


def test_ordinary_underscored_names_are_left_alone():
    """A snake_case pattern ate the filename my_report_final.txt — worse than the
    fault it fixed, so the scrub matches known reason codes only."""
    for text in ("檔案是 my_report_final.txt 這個名字。",
                 "我把 data_analysis_result.xlsx 放在桌面了。"):
        assert rf._clean_preserving_newlines(text) == text


def test_reason_code_scrub_keeps_paragraph_structure():
    """It runs inside _clean_preserving_newlines, whose whole job is keeping them.

    A newline-crossing match joined 「第一段。\n\ncode\n\n第二段。」 into one line.
    """
    cleaned = rf._clean_preserving_newlines(
        "第一段內容。\n\n這裡被擋下 outside_workspace\n\n第三段內容。")
    assert "\n\n" in cleaned
    assert cleaned.count("\n\n") == 2


def test_a_reason_code_that_is_only_a_filename_prefix_is_kept():
    """Switching to an explicit list was not enough without identifier boundaries:
    `outside_workspace_backup.txt` was trimmed to `_backup.txt`."""
    text = "檔案是 outside_workspace_backup.txt 這個名字。"
    assert rf._clean_preserving_newlines(text) == text


def test_the_punctuation_tidy_never_injects_a_control_character():
    r"""The replacement was written as a literal U+0001 instead of the group ref.

    Python reads "\1" in a normal string as a control character, so every reply
    matching 「。，」 carried an invisible byte into display_text and into speech.
    """
    out = rf._clean_preserving_newlines("這件事做完了。，接下來呢？")
    assert out == "這件事做完了。接下來呢？"
    assert not any(ord(ch) < 9 or 11 <= ord(ch) < 32 for ch in out)
