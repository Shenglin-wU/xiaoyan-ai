"""Which tools the model is handed on this turn.

Every request to the brain carried the full surface — 100 tool definitions, about
39,000 characters — whatever was asked. Measured on the owner's machine over a
week: 373 calls, a median of 18,600 input tokens each against 60 output tokens.
「咖啡還是茶比較好」 paid for the whole browser, desktop and file toolkit, and the
Gemini project ran into its monthly spending cap.

So a turn starts with the tools there is EVIDENCE for, plus a small always-on core,
plus `request_tools`: when the model finds it needs a family it was not given, it
asks for it and gets it on the next round. A wrong guess therefore costs one round,
never the task. Two rules keep that true:

- Nothing is ever narrowed to zero. A provider handed no tools while the system
  prompt says it operates this computer answers MALFORMED_FUNCTION_CALL.
- A tool this module does not know about is always kept. A new tool must not be
  silently hidden because nobody added it to a family here.

Evidence is positive only: the intent the classifier actually named, words in the
message that name a kind of thing (a website, a file, a window, a picture), and the
families the same conversation used a moment ago when the new message points back
at that work. The fall-through intent is not evidence of anything (CLAUDE.md,
「a default is not evidence」); with nothing to go on the turn starts from the core.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any, Iterable

REQUEST_TOOLS = "request_tools"

# Family -> tools. Ordered from most to least often needed.
FAMILIES: dict[str, tuple[str, ...]] = {
    "browser": (
        "browser_navigate", "browser_read_page", "browser_get_url", "browser_snapshot",
        "browser_click", "browser_type", "browser_steps", "browser_press_key", "browser_find_candidates",
        "browser_wait_for_signin",
        "browser_click_candidate", "browser_list_tabs", "browser_switch_tab", "browser_close_tab",
        "browser_open_new_tab", "browser_bring_to_front", "browser_screenshot",
        "browser_wait", "browser_inspect_form", "browser_get_options",
        "browser_select_option", "browser_set_field", "browser_inspect_dialogs",
        "browser_inspect_blockers", "browser_find_primary_commit_action",
        "browser_commit_action", "browser_upload_image", "browser_upload_file",
        "browser_open_my_profile", "browser_verify_media", "browser_observe_visual",
        "browser_click_visual_target", "browser_habits_index", "browser_open_prefilled",
    ),
    "desktop": (
        "desktop_get_active_window", "desktop_list_windows", "desktop_open_app",
        "desktop_open_path", "desktop_list_apps", "desktop_focus_window", "desktop_close_window",
        "desktop_bring_to_front", "desktop_snapshot", "desktop_type_text",
        "desktop_set_text", "desktop_press_key", "desktop_screenshot", "desktop_click",
        "desktop_scroll", "desktop_wait_for", "desktop_drag", "desktop_save_as", "screen_record",
        "desktop_look", "desktop_click_visual",
        "computer_environment_snapshot",
    ),
    "files": (
        "file_list", "file_read", "file_search", "file_search_text", "docs_search", "docs_index",
        "file_get_info",
        "file_read_document", "file_write", "file_create_directory", "file_copy",
        "file_move", "file_move_many", "file_rename", "file_move_to_recycle_bin",
        "file_find_duplicates", "file_zip", "file_unzip", "file_organize_by_date",
        "file_undo_last", "file_wait_for_download", "convert_to_pdf", "pdf_tools", "read_qr_code",
        "print_file",
    ),
    "documents": (
        "create_spreadsheet", "create_document", "create_pdf", "create_presentation",
        "make_table", "make_chart", "document_edit", "spreadsheet_edit", "spreadsheet_analyze",
        "invoice_to_sheet",
        "pdf_merge",
        "convert_to_pdf", "pdf_tools", "print_file",
        # A poster, a card or a flyer is a document someone asks for too.
        "create_image", "make_qr_code",
        "file_read_document",
        # The workbook / document the owner has open, changed in place.
        "office_live_list", "office_live_read", "office_live_edit",
    ),
    "media": (
        "read_image", "image_edit", "photos_to_jpg", "remove_background", "create_speech",
        "image_enhance", "image_vectorize", "print_size_check",
        "create_image", "make_qr_code", "make_music", "make_chart",
        "cutout_engine_status", "cutout_engine_install",
        "image_ai_enhance", "image_ai_engine_status", "image_ai_engine_install", "read_qr_code", "screen_record", "make_song",
    ),
    # Video apart from pictures: video_edit alone is ~6.5k tokens of definition, and 照片 /
    # 封面 / 卡片 brought all of it to a file-sorting request (review, 2026-10-21).
    "video": (
        "video_find", "video_info", "video_transcript", "video_timeline", "video_edit", "video_produce",
        "video_translate", "video_download", "video_habits", "create_video", "video_shorts",
        "stock_footage_key",
    ),
    "system": (
        "clipboard_read", "clipboard_write", "clipboard_clear", "system_check",
        "system_set_audio", "printer_clear_queue", "network_flush_dns", "print_file",
        "system_power", "screen_brightness", "app_uninstall", "screen_record", "startup_apps", "disk_space",
        # Installing an engine is system work too: 「好，現在開始安裝」 after the offer asked
        # for this family, found no install tool, and the reply claimed it had started.
        "image_ai_engine_status", "image_ai_engine_install",
        "calendar_remove_event", "calendar_export",
    ),
    "skills": (
        "search_skills", "install_skill", "create_skill", "learn_posting_style",
        "learn_style_from_screen", "helper_create", "helper_list", "helper_remove", "helper_run_now",
        "wake_for_routines",
    ),
    # Asked for now and then, never in passing: on every round of every turn they cost
    # ~2k tokens and 125 turns used most of them at most twice (review, 2026-10-21).
    "lookups": (
        "invoice_lottery", "air_quality", "income_tax_estimate", "taiwan_earthquake",
        "check_scam_signals", "voice_switch", "computer_tool_recommend", "app_find", "app_install",
        "watch_page", "watch_list", "watch_remove",
        "offline_voice_status", "offline_voice_install", "tw_holidays", "fuel_price",
    ),
    "code": ("run_python",),
    # The security butler (2026-11-03): Defender scans, the security check, and the tools
    # that act on what it finds (each asks first).
    "security": ("security_scan", "security_check", "check_scam_signals", "startup_apps", "app_uninstall",
                 "app_find"),
    "phone": ("phone_status", "phone_setup", "phone_screen", "phone_do", "phone_get_photos"),
}

# What each family is for, in the words the model reads when deciding to ask.
FAMILY_PURPOSE: dict[str, str] = {
    "browser": "操作瀏覽器：開網址、讀網頁、點按鈕、填表單、上傳、切分頁",
    "desktop": "操作桌面程式與視窗：開程式、切換視窗、打字、按鍵、截圖、錄螢幕、另存新檔",
    "files": "處理本機檔案與資料夾：找、讀、寫、搬、改名、壓縮、丟回收筒、復原",
    "documents": "做或改文件：Excel、Word、PDF、簡報、表格；轉成 PDF、拆 PDF、列印",
    "media": "看圖、修圖、去背、做圖、讀 QR Code、把文字做成語音、錄螢幕、做配樂或歌曲",
    "video": "剪影片、做整支影片、逐字稿、翻譯配音、下載影片、生成 AI 影片",
    "system": "剪貼簿、音量、亮度、關機／重開機／睡眠／鎖定、列印、印表機、網路、電腦健康檢查",
    "skills": "找、安裝或自己做技能（專屬小助理、工作流）、學習發文風格、"
              "有名字和職責的小幫手（固定時間自己上工、記得進度、交棒給下一個）",
    "code": "寫程式並執行（只在使用者要求寫程式時）",
    "phone": "操作 Android 手機：看畫面、開 App、照名字按、按返回／主畫面、把照片拷到電腦、連手機",
    "security": "掃毒、防毒狀態、最近抓到的病毒、安全檢查（可疑外掛、偷用網路的程式、綁著裝的軟體、開機項目）、詐騙訊息",
    "lookups": "發票對獎、空氣品質、所得稅試算、地震、詐騙訊息檢查、換說話的聲音、開關收音或進入待機、找或安裝程式、推薦工具、"
               "監看網頁（有更新／有貨／降價就通知）",
}
# Running social accounts needs the browser too: a post, a comment and a page are pressed there.
FAMILIES["social"] = ("social_accounts", "social_schedule_posts", "social_inbox", "social_reply_plan",
                      "social_insights", "social_assignment") + FAMILIES["browser"]
FAMILY_PURPOSE["social"] = ("經營社群：把帳號交給小言長期經營、看可用的帳號與粉絲專頁、一次排好多篇貼文、"
                            "讀新留言並回覆、看貼文成效")
# The owner's Gmail, sorted in their Chrome; invoices found in mail go to the expense sheet.
FAMILIES["mail"] = ("gmail_list", "gmail_read", "gmail_organize", "gmail_unsubscribe",
                    "gmail_subscriptions", "gmail_space", "invoice_to_sheet") + FAMILIES["browser"]
FAMILY_PURPOSE["mail"] = "整理 Gmail：看信件清單、讀信、封存、標已讀、加標籤、加星號、刪除、退訂、把信裡的發票記帳"
# One tool, 866 tokens of definition (every Google page it can open, field by field). It
# rode on EVERY request - the weather, a sum, a file being renamed (measured 2026-11-10).
# It comes with a request that names what it opens (mail, a calendar, a map, a new Google
# file, a translation page...), with the browser family, or when asked for.
FAMILIES["prefilled"] = ("browser_open_prefilled",)
FAMILY_PURPOSE["prefilled"] = ("在使用者已登入的瀏覽器開好並填好：寫信／查信（Gmail、Outlook）、Google 日曆、"
                               "地圖導航、翻譯、新的 Google 文件／試算表／簡報／表單、分享到 LINE")
# What was done, sorted into the owner's lanes, and filing the files it made (work_journal).
FAMILIES["journal"] = ("work_journal", "file_undo_last")
# What goes on behind the conversation (background_jobs): how far it is, or stopping it.
FAMILIES["background"] = ("background_work",)
FAMILY_PURPOSE["background"] = "背景在做的事（放到背景繼續剪的影片…）：看做到哪、停掉"
FAMILY_PURPOSE["journal"] = "工作紀錄：這段期間做了哪些事（按類別）、設定工作類別和每類的做法、把做好的檔案分類歸檔"
# What 小言 learned from use, in one answer, and taking it back (learned_review).
FAMILIES["learned"] = ("learned_review", "memory_versions")
FAMILY_PURPOSE["learned"] = "小言學到了什麼：糾正後記下的原則、聽錯學的詞、做法、習慣，列出來或忘掉"

# Always handed over: cheap, and useful to almost any request.
CORE: tuple[str, ...] = (
    REQUEST_TOOLS, "web_search", "web_fetch", "data_analyze", "memory_update",
    "reminder_create", "reminder_move", "weather", "calendar_info", "recall_conversation", "ask_other_ai", "exchange_rate",
    # 「晨報」「今天有什麼事」: one call instead of weather + calendar + reminders.
    "today_briefing",
    # 「排進行程」「我下週有什麼行程」 are as common as a reminder.
    "calendar_add_event", "calendar_list_events", "calendar_update_event",
    "stock_quote",
    # 「把我們的對話清空」 was answered with a button the orb does not have (2026-11-09).
    "conversation_start_fresh",
)

# The intent the classifier NAMED -> families it certainly needs.
_INTENT_FAMILIES: dict[str, tuple[str, ...]] = {
    "open_result": ("browser",),
    "play_media": ("browser", "desktop"),
    "youtube_play": ("browser",),
    "open_app": ("desktop",),
    "operate_app": ("desktop", "files"),
    "read_screen": ("desktop", "media"),
    "clipboard": ("system",),
    "organize": ("files",),
    "delete_files": ("files",),
    "local_file_search": ("files",),
    "read_document": ("files", "documents"),
    "compose_document": ("documents", "files"),
    "save_result": ("documents", "files"),
    "edit_image": ("media", "files"),
    "edit_video": ("video", "files"),
    "creative_generation": ("media", "documents"),
    "safety_check": ("lookups",),
    # Posting happens on a page: with no entry here 16 of 125 turns spent their first
    # round asking for the browser tools (review, 2026-10-21).
    "publish_content": ("browser",),
    "research_write_and_publish": ("browser",),
    "schedule_content": ("browser",),
    "fill_editor": ("browser",),
    "cancel_publish": ("browser",),
    "upload_media": ("browser", "files"),
}

# Words in the message that name a kind of thing.
_WORD_EVIDENCE: dict[str, re.Pattern] = {
    # What browser_open_prefilled opens, in the words people use for it (broad on purpose:
    # a request that needs it and does not get it spends a round asking).
    "prefilled": re.compile(
        r"寄|寫信|回信|查信|收信|信箱|收件匣|郵件|e-?mail|gmail|outlook|行事曆|日曆|google|谷歌|"
        r"地圖|導航|怎麼去|怎麼走|路線|帶我去|翻譯|\bline\b|賴給|分享到|分享給|\bmeet\b|視訊會議|會議連結|"
        r"雲端硬碟|相簿|聯絡人|通訊錄|機票|航班|\bkeep\b|"
        r"(?:新的?|開一?[個份張]|建立|做一?[個份張]).{0,6}(?:文件|試算表|簡報|表單|記事)", re.I),
    # 「你學到了什麼」「你有在學嗎」「忘掉你學的那個做法」.
    "learned": re.compile(
        r"學到|學會了|學了(?:什麼|甚麼|哪些|多少)|有(?:沒有)?在學|會(?:不會)?(?:自己)?學習|學習(?:能力|紀錄|記錄|成果|了什麼)|"
        r"(?:記住|記下|記得)了?(?:哪些|什麼|甚麼)(?:做法|原則|習慣|規則)|(?:忘掉|忘記|不要記).{0,10}(?:學到|學的|原則|做法|習慣|這個詞)|"
        r"語氣(?:恢復|改回|還原)|越用越(?:懂|聰明)|進步了(?:嗎|沒)|"
        # Memory as a whole (memory_versions): tidied, its versions, going back to one.
        r"(?:整理|清理|檢查|瘦身).{0,4}記憶|記憶.{0,6}(?:整理|版本|備份|還原|復原|恢復|回到|救回)|"
        r"(?:還原|復原|恢復|救回).{0,8}記憶|(?:忘掉|忘記)的.{0,10}(?:記回來|找回來|救回來|還原)|"
        # What 小言 counted as usual (usage_habits): asked about, or taken back.
        r"常用(?:紀錄|記錄|清單|名單)|我(?:都|最)?常(?:用|開|聽|去)(?:什麼|甚麼|哪些)|(?:忘掉|忘記|不要記).{0,6}常(?:用|開|聽|去)|"
        # How fast the owner talks (speaking_pace): asked about, or taken back.
        r"(?:講話|說話)(?:的)?(?:速度|快慢)|我(?:講話|說話)(?:算)?(?:快|慢)"),
    "background": re.compile(
        r"背景|(?:剪|做|弄|跑|算)(?:到哪|好了沒|好了嗎|完了沒|完了嗎|得怎麼樣)|還在(?:剪|做|跑)|(?:影片|那支|那個).{0,6}(?:進度|好了沒|好了嗎)|"
        r"(?:影片|那支|那個).{0,6}(?:不要|別|不用)(?:剪|做)了?"),
    "journal": re.compile(
        r"(?:做了|做過|完成了?|處理了|弄了)(?:哪些|什麼|甚麼|幾件|多少)|工作(?:紀錄|記錄|日誌|清單)|"
        r"歸檔|封存.{0,4}檔|分類.{0,6}(?:檔案|成品|作品|工作)|(?:工作|任務)(?:類別|分類)|"
        r"這類工作|(?:新增|加一個|設定|改).{0,4}(?:類別|分類)"),
    # Running social accounts (2026-11-05): pages, comments, a week of posts, results.
    "social": re.compile(
        r"粉絲專頁|粉絲頁|粉專|粉絲團|經營.{0,4}(?:社群|臉書|fb|脆|ig|threads|帳號)|社群經營|長期任務|"
        r"(?:新|回覆?|回)留言|留言.{0,4}(?:回|有誰)|成效|觸及|按讚數|互動率|"
        # 「幫我看看我脆最近有沒有人留言」 spent its first round asking for these (2026-11-05).
        r"(?:脆|fb|臉書|ig|threads|instagram|粉專|貼文|串文).{0,12}(?:留言|回覆|按讚|粉絲數|追蹤數)|"
        r"(?:留言|回覆).{0,8}(?:脆|fb|臉書|ig|threads|instagram|粉專)|"
        r"排(?:程|好).{0,6}(?:貼文|發文)|(?:一週|一周|每週|這週|下週|七天).{0,6}(?:貼文|內容|發文)|內容規劃|"
        # 「我想看我FB發文數據」 had no social tools (replay, 2026-11-07).
        r"(?:脆|fb|臉書|ig|threads|instagram|粉專|貼文|發文).{0,8}(?:數據|流量|洞察|表現|觀看數|瀏覽數)", re.I),
    "browser": re.compile(
        r"https?://|www\.|\.com|\.tw\b|網址|網站|網頁|瀏覽器|分頁|頁面|chrome|edge|firefox|"
        r"youtube|facebook|\bfb\b|instagram|\big\b|threads|gmail|google\s*(?:文件|表單|地圖)|"
        r"登入|按鈕|表單|填寫|上傳|發文|貼文|留言|購物車|訂票|蝦皮|momo|pchome|實價登錄網|"
        # Music is played in the browser: 「播個周杰倫的歌來聽聽，然後音量小聲一點」 went to
        # the model with only the system tools (replay, 2026-11-07).
        r"播放|播個|播一|播首|聽歌|聽音樂|(?:想|要)聽|(?:工作|流行|輕|放鬆|讀書)音樂", re.I),
    "desktop": re.compile(
        r"視窗|桌面程式|軟體|應用程式|\bapp\b|記事本|小算盤|小畫家|\bline\b|word|excel|"
        r"powerpoint|檔案總管|前景|切換到|另存|螢幕上|畫面上|打開.{0,6}(?:程式|軟體)|"
        r"(?:哪個|哪些|什麼)(?:程式|軟體)|最前面|開著"
        # 「打開我常用的那個資料夾」: the usual one is named in the turn's note; opening
        # it took a round to ask for the tool (2026-11-11).
        r"|(?:打開|開啟|開).{0,8}(?:常用|常開|平常|老地方)"
        # 「錄製30秒」「幫我錄製桌面」 spent a round asking for the tools (2026-11-05).
        r"|錄(?:製|影|螢幕|畫面|桌面)|螢幕錄|停止錄|錄好了沒", re.I),
    "files": re.compile(
        r"檔案|檔名|資料夾|桌面上|下載(?:資料夾|的)|我的文件|\.(?:xlsx|xls|docx|doc|pdf|pptx|"
        r"csv|txt|jpg|jpeg|png|zip|rar|mp3|mp4)\b|整理|搬到|移到|複製到|改名|重新命名|"
        r"回收筒|回收桶|刪掉|刪除|壓縮|解壓|重複的?(?:檔|照片)|復原|"
        # A path named, or a question about what files SAY: 「幫我找 D:\資料 裡面提到「付款」
        # 的文件」 spent its first round asking for these tools (2026-10-25).
        r"[A-Za-z]:[\\/]|提到|寫到|內容(?:有|提到|寫)|包含.{0,8}的(?:文件|檔)|"
        r"文字檔|記事本檔|寫進.{0,6}檔|存成.{0,4}檔", re.I),
    "documents": re.compile(
        r"excel|試算表|表格|word|報告|簡報|投影片|\bppt\b|\bpdf\b|企劃書?|合約|報價單|"
        # A named Word / Excel file: changing 租約.docx got only the file tools, and the model
        # wrote plain text under the .docx name before asking for these (2026-11-07).
        r"\.(?:docx?|xlsx?|pptx|csv)\b|"
        r"圖表|長條圖|柱狀圖|折線圖|圓餅圖|統計圖|"
        r"做成|匯出|排版|文件檔|記帳表|名冊|紀錄檔|會議紀錄|檔給我|整理成(?:一份|檔)|"
        r"發票.{0,12}(?:記帳|照片|拍|帳|整理)|(?:記帳|照片|拍).{0,12}發票|"
        r"(?:開著|正在編輯|正開著|現在開的|打開的).{0,6}(?:檔|表|文件|活頁簿)", re.I),
    "media": re.compile(
        # 「念給我聽／唸出來／朗讀」 are not here: 小言 says it itself (read_it_aloud), and
        # these words brought the audio-FILE tool, which made a WAV to download instead.
        r"圖片|照片|相片|去背|背景|圖檔|這張圖|看圖|語音檔|音檔|配音|heic|heif|"
        r"浮水印|裁切|縮圖|配樂|歌曲|做.{0,4}歌|"
        r"海報|賀卡|卡片|邀請卡|傳單|\bdm\b|封面|插畫|畫一張|畫個|qr\s*code|qrcode|"
        r"行動條碼", re.I),
    "video": re.compile(
        r"影片|短片|短影音|剪輯|剪片|剪成|字幕|動畫|\.(?:mp4|mov|m4v|avi|mkv)\b|\bvideo\b|reels?|"
        r"pexels|pixabay|實拍素材|免版權(?:影片|素材)|"
        r"直式|錄音|音檔|\.(?:mp3|wav|m4a)\b|逐字稿|聽打|配音|vlog|抖音|youtube\s*shorts|"
        # 「這段畫面很晃，幫我防手震」「背景很吵，幫我降噪」 name no film (2026-11-15).
        r"防手震|手震|防抖|畫面.{0,4}(?:很晃|太晃|晃動|穩定)|降噪|去雜音|去除?雜訊|底噪|背景(?:很吵|噪音|雜音)", re.I),
    "system": re.compile(
        r"剪貼簿|剛剛複製|複製的(?:文字|內容)|剪下|貼上的|音量|靜音|大聲一點|小聲一點|印表機|列印|"
        r"網路(?:怪|斷|不通|很慢)|dns|電腦.{0,4}(?:狀態|怎麼了|很慢|健檢|卡|當機|怪怪)|"
        r"磁碟|硬碟|[A-Za-z]\s*槽|(?:還剩|剩下|剩多少|不夠).{0,4}空間|空間(?:不夠|不足|快滿|滿了|變小)|"
        r"(?:清理|清一下|整理一下)(?:電腦|空間|垃圾|暫存)|暫存檔|垃圾檔|資源回收筒|快取|容量(?:不夠|不足|滿)|"
        r"電腦.{0,4}(?:變慢|好慢|好卡|很鈍|跑不動)|記憶體|系統資訊|行事曆|行程表|匯出.{0,4}行程|刪掉.{0,6}行程|取消.{0,6}(?:行程|會議|約)|"
        # 「聲音幫我調35」「聲音太大了，再調小一點」「那個行程刪掉」 (replay, 2026-11-07).
        r"(?:聲音|音量).{0,8}(?:調|大|小|開|關)|(?:調|開)(?:大|小)(?:聲|一點)|"
        r"行程.{0,8}(?:刪|取消|改|移|延)|(?:排進|排入|加進|放進)(?:行程|行事曆)", re.I),
    "skills": re.compile(r"技能|發文風格|學我的|我的風格|助理|助手|小幫手|專員|隊友|職責|上工|交棒|工作流|"
                         r"(?:睡眠|休眠|待機|關機|蓋上|闔上).{0,10}(?:叫醒|喚醒|照樣|繼續|也要|還能|也能)|喚醒|"
                         r"自動化流程", re.I),
    # 手機號碼 / 手機版 / 手機殼 are not the phone being operated.
    "phone": re.compile(r"手機(?!號|版|殼|費|價|套|錢|架|門號)|android|安卓|\badb\b|usb\s*偵錯|無線偵錯", re.I),
    # 信 alone is too common (相信 / 信用卡 / 信心).
    "mail": re.compile(r"gmail|e-?mail|郵件|信箱|收件匣|電子報|廣告信|垃圾信|未讀信|新信|退訂|取消訂閱|"
                       r"扣錢|扣款|自動續(?:訂|約|費)|訂閱(?:費|方案|制)|(?:哪些|什麼).{0,4}訂閱|月費|年費|免費試用|"
                       r"試用(?:期|到期)|(?:google|雲端|帳號).{0,4}(?:空間|容量)|收不到信|"
                       r"(?:整理|清|看|讀|查|封存).{0,4}(?:信件|來信|的信)|寄來的|寄給我的", re.I),
    "security": re.compile(
        r"掃毒|掃描.{0,6}(?:病毒|電腦|檔案|資料夾)|病毒|中毒|防毒|木馬|惡意(?:程式|軟體)|勒索|有沒有毒|有毒嗎|會不會有毒|(?:檔案|程式|軟體|下載|安裝檔).{0,8}(?:安全嗎|能不能開|可以開嗎|敢不敢開)|"
        r"安全檢查|資安|被駭|駭客|入侵|密碼.{0,4}(?:外洩|被盜|被偷|洩漏)|帳號.{0,4}被盜|"
        r"(?:外掛|擴充功能).{0,8}(?:安全|危險|可疑|權限|移除|刪)|可疑的?(?:程式|軟體|外掛)|"
        r"代理(?:服務|伺服器)|跳板|偷用.{0,4}網路|廣告軟體", re.I),
    "lookups": re.compile(
        r"發票|對獎|中獎|有中|空氣|空品|pm\s*2\.?5|aqi|霾|所得稅|報稅|稅金|扣稅|地震|震度|"
        r"詐騙|可疑|釣魚|被騙|騙人|是真的嗎|是不是真的|簡訊|https?://|聲音|語音|男聲|女聲|聲線|"
        r"待機|待命|退下|先休息|去休息|休息吧|(?:不要|別|不用)(?:再)?出聲|等我叫你|叫你再|"
        r"安裝|裝一個|裝個|有沒有裝|下載.{0,6}(?:程式|軟體|app)|用什麼(?:程式|軟體|工具)|"
        r"推薦.{0,6}(?:軟體|工具|程式)|(?:軟體|程式|工具).{0,4}推薦|"
        r"監看|盯著|幫我盯|降價|有貨|補貨|到貨|開賣|一有.{0,10}(?:通知|告訴|跟我說|叫我)|"
        r"離線語音|沒網路.{0,8}(?:聲音|說話|講話|語音)|"
        r"油價|汽油|柴油|加油|無鉛|加滿|一公升|每公升|(?<!\d)(?:92|95|98)(?!\d).{0,6}(?:公升|多少|價)|"
        r"連假|放假|補班|補假|國定假日|彈性放假|要不要上班|上不上班|(?:要|用)?(?:上班|上課|休假)嗎", re.I),
}

# A message that points back at the work just done (「再一個」「第二個」「它」).
_POINTS_BACK_RE = re.compile(
    r"^(?:那|再|繼續|接著|然後|剛剛|剛才|上面|這個|那個|它|第[一二三四五六七八九十\d]+個|換)"
    r"|(?:剛剛|剛才|上面|前面|這個|那個|它|那些|這些)"
    # An edit to what was just made: 「日期改成10月26日」「整體換成藍色系」 after a poster
    # arrived with no picture tool, and the reply said the poster had been redrawn.
    r"|^[^，。]{0,12}(?:改成|改為|換成|改到|調成|調整|加上|加入|再加|多加|刪掉|拿掉|去掉|移除)"
    r"|(?:大一點|小一點|亮一點|暗一點|短一點|長一點|再.{0,4}一點)")

# A short answer to 小言's own question (「要」「不用」「好，請繼續做」) continues the work
# before it: on a free key 「要」 after 「要不要另外存 CapCut 專案？」 was given no video tools,
# and the model opened CapCut instead of cutting the film (2026-10-29).
_SHORT_ANSWER_RE = re.compile(
    r"^(?:要|好|好的|好啊|可以|不要|不用|不需要|對|嗯|ok|是|存|要存|都要|繼續|請繼續|好，?請?繼續(?:做)?|麻煩了?)"
    r"[。！!～~，, ]*$", re.I)

# Families the same conversation used a moment ago. Bounded and short-lived.
_RECENT: dict[str, tuple[float, frozenset[str]]] = {}
_RECENT_LOCK = threading.Lock()
_RECENT_TTL_S = 15 * 60
_RECENT_MAX = 256


def family_of(tool: str) -> set[str]:
    return {fam for fam, tools in FAMILIES.items() if tool in tools}


def _used_families(tools: Iterable[str]) -> set[str]:
    """The families a turn's tools belong to - the smallest ones. 「social」 and 「mail」 are
    the browser family plus five tools each, so every page click counted as running social
    accounts AND sorting Gmail, and each follow-up carried ~1,850 tokens of definitions
    for tools the job never touched. A family that holds another whole family is used only
    when one of its OWN tools was. (A one-tool family is that tool's handle, not a kind of
    work: opening a prefilled page is still browser work.)"""
    used = {str(t) for t in tools or ()}
    fams: set[str] = set()
    for tool in used:
        fams |= family_of(tool)
    for fam in sorted(fams):
        mine = set(FAMILIES[fam])
        inside = [set(FAMILIES[g]) for g in fams
                  if g != fam and len(FAMILIES[g]) > 1 and set(FAMILIES[g]) < mine]
        if inside and not (used & mine) - set().union(*inside):
            fams.discard(fam)
    return fams


def remember_used(conversation_id: str, tools: Iterable[str]) -> None:
    """Record which families this conversation's turn actually used."""
    used = {str(t) for t in tools or ()}
    fams = _used_families(used)
    if not conversation_id or not fams:
        return
    with _RECENT_LOCK:
        before = _RECENT.get(conversation_id)
        if before and time.time() - before[0] <= _RECENT_TTL_S:
            # A turn that stayed inside the job before it keeps that job's family: a click
            # on the Gmail page in the middle of sorting mail is still the mail job, and
            # 「封存它」 next needs the mail tools (review, 2026-11-12).
            fams |= {f for f in before[1] if f in FAMILIES and used <= set(FAMILIES[f])}
        if len(_RECENT) >= _RECENT_MAX:
            oldest = min(_RECENT, key=lambda k: _RECENT[k][0])
            _RECENT.pop(oldest, None)
        _RECENT[conversation_id] = (time.time(), frozenset(fams))


def _recent(conversation_id: str, *, within_s: float = _RECENT_TTL_S) -> frozenset[str]:
    with _RECENT_LOCK:
        entry = _RECENT.get(conversation_id or "")
    if not entry or time.time() - entry[0] > within_s:
        return frozenset()
    return entry[1]


# A short sentence said within a few minutes of a turn that used tools goes on with that
# work, whatever its words: 「對，我確定」, 「下一步」, 「永久刪除」, 「往下滑」, 「選房地產
# 經紀人」 in the middle of a page job each arrived with no browser tools, and the model
# spent a round asking for them (9 % of the owner's real turns, installed records
# 2026-11-12). Naming every such word never ends; what they share is when they are said
# and how short they are. Carrying a family that is not needed costs its definitions once;
# missing one costs a whole model round.
_GOES_ON_WITHIN_S = 180
_GOES_ON_MAX_CHARS = 20


def _a_request_of_its_own(text: str) -> bool:
    """Something a fixed route answers by itself (the weather, the time, a sum, a greeting,
    thanks): a new question, not the next step of the work before it - 「今天天氣如何」
    after a film must not bring the film tools along."""
    try:
        from app.agent import task_complexity

        decision = task_complexity.classify(text)
        return decision.level in (task_complexity.TaskComplexity.L0, task_complexity.TaskComplexity.L1)
    except Exception:  # noqa: BLE001 - not knowing: nothing is carried
        return True


def select_families(message: str, understanding: dict[str, Any] | None = None,
                    conversation_id: str = "") -> set[str]:
    """The families there is evidence for on this turn (possibly none)."""
    text = str(message or "")
    fams: set[str] = set()
    intent = str((understanding or {}).get("intent") or "")
    fams.update(_INTENT_FAMILIES.get(intent, ()))
    for fam, pattern in _WORD_EVIDENCE.items():
        if pattern.search(text):
            fams.add(fam)
    if _POINTS_BACK_RE.search(text) or _SHORT_ANSWER_RE.match(text.strip()):
        fams |= set(_recent(conversation_id))
    elif len(text.strip()) <= _GOES_ON_MAX_CHARS and not _a_request_of_its_own(text):
        fams |= set(_recent(conversation_id, within_s=_GOES_ON_WITHIN_S))
    # Making a document nearly always also finds its source or saves the result: on
    # the owner's machine a 記帳表 request asked for the file tools every time.
    if "documents" in fams:
        fams.add("files")
    fams.discard("code")          # code stays governed by tool_access_policy
    return fams


def narrow(schemas: list[dict], families: Iterable[str]) -> list[dict]:
    """Keep the core, the chosen families, and every tool no family claims."""
    chosen = set(families or ())
    known = {t for tools in FAMILIES.values() for t in tools}
    keep = set(CORE)
    for fam in chosen:
        keep.update(FAMILIES.get(fam, ()))
    kept = [s for s in schemas if s.get("name") in keep or s.get("name") not in known]
    return sorted(kept, key=lambda s: _ORDER.get(str(s.get("name")), len(_ORDER)))


# One fixed order - the always-on tools first, then each family as a block - so the same
# tools always go out the same way, whatever order the families were picked in.
_ORDER: dict[str, int] = {}
for _name in list(CORE) + [t for tools in FAMILIES.values() for t in tools]:
    _ORDER.setdefault(_name, len(_ORDER))


def widen(current: list[dict], all_schemas: list[dict], families: Iterable[str]) -> list[str]:
    """Add the tools of `families` from `all_schemas` to `current`, in place.
    Returns the names added (only tools the turn's policy already allowed)."""
    have = {s.get("name") for s in current}
    wanted: set[str] = set()
    for fam in families or ():
        wanted.update(FAMILIES.get(str(fam), ()))
    added = []
    for schema in all_schemas:
        name = schema.get("name")
        if name in wanted and name not in have:
            current.append(schema)
            have.add(name)
            added.append(name)
    return added


def catalog_text() -> str:
    return "；".join(f"{fam}（{purpose}）" for fam, purpose in FAMILY_PURPOSE.items()
                    if fam != "code")
