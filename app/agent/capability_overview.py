"""Product-level capability overview for Xiaoyan AI."""

from __future__ import annotations

from typing import Any

from app.agent import capabilities, capability_catalog


def _wake_name() -> str:
    """Return the user's chosen assistant name, not a hard-coded wake word."""
    from app.voice import wake_names

    return wake_names.configured_name()[:20] or "小言"


def _item(key: str, title: str, detail: str) -> dict[str, str]:
    return {"key": key, "title": title, "detail": detail}


def overview() -> dict[str, Any]:
    snap = capabilities.snapshot()
    stable: list[dict[str, str]] = []
    staged: list[dict[str, str]] = []
    missing: list[dict[str, str]] = []

    if snap["browser"]["available"]:
        stable.append(_item(
            "browser_operation",
            "瀏覽器操作",
            "可讀取目前頁面狀態、尋找按鈕與欄位、填表、點擊、下載與驗證結果；發布或送出仍會走安全確認。",
        ))
    if snap["desktop"]["available"]:
        stable.append(_item(
            "desktop_control",
            "Windows 桌面控制",
            "可在使用者授權後切換視窗、操作常見桌面 UI、使用剪貼簿與前景視窗資訊協助完成任務。",
        ))
        stable.append(_item(
            "local_opening",
            "快速開啟本機資料夾、檔案與軟體",
            "已具備 direct route，可快速開啟檔案總管、下載/桌面/文件等常用資料夾、指定安全路徑、一般檔案與已安裝軟體，例如 LINE、Chrome、Office；可執行檔與腳本不會用低風險開檔路徑直接執行。",
        ))
    if snap["file"]["available"]:
        stable.append(_item(
            "file_workspace",
            "授權資料夾與文件處理",
            "可在已授權工作區內整理檔案、產生報告，並輸出 DOCX、XLSX、PDF、CSV 等任務成果。",
        ))
    if snap["clipboard"]["available"]:
        stable.append(_item(
            "clipboard",
            "剪貼簿協助",
            "可在明確任務下複製、貼上、整理文字，避免把複製貼上誤當成真正完成外部發布。",
        ))
    if snap["image_generation"]["available"]:
        stable.append(_item(
            "image_generation",
            "做圖跟配圖",
            "可產生任務用圖片草稿與本機 artifact；完整商用影像模型可再接後端服務。",
        ))
    if snap["voice_output"]["available"]:
        stable.append(_item(
            "voice_output",
            "語音回覆",
            f"可使用 {snap['voice_output'].get('provider') or 'TTS'} 播報短版回覆；畫面仍保留完整文字與下載連結。",
        ))

    stable.extend([
        _item(
            "standing_orders",
            "排程與例行任務",
            "可建立背景例行任務與通知，任務結果會回到對話與通知中心；封裝時不會把個人排程帶給其他使用者。",
        ),
        _item(
            "personal_environment",
            "認得你這台電腦",
            "可安全讀取可用軟體、目前可見瀏覽器狀態與內建網路工具，協助模型選擇正確工具路線。",
        ),
        _item(
            "long_term_memory",
            "基礎記憶與偏好",
            "可保存使用者名稱、助手暱稱、授權工作區與任務狀態；敏感資料與金鑰不應寫入一般記憶。",
        ),
        _item(
            "voice_input",
            "喚醒詞與語音輸入",
            f"支援使用者自訂助手名稱，例如「{_wake_name()}」。喚醒後進入一段連續對話時間，不應要求每句都叫名字。",
        ),
        _item(
            "proactive_butler",
            "主動管家能力",
            "可做狀態提醒、任務完成通知、長時間待機健康檢查；主動操作仍要遵守安全與確認規則。",
        ),
        _item(
            "everyday_tools",
            "日常雜事",
            "轉成 PDF、拆或合併 PDF、列印、讀 QR Code、錄螢幕、查匯率、統一發票對獎、空氣品質、"
            "排時間關機或重開機、鎖定螢幕、調亮度、安裝或移除程式。",
        ),
        _item(
            "web_ai_tools",
            "交代其他 AI",
            "可以到你瀏覽器裡已登入的 ChatGPT、Gemini、Claude、Copilot 等開新對話、幫你提問並把回答讀回來；"
            "沒登入的會請你先登入。",
        ),
    ])

    stable.extend([
        _item(
            "social_publish",
            "發文到 FB、IG、Threads",
            "用你已登入的瀏覽器寫好、放進發文框，按「發佈」前先問你，發完會確認真的有發出去。",
        ),
        _item(
            "vision_click",
            "看畫面點按鈕",
            "網頁讀不到按鈕名稱時，會看畫面、把按鈕編號後再點，點完確認畫面有變。",
        ),
        _item(
            "video_editing",
            "剪影片",
            "把手機拍的影片剪成短影音：字幕、標題、封面、轉場；也能從一句話做出整支影片。",
        ),
    ])

    staged.extend([
        _item(
            "messenger_apps",
            "LINE / Messenger 訊息處理",
            "LINE 桌面版已有可見視窗路徑：只讀前景 LINE 畫面上看得到的文字，回覆會先輸入草稿並等待使用者確認；正式開放前仍需要可拋棄測試聊天室的真機樣本。官方 connector 仍是後續穩定化方向。",
        ),
        _item(
            "connectors",
            "官方 API / Connector",
            "Google、Microsoft、LINE、Calendar、Mail 等 connector 適合用來降低 UI 操作失敗率。",
        ),
    ])

    missing.extend([
        _item(
            "line_official_connector",
            "LINE 官方帳號 / 個人 LINE connector",
            "目前尚未接完整 LINE Messaging API 或個人 LINE connector；若要穩定回覆 LINE，這會是優先項。",
        ),
        _item(
            "cross_app_workflow_tests",
            "跨 App 工作流驗證",
            "社群發布、留言、私訊、AI 工具串接都需要真機帳號與安全測試，不能只靠離線單元測試宣稱完成。",
        ),
        _item(
            "skill_marketplace",
            "Skill 市集與審核",
            "Skill 上架、版本、權限、審核與撤回流程仍需完整設計，避免第三方技能取得過大權限。",
        ),
    ])

    priorities = [
        "把語音辨識、喚醒詞、三分鐘連續對話與噪音抑制穩定下來，降低誤聽與環境音觸發。",
        "補齊社群發布、LINE 回覆、網路 AI 工具操作的真機驗證，不把填入草稿誤報為已完成。",
        "擴充個人電腦環境理解層，但只讀授權範圍與安全摘要，不讀密碼、cookie 或完整檔案內容。",
        "建立長期記憶的權限與清除機制，讓小言能學習偏好，但使用者能查看、修改、刪除。",
        "把更新、防盜、防駭、乾淨封裝與裝置撤銷流程維持為正式上線門檻。",
    ]

    return {
        "product_goal": "台灣版 J.A.R.V.I.S.：能理解使用者的電腦環境、選工具、完成任務、回報證據，且不假裝成功。",
        "summary": capabilities.summary_sentence(),
        "catalog": {
            "stable": capability_catalog.STABLE_CAPABILITIES,
            "staged": capability_catalog.STAGED_CAPABILITIES,
        },
        "stable": stable,
        "staged": staged,
        "missing": missing,
        "priorities": priorities,
        "principle": "小言可以操作電腦，但不能偷做、不能亂做、不能假裝完成；高風險動作必須確認並留下可驗證結果。",
    }
