"""Deterministic release-readiness answers for the desktop orb.

This is a local status inquiry, not an LLM task.  It reads the privacy-safe
runtime release status summary and answers in plain Traditional Chinese.
"""

from __future__ import annotations

import re
from typing import Any

from app.agent import progress
from app.runtime import release_status


_RE = re.compile(
    r"(?:正式上線|上線驗收|驗收狀態|release\s*status|production\s*ready|beta\s*ready|能不能正式|可以正式)",
    re.I,
)
# About 小言 itself: 「這份合約可以正式簽了嗎？」 got 小言's release report.
_ABOUT_SELF_RE = re.compile(r"小言|你(?:現在|目前)?(?:可以|能不能|能)|你的|這個(?:產品|軟體|app)|賈維斯", re.I)

_GATE_LABELS = {
    "package_and_architecture": "安裝包與架構",
    "understanding_baseline": "理解基準",
    "synthetic_stt_baseline": "語音辨識基準",
    "official_site_update": "官網與下載更新",
    "skill_marketplace_cross_user": "技能市場跨用戶下載安裝",
    "live_task_and_voice_quality": "真實任務與語音品質樣本",
    "local_operation_field": "本機操作實機樣本",
    "eight_hour_soak": "8 小時待機",
    "physical_field_matrix": "乾淨電腦實機驗收矩陣",
}

_FIELD_LABELS = {
    "windows_10_clean_install": "Windows 10 乾淨電腦安裝",
    "windows_11_clean_install": "Windows 11 乾淨電腦安裝",
    "chinese_account_path": "中文帳號路徑",
    "physical_microphone_stt_tts": "實體麥克風、語音辨識與朗讀",
    "windows_sleep_resume": "Windows 睡眠與喚醒恢復",
    "slow_unstable_network": "慢速或不穩定網路",
    "signed_in_web_tools": "已登入網頁工具操作",
    "real_upgrade_and_uninstall": "真實更新與解除安裝",
}


# Said with no subject it is about 小言 (「現在可以正式上線嗎？」); naming something
# else makes it about that thing (「這份合約可以正式簽了嗎？」).
_BARE_WORDS_RE = re.compile(
    r"正式上線|上線驗收|驗收狀態|能不能正式|可以正式|現在|目前|已經|還|你|了|的|嗎|呢|吧|上線|可以|能|"
    r"幫我|請|看一下|查一下|看|查|告訴我|一下|狀態|進度|情況|"
    r"release\s*status|production\s*ready|beta\s*ready|[\s，,。.！!？?]", re.I)


def is_release_status_question(text: str) -> bool:
    t = text or ""
    if not _RE.search(t):
        return False
    return bool(_ABOUT_SELF_RE.search(t)) or not _BARE_WORDS_RE.sub("", t)


def _gate_label(name: Any) -> str:
    raw = str(name or "")
    return _GATE_LABELS.get(raw, raw)


def _field_label(row: dict[str, Any]) -> str:
    check_id = str(row.get("check_id") or "")
    return _FIELD_LABELS.get(check_id) or str(row.get("label") or check_id)


def _voice_line(status: dict[str, Any]) -> str:
    voice = status.get("voice") if isinstance(status.get("voice"), dict) else {}
    recognition = voice.get("recognition") if isinstance(voice.get("recognition"), dict) else {}
    tts = voice.get("tts") if isinstance(voice.get("tts"), dict) else {}
    rec_count = int(recognition.get("count") or 0)
    rec_required = int(recognition.get("required") or 0)
    tts_count = int(tts.get("physical_start_samples") or 0)
    tts_required = int(tts.get("required") or 0)
    if rec_required <= 0 and tts_required <= 0:
        return "語音驗收狀態：目前沒有可用的語音驗收報告。"
    return (
        f"語音驗收狀態：實體麥克風辨識 {rec_count}/{rec_required}，"
        f"開始朗讀延遲樣本 {tts_count}/{tts_required}。"
    )


def _field_line(status: dict[str, Any]) -> str:
    field = status.get("field_acceptance") if isinstance(status.get("field_acceptance"), dict) else {}
    missing = [row for row in (field.get("missing_checks") or []) if isinstance(row, dict)]
    missing_count = int(field.get("missing_count") or len(missing))
    if missing_count <= 0:
        return "實機驗收矩陣：已全部通過。"
    names = "、".join(_field_label(row) for row in missing[:4])
    suffix = "。" if missing_count <= 4 else f"等 {missing_count} 項。"
    return f"實機驗收矩陣：還缺 {names}{suffix}"


def _clean_next_action(text: str) -> str:
    cleaned = str(text or "").strip().rstrip("。；;")
    if "沒有任何 physical_mic 回覆列" in cleaned or "沒有任何 實體麥克風路徑 回覆列" in cleaned:
        return "目前還沒有從實體麥克風觸發到小言回覆與開始朗讀的紀錄"
    replacements = {
        "physical_mic": "實體麥克風路徑",
        "CLI preflight": "命令列預檢",
        "native voice": "桌面球語音",
        "TTS": "語音朗讀",
        "STT": "語音辨識",
    }
    for old, new in replacements.items():
        cleaned = cleaned.replace(old, new)
    return cleaned


def answer(text: str = "") -> dict | None:
    if not is_release_status_question(text):
        return None
    status = release_status.summary()
    formal = status.get("formal") if isinstance(status.get("formal"), dict) else {}
    beta = status.get("beta") if isinstance(status.get("beta"), dict) else {}
    passed = formal.get("release_gate_passed") is True
    beta_ready = beta.get("beta_ready") is True
    score = formal.get("evidence_score")
    missing = [_gate_label(name) for name in (formal.get("missing_required_gates") or [])]

    if passed:
        headline = "目前正式上線驗收已通過。"
    elif beta_ready:
        headline = "目前可以開放有限 Beta 測試，但還不能宣稱正式版。"
    else:
        headline = "目前還不適合對外開放測試，仍有必要項目未通過。"

    lines = [headline]
    if score is not None:
        lines.append(f"目前正式驗收證據分數是 {score}/90。")
    if missing:
        lines.append("尚未通過：" + "、".join(missing) + "。")
    lines.append(_voice_line(status))
    lines.append(_field_line(status))
    next_actions = [_clean_next_action(str(item)) for item in (status.get("next_actions") or []) if item][:3]
    if next_actions:
        lines.append("下一步：" + "；".join(next_actions) + "。")

    message = "\n".join(lines)
    return {
        "status": progress.DONE,
        "friendly_message": message,
        "steps": [],
        "confirmation": None,
        "context_update": {"release_status": {
            "release_gate_passed": passed,
            "beta_ready": beta_ready,
            "missing_required_gates": formal.get("missing_required_gates") or [],
        }},
        "meta": {
            "reason": "release_status_inquiry",
            "tool_loop": False,
            "quality_intent": "release_status_inquiry",
        },
    }
