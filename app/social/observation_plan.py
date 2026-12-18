"""The observation plan per platform (M9-C): what a future authorised read-only session
looks for, what the owner prepares, what makes it stop, and the user-guided way when
automated access is not clearly allowed. Data for the checklist page and the report."""

from __future__ import annotations

COMMON_PREP = [
    "用測試帳號，不用你的主要帳號（你的 Threads 帳號 11-06 曾被停權過）",
    "人在電腦前：小言會開一個「它自己的」瀏覽器視窗（獨立的設定檔，不會用到你平常 Chrome 裡已登入的帳號）",
    "需要登入時，由你在那個視窗裡自己登入；小言不輸入任何帳號、密碼、驗證碼",
    "觀察期間不要在那個視窗裡做別的事；要停就按「停止」",
    "結束後可以在那個視窗登出，或刪掉小言的觀察用設定檔",
]
COMMON_NEVER = ["發文、留言、按讚、追蹤、分享、傳訊息、加入社團", "按任何送出、發佈、下一步或同意的按鈕",
                "輸入帳號密碼、碰驗證碼或雙重驗證", "存下沒遮蔽的截圖或頁面內容"]
COMMON_HOLD = ["登入牆、驗證碼、雙重驗證、安全檢查", "帳號警告或限制", "看不出是哪個帳號、或看到兩個不同的帳號",
               "帳號不是你指定的那個", "不認得的對話框或彈出視窗（包括 cookie 選擇）", "介面和預期差太多（改版）",
               "網址和畫面的平台對不上", "視窗不是小言自己開的那個"]

PLATFORMS = [
    {"key": "fb_page", "platform": "facebook", "kind": "page", "title": "Facebook 粉絲專頁",
     "url_example": "https://www.facebook.com/<粉專網址>",
     "recognize": ["目前用哪個身分（個人或粉專）", "左側／上方的導覽", "「建立貼文」或「在想些什麼」入口", "相片／影片入口",
                   "是否有「切換為粉專」選項"],
     "risk": "中", "terms": "Meta 條款 3.2 不允許未經許可以自動化方式存取；粉專有官方 Pages API",
     "alternative": "你自己截圖丟給小言辨識；或之後改用官方 Pages API"},
    {"key": "fb_profile", "platform": "facebook", "kind": "profile", "title": "Facebook 個人檔案",
     "url_example": "https://www.facebook.com/",
     "recognize": ["登入的是哪個人（發文框上「在想些什麼，○○？」）", "導覽", "發文入口", "相片／影片入口"],
     "risk": "中高", "terms": "同上；個人檔案沒有任何官方發文 API",
     "alternative": "你自己截圖丟給小言辨識；發文一律由你按最後一下或自己貼上"},
    {"key": "fb_group", "platform": "facebook", "kind": "group", "title": "Facebook 社團",
     "url_example": "https://www.facebook.com/groups/<社團>",
     "recognize": ["是不是社團成員（「加入社團」vs「已加入」）", "能不能發文、要不要管理員審核", "有沒有社團規則要同意",
                   "發文入口與用哪個身分發"],
     "risk": "高", "terms": "同上；社團發文 API 2024-04-22 已移除；社團另有自己的規則",
     "alternative": "只看不發；社團規則與加入一律由你本人處理；發文由你自己貼上"},
    {"key": "ig", "platform": "instagram", "kind": "account", "title": "Instagram",
     "url_example": "https://www.instagram.com/",
     "recognize": ["登入的帳號（導覽列的大頭貼）", "「建立」入口", "建立新貼文的各步驟（選檔→裁切→編輯→說明文字）",
                   "上傳視窗是否讀得到"],
     "risk": "中高（個人帳號）／中（專業帳號）", "terms": "不得在未經許可下以自動化方式存取；專業帳號有官方發文 API",
     "alternative": "你自己截圖丟給小言辨識；專業帳號之後可改用官方 API"},
    {"key": "threads", "platform": "threads", "kind": "account", "title": "Threads",
     "url_example": "https://www.threads.com/",
     "recognize": ["登入的帳號", "「有什麼新鮮事？」入口", "發文框與附加媒體", "未登入時的「使用 Instagram 帳號繼續」"],
     "risk": "中高", "terms": "Threads 條款 3(a) 禁止未經許可的自動化程式；有官方 Threads API",
     "alternative": "你自己截圖丟給小言辨識；之後可改用官方 Threads API"},
]


def plan() -> dict:
    from app.social import observation

    return {"platforms": PLATFORMS, "prep": COMMON_PREP, "never": COMMON_NEVER, "hold": COMMON_HOLD,
            "levels": observation.LEVELS, "acks": observation.REQUIRED_ACKS, "fill_acks": observation.TEST_FILL_ACKS,
            "continue_acks": observation.TEST_CONTINUE_ACKS, "fill_levels": list(observation.FILL_LEVELS),
            "real_enabled": observation.real_sites_enabled(), "max_minutes": observation.MAX_MINUTES,
            "level_lock": observation.locked_level(), "level_names": observation.LEVEL_NAMES,
            "personal": {"pages": observation.PERSONAL_PAGES, "acks": observation.PERSONAL_ACKS,
                         "page_acks": observation.PERSONAL_PAGE_ACKS, "own_page_what": observation.OWNED_PAGE_WHAT,
                         "page_composer_acks": observation.PERSONAL_PAGE_COMPOSER_ACKS,
                         "page_fill_acks": observation.PERSONAL_PAGE_FILL_ACKS,
                         "page_continue_acks": observation.PERSONAL_PAGE_CONTINUE_ACKS,
                         "draft_max_chars": observation.DRAFT_MAX_CHARS,
                         "composer_may_not": list(observation.PERSONAL_COMPOSER_MAY_NOT),
                         "wait_s": observation.OWNER_TAB_WAIT_S,
                         "max_minutes": observation.PERSONAL_MAX_MINUTES, "retained": observation.PERSONAL_RETAINED,
                         "stop_when": list(observation.PERSONAL_STOP_WHEN), "may_not": list(observation.PERSONAL_MAY_NOT),
                         "where": {observation.OWNER_TAB: "你自己在平常的 Chrome 打開這一頁、放在最前面",
                                   observation.OWN_PROFILE: "小言觀察專用的瀏覽器"}}}
