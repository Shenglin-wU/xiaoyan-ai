from app.voice import transcript_filter as tf
from app.voice import voice_lexicon as vl


def test_normalize_real_estate_homophones():
    assert tf.normalize_domain_terms("幫我查楊梅中正路時價登陸") == "幫我查楊梅中正路實價登錄"
    assert tf.normalize_domain_terms("查建案實佳的路") == "查建案實價登錄"
    assert tf.normalize_domain_terms("實價登陸整理成 PDF") == "實價登錄整理成 PDF"
    assert tf.normalize_domain_terms("幫我查洋梅中正路實佳的路") == "幫我查楊梅中正路實價登錄"
    assert tf.normalize_domain_terms("查楊 梅中正路時價登路") == "查楊梅中正路實價登錄"
    assert tf.normalize_domain_terms("十家的路社區大廈中古物件") == "實價登錄社區大樓中古屋"


def test_normalize_yangmei_homophones_only_in_place_context():
    assert tf.normalize_domain_terms("楊冪的天氣") == "楊梅的天氣"
    assert tf.normalize_domain_terms("燕梅區中正路") == "楊梅區中正路"


def test_no_users_street_or_town_is_forced_on_everyone():
    """(2026-12-04) The lexicon is shared by every user: one owner's street and a
    guess at their town's dropped syllable rewrote other people's words."""
    assert tf.normalize_domain_terms("金山接駁車幾點發車") == "金山接駁車幾點發車"
    assert tf.normalize_domain_terms("美的天氣呢") == "美的天氣呢"
    assert tf.normalize_domain_terms("幫我查妹的天氣") == "幫我查妹的天氣"
    head = vl.prompt_snippet().split("：", 1)[1].split("、")[:12]
    assert not {"楊梅", "中正路", "中壢", "平鎮", "桃園市"} & set(head)
    assert "中正路" not in vl.Lexicon().words()
    assert tf.normalize_domain_terms("楊冪的新電影") == "楊冪的新電影"
    assert tf.normalize_domain_terms("我妹妹的天氣預報作業") == "我妹妹的天氣預報作業"


def test_normalize_common_app_and_output_names():
    assert tf.normalize_domain_terms("幫我轉成批踢欸夫") == "幫我轉成PDF"
    assert tf.normalize_domain_terms("打開 line 和 youtube") == "打開 LINE 和 YouTube"
    assert tf.normalize_domain_terms("開啟YOUTUBE撥放熱飯音樂") == "開啟YouTube播放熱血音樂"
    assert tf.normalize_domain_terms("大開YOUTUBE撥放遙滾音樂") == "打開YouTube播放搖滾音樂"
    assert tf.normalize_domain_terms("用 chrome 查 gmail") == "用 Chrome 查 Gmail"
    assert tf.normalize_domain_terms("撥放熱飯音樂") == "播放熱血音樂"
    assert tf.normalize_domain_terms("打開優兔波放熱奮音樂") == "打開YouTube播放熱血音樂"
    assert tf.normalize_domain_terms("開啟YouTube波訪熱顯音樂") == "開啟YouTube播放熱血音樂"
    assert tf.normalize_domain_terms("下載資料家") == "下載資料夾"
    assert tf.normalize_domain_terms("桌面資料加") == "桌面資料夾"
    assert tf.normalize_domain_terms("幫我節圖並會出PDF") == "幫我截圖並匯出PDF"
    assert tf.normalize_domain_terms("自然人憑正查健寶資料") == "自然人憑證查健保資料"
    assert tf.normalize_domain_terms("開啟優土伯播放白躁音") == "開啟YouTube播放白噪音"
    assert tf.normalize_domain_terms("幫我整裡資料並轉擋") == "幫我整理資料並轉檔"
    assert tf.normalize_domain_terms("回復LINE訊息並復製內容") == "回覆LINE訊息並複製內容"
    assert tf.normalize_domain_terms("從新整理網業") == "重新整理網頁"
    assert tf.normalize_domain_terms("開啟五九一查預售物華夏坡道平眠") == "開啟591查預售屋華廈坡道平面"
    assert tf.normalize_domain_terms("幫我查一他個通行會和違規發單") == "幫我查eTag通行費和違規罰單"
    assert tf.normalize_domain_terms("開啟臉書粉專和廣告後台") == "開啟Facebook 粉絲專頁和Meta 廣告管理員"
    assert tf.normalize_domain_terms("上傳到雲端硬碟再用谷歌地圖查路線") == "上傳到Google Drive再用Google Maps查路線"
    assert tf.normalize_domain_terms("把戶籍藤本和印鑑正明整理成PDF") == "把戶籍謄本和印鑑證明整理成PDF"
    assert tf.normalize_domain_terms("打開工作管理元和音源設定") == "打開工作管理員和音效設定"
    assert tf.normalize_domain_terms("開啟谷歌文件和谷歌試算表") == "開啟Google Docs和Google Sheets"
    assert tf.normalize_domain_terms("用聊天GPT和克勞德整理逐字稿") == "用ChatGPT和Claude整理逐字稿"


def test_voice_lexicon_groups_include_requested_words():
    words = vl.Lexicon().words()
    for word in (
        "PDF",
        "LINE",
        "YouTube",
        "Chrome",
        "Google Drive",
        "實價登錄",
        "健保",
        "勞保",
        "統編",
        "發票",
        "楊梅",
        "下載",
        "匯出",
        "截圖",
        "整理",
        "發文",
        "回覆",
        "播放音樂",
        "播放熱血音樂",
        "下載 PDF",
        "打開網站",
        "Google Maps",
        "GitHub",
        "Spotify",
        "自然人憑證",
        "監理服務網",
        "建案名稱",
        "管理委員會",
        "開啟 Google Maps",
        "回覆 LINE",
        "整理成 PDF",
        "播放白噪音",
        "Meta 廣告管理員",
        "Facebook 粉絲專頁",
        "YouTube Studio",
        "591",
        "樂屋網",
        "好房網",
        "信義房屋",
        "戶籍謄本",
        "印鑑證明",
        "eTag",
        "違規罰單",
        "坡道平面",
        "機械車位",
        "整理桌面",
        "上傳到 Google Drive",
        "加入 Google 日曆",
        "打開麥克風設定",
        "打開下載資料夾",
        "開啟 ChatGPT",
        "開啟 Claude",
        "開啟 Google Docs",
        "操作 AI 工具",
        "幫我回覆留言",
    ):
        assert word in words


def test_voice_lexicon_does_not_include_user_specific_words():
    words = vl.Lexicon().words()

    assert "Friday" not in words
    assert "老闆" not in words


def test_voice_lexicon_prompt_snippet_is_generic():
    snippet = vl.prompt_snippet()

    assert "實價登錄" in snippet
    assert "辨識時請優先使用" in snippet
    assert "使用者詞" not in snippet


def test_stt_entity_normalizer_formats_entities_without_inventing_commands():
    assert vl.normalize_stt_entities("threads 上的 youtube 貼文") == \
        "Threads 上的 YouTube 貼文"
    assert vl.normalize_stt_entities("被吻要怎麼發比較好") == "被吻要怎麼發比較好"
    assert vl.normalize_stt_entities("文要怎麼發") == "文要怎麼發"
    assert vl.normalize_stt_entities("撥放熱飯音樂") == "撥放熱飯音樂"
