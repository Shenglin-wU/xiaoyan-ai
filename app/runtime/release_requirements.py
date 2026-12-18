"""Single source of truth for physical release-acceptance requirements."""

FIELD_REQUIREMENTS = (
    ("windows_10_clean_install", "Windows 10 clean machine install as a standard user"),
    ("windows_11_clean_install", "Windows 11 clean machine install as a standard user"),
    ("chinese_account_path", "Chinese Windows account path"),
    ("physical_microphone_stt_tts",
     "Physical microphone permission, calibration, recognition, and TTS playback"),
    ("windows_sleep_resume", "8-12 hour standby plus real Windows sleep/resume"),
    ("slow_unstable_network", "Slow or unstable network during first install and cloud STT"),
    ("signed_in_web_tools",
     "Signed-in ChatGPT, Claude, and Google Docs observe-fill-submit-verify flow"),
    ("skill_marketplace_cross_user",
     "User A teaches and uploads a skill; User B downloads and installs it from the marketplace"),
    ("real_upgrade_and_uninstall",
     "Real update from previous installer and uninstall from Windows Settings"),
)

FIELD_CHECK_IDS = tuple(item[0] for item in FIELD_REQUIREMENTS)
FIELD_LABELS = {item[0]: item[1] for item in FIELD_REQUIREMENTS}
FIELD_LABELS_ZH = {
    "windows_10_clean_install": "Windows 10 乾淨電腦安裝，一般使用者權限",
    "windows_11_clean_install": "Windows 11 乾淨電腦安裝，一般使用者權限",
    "chinese_account_path": "中文 Windows 帳號路徑安裝與啟動",
    "physical_microphone_stt_tts": "實體麥克風權限、校準、語音辨識與朗讀",
    "windows_sleep_resume": "8 到 12 小時待機，加上 Windows 睡眠與喚醒恢復",
    "slow_unstable_network": "慢速或不穩定網路下的首次安裝與雲端 STT",
    "signed_in_web_tools": "已登入 ChatGPT、Claude、Google Docs 的觀察、填寫、提交、驗證流程",
    "skill_marketplace_cross_user": "A 用戶教小言技能並上傳官網，B 用戶下載並安裝學習",
    "real_upgrade_and_uninstall": "從舊版安裝檔實際更新，並從 Windows 設定解除安裝",
}
