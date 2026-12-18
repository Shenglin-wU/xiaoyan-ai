"""Single product capability catalog.

This is product-facing wording, not tool schemas. Keep it factual: stable means
there is a concrete local path; staged means the path exists conceptually but
needs more integration or real-machine verification.
"""

from __future__ import annotations

STABLE_CAPABILITIES = [
    {
        "key": "browser_operation",
        "title": "瀏覽器操作",
        "detail": "可操作使用者已登入的正常瀏覽器，並透過驗證結果避免假裝完成。",
    },
    {
        "key": "desktop_control",
        "title": "Windows 桌面操作",
        "detail": "可操作可見視窗、按鈕與桌面 UI；高風險動作仍需確認。",
    },
    {
        "key": "local_opening",
        "title": "本機資料夾、檔案與軟體開啟",
        "detail": "可快速開啟檔案總管、常用資料夾、指定安全路徑、一般檔案與已安裝軟體，例如 LINE、Chrome、Office；可執行檔與腳本不走低風險開檔路徑。",
    },
    {
        "key": "file_workspace",
        "title": "授權資料夾與文件",
        "detail": "只在授權工作區內整理檔案、讀取文件，並可輸出 PDF、DOCX、XLSX、CSV。",
    },
    {
        "key": "voice_input",
        "title": "語音待命與自訂喚醒名",
        "detail": "使用使用者設定的小言名字作為喚醒詞，支援短確認、取消、待機與三分鐘接續對話窗。",
    },
    {
        "key": "voice_output",
        "title": "語音回覆",
        "detail": "可朗讀精簡回覆，並支援打斷與長時間待機 keepalive 診斷。",
    },
    {
        "key": "personal_environment",
        "title": "認得你這台電腦",
        "detail": "可理解可用軟體、可見瀏覽器狀態與內建工具路線；不偷讀 cookie、密碼或完整歷史。",
    },
    {
        "key": "memory",
        "title": "使用者偏好與記憶",
        "detail": "可記住使用者明確提供的稱呼、地區、習慣與偏好；不保存金鑰或密碼。",
    },
]

STAGED_CAPABILITIES = [
    {
        "key": "authorized_habits",
        "title": "授權後的常用網站/書籤索引",
        "detail": "下一版適合讓使用者明確授權後建立常用網站索引，不讀 cookie、密碼或完整瀏覽歷史。",
    },
    {
        "key": "cross_app_workflows",
        "title": "跨 App 發文、留言、LINE 回覆",
        "detail": "核心安全與確認已具備，仍需要更多真機平台流程驗證才適合正式開放。",
    },
    {
        "key": "line_visible_messaging",
        "title": "LINE 可見訊息讀取與回覆",
        "detail": "已有桌面可見視窗路徑：只讀前景 LINE 畫面上看得到的文字，回覆先放入草稿並等待確認；正式開放前仍需可拋棄測試聊天室的實機樣本。",
    },
    {
        "key": "auto_update_ux",
        "title": "完整自動更新 UX",
        "detail": "已具備簽章更新與乾淨 release，還可補版本差異、同意更新與安裝後回報。",
    },
]


def stable_keys() -> set[str]:
    return {c["key"] for c in STABLE_CAPABILITIES}
