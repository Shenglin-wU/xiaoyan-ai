"""AI 調度大腦:一句話→判斷該用哪個 AI。內建能做的優先本機做(不開網站/不登入);
沒內建的(音樂/影片)才指向對的網路 AI,且誠實標記需登入+可見瀏覽器。不寫死單一網站流程。"""
from __future__ import annotations

from app.agent import ai_tool_router as R


def test_classify_common_capabilities():
    assert R.classify_capability("幫我畫一隻貓") == R.IMAGE
    assert R.classify_capability("幫我做一份簡報") == R.SLIDES
    assert R.classify_capability("幫我寫一首歌") == R.MUSIC
    assert R.classify_capability("幫我生成一支影片") == R.VIDEO
    assert R.classify_capability("幫我寫一段 python 程式") == R.CODE
    assert R.classify_capability("幫我把這段翻譯成英文") == R.TRANSLATE
    assert R.classify_capability("幫我整理成 PDF 給我下載") == R.PDF
    assert R.classify_capability("幫我寫一篇部落格文章") == R.DOCUMENT
    assert R.classify_capability("今天天氣如何") == R.CHAT


def test_generate_vs_play_not_confused():
    # words between verb and noun ("生成一支產品介紹影片") still classify; play/watch does NOT
    assert R.classify_capability("幫我生成一支產品介紹影片") == R.VIDEO
    assert R.classify_capability("幫我做一個貓咪的動畫") == R.VIDEO
    assert R.classify_capability("幫我播放這部影片") == R.CHAT
    assert R.classify_capability("播放這首歌") == R.CHAT
    assert R.classify_capability("幫我設計一張海報") == R.IMAGE


def test_native_first_for_image_and_slides():
    for msg, tool in [("幫我畫一張海報", "create_image"),
                      ("幫我做個 ppt", "create_presentation"),
                      ("幫我整理成 PDF 給我下載", "create_pdf"),
                      ("幫我分析這些數字的平均", "data_analyze")]:
        d = R.route(msg)
        assert d["use_native"] is True
        assert d["native_tool"] == tool
        assert d["needs_web_ai"] is False
        assert d["needs_login"] is False


def test_pdf_wording_always_routes_to_pdf_not_docx():
    for msg in [
        "幫我把這份資料存成 PDF 檔",
        "幫我整理成報告PDF給我下載",
        "請匯出 PDF，不要給我 Word",
        "把內容輸出成 pdf報告",
    ]:
        d = R.route(msg)
        assert d["capability"] == R.PDF
        assert d["native_tool"] == "create_pdf"
        assert d["native_tool"] != "create_document"


def test_pdf_directive_forbids_docx_fallback():
    d = R.directive(R.route("幫我整理成報告 PDF 給我下載"))
    assert "create_pdf" in d
    assert "create_document" in d
    assert "DOCX" in d


def test_music_goes_to_the_free_local_maker_never_the_paid_one():
    """「影片／音樂生成（會真的花錢）先不用」: the paid Lyria tool stays off. Music is made
    on this machine (make_music, instrumental); a sung song is said to be out of reach."""
    d = R.route("幫我做一段輕快的背景音樂")
    assert d["capability"] == R.MUSIC and d["native_tool"] == "make_music"
    assert d["needs_web_ai"] is False and d["web_candidates"] == []
    # A sung song is made by the owner's signed-in Gemini app (2026-10-19).
    song = R.route("幫我寫一首關於海的歌")
    assert song["native_tool"] == "make_song"
    text = R.directive(song)
    assert "make_song" in text and "create_music" not in text


def test_a_video_from_a_topic_is_a_whole_film_and_footage_is_edited():
    """「做一支介紹台南小吃的短影音」 was hinted to create_video: one 8-second clip."""
    d = R.route("幫我做一支介紹台南小吃的短影音")
    assert d["capability"] == R.VIDEO and d["native_tool"] == "video_produce"
    assert "中間不要問" in R.directive(d)
    assert R.route("幫我生成一支貓咪跳舞的影片")["native_tool"] == "video_produce"
    assert R.route("把我昨天拍的影片剪成短影音")["native_tool"] == "video_edit"
    assert not R.route("幫我做一支介紹台南小吃的短影音").get("generation_disabled")


def test_translate_web_candidates_no_login():
    d = R.route("幫我翻譯成日文:你好")
    # translated by 小言 itself: no website, no sign-in
    assert d["capability"] == R.TRANSLATE
    assert d["needs_login"] is False and d["use_native"] and d["native_tool"] == R.MODEL_ITSELF


def test_chat_has_no_directive():
    d = R.route("你好啊")
    assert d["capability"] == R.CHAT
    assert R.directive(d) == ""


def test_directive_native_for_media():
    # 圖/音樂/影片都已是內建 → directive 說用內建能力,不指向登入網站
    for msg, tool in [("幫我畫一隻狗", "create_image"), ("幫我生成一支貓咪影片", "video_produce")]:
        d = R.directive(R.route(msg))
        assert "內建" in d and tool in d, msg
    # paid generation the owner has not switched on (music) is never pointed at
    assert "create_music" not in R.directive(R.route("幫我做一首歌"))


def test_translate_directive_no_per_site_steps():
    # Owner, 2026-11-07: 「有些簡單的事情小言可以直接做就不用特地丟到網頁做」 - a translation is
    # done in the reply itself; only a named service (「用 Google 翻譯」) goes to a page.
    own = R.directive(R.route("幫我翻譯成日文:早安"))
    assert "你自己就能做" in own and "不要開網站" in own
    web = R.directive(R.route("用 Google 翻譯幫我翻:早安"))
    assert "Google Translate" in web
    for banned in ("css", "selector", "xpath", "nth-of-type"):
        assert banned not in web
