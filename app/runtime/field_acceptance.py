"""Field-acceptance guidance for real-machine release testing.

This module turns the privacy-safe field acceptance report into a small
operator checklist. It never creates pass evidence by itself; only
``scripts/record_field_acceptance.py`` can record a reviewed field result.
"""

from __future__ import annotations

from typing import Any

from app.runtime import release_status
from app.runtime.release_requirements import FIELD_LABELS_ZH


CHECK_STEPS: dict[str, list[str]] = {
    "windows_10_clean_install": [
        "在一台沒有預先安裝 Python 的 Windows 10 乾淨電腦上安裝。",
        "用一般使用者權限執行安裝檔，確認不需要打開命令列手動處理。",
        "確認小言球能啟動、登入、文字對話、語音狀態與基本任務。",
        "再測一次語音權限狀態與一個簡單任務，例如打開 YouTube 或現在幾點。",
        "完成後用 record_field_acceptance.py 記錄已去識別化的測試摘要。",
    ],
    "windows_11_clean_install": [
        "在一台沒有預先安裝 Python 的 Windows 11 乾淨電腦上安裝。",
        "用一般使用者權限執行安裝檔，確認安裝、啟動、登入都能完成。",
        "確認小言球視窗、桌面捷徑、解除安裝項目與更新流程正常。",
        "確認首次啟動不會卡在語音套件或背景安裝。",
    ],
    "chinese_account_path": [
        "使用中文 Windows 帳號或含非 ASCII 的使用者路徑測試。",
        "確認安裝、啟動、語音套件、log 與暫存資料都不會因中文路徑失敗。",
        "確認診斷包只記錄去識別化摘要，不回傳完整個人路徑。",
    ],
    "physical_microphone_stt_tts": [
        "用真實筆電或外接麥克風測試，不使用 API 或文字輸入代替。",
        "確認 Windows 麥克風權限已允許 Python 或小言相關程序。",
        "依序測試叫醒、早安、現在幾點、開 YouTube 播放音樂、簡短對話。",
        "觀察文字出現時間、回覆出現時間、開始朗讀時間與是否完整朗讀。",
        "用 record_voice_field_sample.py 記錄實體麥克風辨識與 TTS 開始朗讀樣本。",
    ],
    "windows_sleep_resume": [
        "讓小言保持待機 8 到 12 小時。",
        "讓 Windows 進入睡眠後再喚醒，確認隔天第一次叫醒不需要重開。",
        "確認網路、語音、登入狀態、托盤與 keepalive 會自動恢復。",
    ],
    "slow_unstable_network": [
        "在慢速或不穩定網路下測試首次安裝。",
        "確認下載語音套件、登入、雲端 STT、檢查更新失敗時有明確狀態與重試方式。",
        "確認失敗不會卡死，可以略過語音先進入小言或重新嘗試。",
    ],
    "signed_in_web_tools": [
        "在已登入的瀏覽器狀態下測試 ChatGPT、Claude、Google Docs 等網頁工具。",
        "確認小言能觀察頁面、填寫、提交、等待結果並驗證狀態。",
        "遇到彈窗、登入狀態變化或頁面更新時，要能清楚回報卡在哪一步。",
    ],
    "skill_marketplace_cross_user": [
        "使用者 A 教小言一個技能並確認上傳到官網技能頁。",
        "使用者 B 從技能市集下載並安裝該技能。",
        "確認 B 的小言能使用 A 教的技能，且不取得 A 的私密內容。",
    ],
    "real_upgrade_and_uninstall": [
        "先安裝舊版，再透過更新流程升級到目前版本。",
        "確認更新後仍保持登入、名稱、稱呼、設定與記憶。",
        "從 Windows 設定解除安裝後，確認小言球、背景程序與桌面捷徑都被清乾淨。",
    ],
}


def _label(check_id: str, fallback: str = "") -> str:
    return FIELD_LABELS_ZH.get(check_id) or fallback or check_id


def _missing_rows(status: dict[str, Any]) -> list[dict[str, Any]]:
    field = status.get("field_acceptance") if isinstance(status.get("field_acceptance"), dict) else {}
    rows = field.get("missing_checks") if isinstance(field.get("missing_checks"), list) else []
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        check_id = str(row.get("check_id") or row.get("name") or "").strip()
        if not check_id:
            continue
        out.append({
            "check_id": check_id,
            "label": _label(check_id, str(row.get("label") or "")),
            "validation": str(row.get("validation") or ""),
            "record_count": int(row.get("record_count") or 0),
        })
    return out


def _record_command(check_id: str) -> str:
    return (
        "python scripts/record_field_acceptance.py "
        f"--check {check_id} "
        "--evidence-file <redacted-file> "
        "--summary \"<8-240 chars>\" "
        "--result pass "
        "--installer dist/XiaoyanAI-Setup.exe "
        "--confirm-redacted"
    )


def plan(*, status: dict[str, Any] | None = None) -> dict[str, Any]:
    status = status if isinstance(status, dict) else release_status.summary()
    field = status.get("field_acceptance") if isinstance(status.get("field_acceptance"), dict) else {}
    missing = _missing_rows(status)
    next_check = missing[0] if missing else None
    next_check_id = str((next_check or {}).get("check_id") or "")
    steps = CHECK_STEPS.get(next_check_id, [
        "確認實機環境、安裝流程、登入、語音與基本任務。",
        "完成測試後，準備已去識別化的證據摘要。",
        "使用 record_field_acceptance.py 記錄結果，不要附上 Token、Email 或完整路徑。",
    ]) if next_check else []
    return {
        "schema_version": 1,
        "ready": bool(field.get("all_passed")),
        "passed_count": int(field.get("passed_count") or 0),
        "total_count": int(field.get("total_count") or 0),
        "missing_count": int(field.get("missing_count") or len(missing)),
        "missing_checks": missing,
        "next_check": (
            {
                **next_check,
                "steps": steps,
                "record_command": _record_command(next_check_id),
            }
            if next_check
            else None
        ),
        "recording_rules": [
            "只記錄已去識別化的測試摘要，不記錄聊天內容、帳號、Token、完整路徑或截圖原文。",
            "只有實際在乾淨電腦或指定環境測過後，才能用 record_field_acceptance.py 記錄 pass。",
            "如果測試失敗，請記錄 result fail 與原因，不能為了讓報表通過而改成 pass。",
        ],
        "privacy": "check_ids_counts_steps_and_redacted_record_command_only_no_user_content",
    }
