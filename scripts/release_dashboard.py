"""One-page release dashboard for the 90-point Xiaoyan gate.

Read-only, privacy-safe. It aggregates existing reports into the current stage,
blocking evidence classes, artifact hashes, and the next concrete commands.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SCRIPTS))

import release_gap_summary  # noqa: E402
import field_quality_readiness  # noqa: E402
import goal_acceptance_matrix  # noqa: E402
import line_visible_probe  # noqa: E402
import local_operation_field_readiness  # noqa: E402
import voice_evidence_preflight  # noqa: E402
from app.runtime import marketplace_evidence  # noqa: E402


def _read(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _sha_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").split()[0].strip().lower()
    except (OSError, IndexError):
        return ""


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def _refresh_safe_operator_reports(root: Path = ROOT) -> None:
    """Refresh privacy-safe operator reports for the real workspace only.

    These reports do not read message content, screenshots, accounts, tokens,
    clipboard, or full paths. They keep the dashboard current while avoiding
    side effects in tmp-path unit tests.
    """
    try:
        if root.resolve() != ROOT.resolve():
            return
    except OSError:
        return
    reports = root / "reports"
    voice_report = voice_evidence_preflight.build_report()
    _write_json(reports / "voice-evidence-preflight.json", voice_report)
    _write_json(
        reports / "field-quality-readiness.json",
        field_quality_readiness.readiness(voice_preflight=voice_report),
    )
    _write_json(
        reports / "line-visible-probe.json",
        line_visible_probe.build_report(),
    )
    local_field_input = _read(reports / "local-operation-field-session-run.json")
    _write_json(
        reports / "local-operation-field-readiness.json",
        local_operation_field_readiness.readiness(local_field_input),
    )
    goal_matrix = goal_acceptance_matrix.build(root)
    _write_json(reports / "goal-acceptance-matrix.json", goal_matrix)
    goal_acceptance_matrix.write_markdown(
        goal_matrix, reports / "goal-acceptance-matrix.md"
    )


def _web_release_manifest(root: Path = ROOT) -> dict[str, Any]:
    path = root.parent / "xiaoyan-web" / "release_manifest.json"
    data = _read(path)
    installer = _read(root / "dist" / "installer-report.json")
    packet = _read(root / "reports" / "public-release-packet.json")
    release = packet.get("release") if isinstance(packet.get("release"), dict) else {}
    expected = {
        "version": str(installer.get("version") or ""),
        "sha256": str(installer.get("sha256") or "").strip().lower(),
        "download_url": str(release.get("download_url") or ""),
    }
    current = {
        "version": str(data.get("version") or ""),
        "sha256": str(data.get("sha256") or "").strip().lower(),
        "download_url": str(data.get("download_url") or ""),
    }
    return {
        "present": bool(data),
        "path": str(path),
        "current": current,
        "expected": expected,
        "matches_current_release": bool(data) and all(
            current.get(key) == value for key, value in expected.items() if value
        ),
        "privacy": "public_release_metadata_only_no_tokens_no_passwords",
    }


def _quality_session_guide(quality: dict[str, Any],
                           quality_session: dict[str, Any] | None) -> dict[str, Any]:
    current_missing = [
        row for row in (quality.get("missing_samples") or [])
        if isinstance(row, dict) and row.get("name")
    ]
    current_missing_names = {str(row.get("name")) for row in current_missing}
    original_missing = [
        row for row in (((quality_session or {}).get("quality_gate") or {})
                        .get("missing_samples") or [])
        if isinstance(row, dict)
    ]
    shown_missing = [
        row for row in original_missing
        if str(row.get("name")) in current_missing_names
    ]
    obsolete_missing = [
        row for row in original_missing
        if str(row.get("name")) not in current_missing_names
    ]
    return {
        "present": bool(quality_session),
        "json": "reports/field-quality-session.json",
        "markdown": "reports/field-quality-session.md",
        "missing_samples": shown_missing,
        "current_missing_samples": current_missing,
        "obsolete_missing_samples": obsolete_missing,
        "next_task_count": len((quality_session or {}).get("next_task_prompts") or []),
        "next_voice_count": len((quality_session or {}).get("next_voice_prompts") or []),
        "privacy": (quality_session or {}).get("privacy"),
        "note": "missing_samples_filtered_by_latest_quality_readiness",
    }


def _skill_marketplace_evidence(skill_smoke: dict[str, Any]) -> dict[str, Any]:
    validation = marketplace_evidence.validate(skill_smoke)
    existing = skill_smoke.get("marketplace_evidence")
    if not isinstance(existing, dict):
        existing = {}
    read_only = skill_smoke.get("read_only") if isinstance(skill_smoke.get("read_only"), dict) else {}
    publish = skill_smoke.get("publish_test_skill") if isinstance(skill_smoke.get("publish_test_skill"), dict) else {}
    read_only_verified = bool(read_only.get("download_install_verified"))
    publish_verified = bool(publish.get("cross_user_verified"))
    latest_verified_skill: dict[str, Any] = {}
    if publish_verified:
        latest_verified_skill = {
            "source": "publish_test_skill",
            "skill_id": publish.get("skill_id"),
            "row_id": publish.get("row_id"),
        }
    elif read_only_verified:
        latest_verified_skill = {
            "source": "read_only_public_marketplace",
            "skill_id": None,
            "row_id": None,
        }
    observed_verified = bool(read_only_verified or publish_verified)
    return {
        **existing,
        "public_list_skill_count": int(read_only.get("skill_count") or 0),
        "read_only_download_install_verified": read_only_verified,
        "publish_test_skill_verified": publish_verified,
        "verified_public_skill_count": 1 if validation["passed"] else 0,
        "latest_verified_skill": latest_verified_skill if validation["passed"] else {},
        "cross_user_learning_verified": validation["passed"],
        "observed_cross_user_learning_verified": observed_verified,
        "formal_validation": validation,
        "derived_from_legacy_report": not validation["passed"],
        "privacy": "counts_ids_and_reason_codes_only_no_tokens_no_passwords_no_skill_private_content",
    }


MOJIBAKE_MARKERS = (
    "\ufffd",
    "\u5699",
    "\u64a0\ue434",
    "\u96a4\ued68",
    "\u8763\u7b84",
    "\u929d",
    "\u6470",
    "\u95ae",
    "\u9788",
    "\u877b",
)


def _clean_action_text(text: str) -> str:
    text = str(text)
    if any(marker in text for marker in MOJIBAKE_MARKERS):
        if "POST /api/skills/upload-queue/retry" in text:
            return (
                "技能市場上傳佇列仍有使用者教學技能待送出；桌面端登入後請呼叫 "
                "POST /api/skills/upload-queue/retry，或重啟對話球讓它重試。"
            )
        return "偵測到舊報告文字編碼異常；請重新產生對應報告後再刷新 dashboard。"
    replacements = {
        "Let live soak continue; remaining_s_for_8h=": "讓目前待機測試繼續跑完；距離 8 小時還剩 ",
        "Auto-promote watcher is waiting for the soak to finish; it will refresh ": "auto-promote watcher 正在等待待機測試完成；完成後會刷新 ",
        "Collect real product task/voice samples; first missing metrics: ": "請收集真實產品任務/語音樣本；目前優先缺少：",
        "Voice quality: TTS engine is available ": "語音品質：TTS 引擎可用 ",
        "Voice quality: TTS rows exist but are not from physical_mic; test through the native desktop orb microphone path.": "語音品質：已有 TTS rows，但不是 physical_mic 來源；請走 native 桌面球麥克風路徑測試。",
        "Operation speed: ": "操作速度：",
        "Local operation contract preflight passes; collect real desktop-orb field samples next.": "本機操作合約 preflight 已通過；下一步請收集桌面對話球的真實實機樣本。",
        "Local operation field readiness: ": "本機操作實機 readiness：",
        "LINE visible probe: ": "LINE 可見畫面 probe：",
        "Voice evidence: ": "語音證據：",
        "Skill marketplace token: ": "技能市場 token：",
        "Skill marketplace preflight failed; run: ": "技能市場 preflight 失敗；請執行：",
        "Record physical field evidence; first command: ": "記錄實體 field evidence；第一個指令：",
        "Generate the current field packet: ": "產生目前版本 field packet：",
        "Run: python scripts/formal_release_gate.py --enforce": "執行：python scripts/formal_release_gate.py --enforce",
        "LINE send remains untested; test only in a disposable chat with --include-send --i-understand-line-send.": "LINE 送出尚未測試；只能在一次性測試聊天室中加上 --include-send --i-understand-line-send 測試。",
    }
    for old, new in replacements.items():
        if text.startswith(old):
            text = new + text[len(old):]
    return text


def _clean_text_value(text: Any) -> Any:
    if not isinstance(text, str):
        return text
    if text == "field evidence only when run against the real product UI with operator confirmation":
        return "只有透過真實產品 UI 並加上 operator confirmation 執行時，才算正式實機證據。"
    if text == "does_not_replace_physical_windows_installer_microphone_or_signed_in_web_tests":
        return "這是安裝包自動煙霧測試，不能取代實體 Windows 安裝、麥克風與登入網頁工具實測。"
    if text == "package_tree_replacement_test_not_physical_windows_installer_upgrade":
        return "這是 package tree 更新保留狀態測試，不能取代真實 Windows Installer 更新實測。"
    return _clean_action_text(text)


def _clean_action_list(items: Any) -> list[str]:
    return [_clean_action_text(str(item)) for item in (items or []) if item]


def _stage(formal: dict[str, Any], gap: dict[str, Any],
           field: dict[str, Any], quality: dict[str, Any],
           official_site: dict[str, Any] | None = None) -> str:
    if formal.get("release_gate_passed") is True:
        return "ready_to_publish"
    installer = formal.get("installer_integrity") or {}
    if installer.get("passed") is not True:
        return "fix_packaging"
    if official_site and official_site.get("required_ok") is False:
        return "deploy_official_site"
    live_soak = gap.get("live_soak") or {}
    if "eight_hour_soak" in set(formal.get("missing_required_gates") or []):
        if live_soak.get("running") is True and live_soak.get("stale") is True:
            return "restart_stale_soak_monitor"
        if live_soak.get("running") is True and live_soak.get("healthy_now") is True:
            return "waiting_for_8h_soak"
        return "fix_or_restart_soak"
    if quality.get("evidence_ready") is not True:
        return "collect_live_quality_samples"
    if field.get("all_passed") is not True:
        return "collect_physical_field_records"
    return "rerun_formal_gate"


def _next_actions(stage: str, gap: dict[str, Any], field: dict[str, Any],
                  quality: dict[str, Any], packet: dict[str, Any] | None = None,
                  quality_session: dict[str, Any] | None = None,
                  official_site: dict[str, Any] | None = None,
                  skill_smoke: dict[str, Any] | None = None,
                  skill_preflight: dict[str, Any] | None = None,
                  public_release: dict[str, Any] | None = None,
                  operation_speed: dict[str, Any] | None = None,
                  local_operation: dict[str, Any] | None = None,
                  local_operation_field: dict[str, Any] | None = None,
                  local_operation_field_readiness: dict[str, Any] | None = None,
                  web_manifest: dict[str, Any] | None = None,
                  quality_audit: dict[str, Any] | None = None,
                  voice_preflight: dict[str, Any] | None = None,
                  voice_tts_self_test: dict[str, Any] | None = None,
                  auto_promote: dict[str, Any] | None = None,
                  line_visible_probe: dict[str, Any] | None = None,
                  package_coldstart: dict[str, Any] | None = None,
                  package_update: dict[str, Any] | None = None) -> list[str]:
    actions: list[str] = []
    packet = packet or {}
    if stage == "deploy_official_site":
        release = (public_release or {}).get("release") or {}
        env = (public_release or {}).get("render_env") or {}
        if release.get("tag") and release.get("download_url"):
            probe = release.get("asset_probe") if isinstance(release.get("asset_probe"), dict) else {}
            if probe and probe.get("ok") is not True:
                actions.append(
                    "GitHub Release 安裝檔目前還不能下載："
                    f"status={probe.get('status')} reason={probe.get('reason') or 'not_available'}。"
                )
                actions.append(
                    "請建立或更新 GitHub Release "
                    f"{release.get('tag')}，並上傳 {release.get('asset_name')}；URL：{release.get('download_url')}"
                )
            else:
                suffix = (
                    "本機官網 release_manifest.json 已同步"
                    if (web_manifest or {}).get("matches_current_release")
                    else "請套用到 Render env"
                )
                actions.append(
                    f"公開安裝檔 URL 已可下載；{suffix}：{release.get('download_url')}"
                )
        if (web_manifest or {}).get("matches_current_release"):
            actions.append(
                "本機 xiaoyan-web release_manifest.json 已符合目前安裝檔；"
                "請推送 xiaoyan-web 並重新部署 Render。"
            )
        elif env.get("LATEST_APP_VERSION") and env.get("WIN_DOWNLOAD_SHA256"):
            env_parts = [f"LATEST_APP_VERSION={env.get('LATEST_APP_VERSION')}"]
            if env.get("WIN_DOWNLOAD_URL"):
                env_parts.append(f"WIN_DOWNLOAD_URL={env.get('WIN_DOWNLOAD_URL')}")
            env_parts.append(f"WIN_DOWNLOAD_SHA256={env.get('WIN_DOWNLOAD_SHA256')}")
            actions.append(
                "請更新 Render env：" + ", ".join(env_parts)
            )
        bad = [
            str(row.get("name"))
            for row in (official_site or {}).get("checks", [])
            if row.get("required") and not row.get("ok")
        ]
        actions.append(
            "請部署 xiaoyan-web 到 Render，然後重跑：python scripts/official_site_readiness.py"
        )
        actions.append(f"目前缺少的必要公開端點：{', '.join(bad) or 'unknown'}。")
    if stage == "waiting_for_8h_soak":
        soak = gap.get("live_soak") or {}
        remaining_s = soak.get("remaining_s_for_8h")
        actions.append(f"讓目前待機測試繼續跑完；距離 8 小時還剩 {remaining_s} 秒。")
        if (auto_promote or {}).get("waiting") is True:
            status = (auto_promote or {}).get("live_status") or {}
            actions.append(
                "auto-promote watcher 正在等待待機測試完成；完成後會刷新 "
                "formal_release_gate.py、release_gap_summary.py、release_dashboard.py。"
                f"last_checked={auto_promote.get('checked_at')}，sample_count={status.get('sample_count')}。"
            )
        else:
            actions.append(
                "待機測試完成後，請重跑：python scripts/formal_release_gate.py 與 "
                "python scripts/release_dashboard.py"
            )
    elif stage == "fix_or_restart_soak":
        actions.append("重啟待機測試前，請先檢查 reports/standby-soak-live-current.json 的失敗原因。")
    elif stage == "restart_stale_soak_monitor":
        soak = gap.get("live_soak") or {}
        actions.append(
            "待機測試報告已 stale；請停止重複或舊的 monitor process，再啟動新的待機監控。"
        )
        actions.append(
            "確認 last_sample_age_s="
            f"{soak.get('last_sample_age_s')} 低於 stale_after_s={soak.get('stale_after_s')}。"
        )
    if quality.get("evidence_ready") is not True:
        missing = quality.get("missing_samples") or []
        names = ", ".join(str(row.get("name")) for row in missing[:4] if isinstance(row, dict))
        actions.append(f"請收集真實產品任務/語音樣本；目前優先缺少：{names}。")
        voice_runtime = gap.get("voice_runtime_diagnostics") or {}
        if voice_runtime.get("diagnostic_hint") == "tts_engine_available_but_no_physical_reply_start_evidence":
            actions.append(
                "語音品質：TTS 引擎可用 "
                f"({voice_runtime.get('tts_selected') or 'provider unknown'}), "
                "但還沒有實體對話球的開始朗讀樣本；請用桌面球麥克風測試並等小言開始說話。"
            )
        voice_audit = (quality_audit or {}).get("voice_events") or {}
        tts_diag = voice_audit.get("tts_response_diagnostic") or {}
        if int(tts_diag.get("response_count") or 0) <= 0:
            if voice_tts_self_test and voice_tts_self_test.get("ok") is True:
                actions.append(
                    "語音品質：桌面 TTS 自測可以開始朗讀；現在請收集正式 physical_mic "
                    "語音指令，並等小言開始說話。"
                )
            else:
                reason = ""
                if voice_tts_self_test:
                    reason = f" Last self-test reason={voice_tts_self_test.get('reason') or 'unknown'}."
                actions.append(
                    "語音品質：尚未有 TTS response-start rows；請先跑 "
                    "python scripts/voice_tts_self_test.py，接著在一次真實麥克風指令後跑 "
                    f"/api/voice/diagnostics 或匯出 runtime 診斷包。{reason}"
                )
        elif int(voice_audit.get("physical_response_count") or 0) <= 0:
            actions.append(
                "語音品質：已有 TTS rows，但不是 physical_mic 來源；請走 native 桌面球麥克風路徑測試。"
            )
        if not quality_session:
            actions.append("產生實機品質測試指引：python scripts/field_quality_session.py")
    if operation_speed:
        for item in (operation_speed.get("next_actions") or [])[:3]:
            if item and item not in actions:
                actions.append(f"操作速度：{item}")
    if local_operation and local_operation.get("passed") is not True:
        actions.append("本機操作 preflight 失敗；請執行：python scripts/local_operation_preflight.py")
    elif local_operation and local_operation.get("passed") is True:
        actions.append("本機操作合約 preflight 已通過；下一步請收集桌面對話球的真實實機樣本。")
    if stage != "ready_to_publish" and not local_operation_field:
        actions.append(
            "收集本機/LINE 實機樣本："
            "python scripts/local_operation_field_session.py --operator-confirm"
        )
    elif (stage != "ready_to_publish"
          and (local_operation_field.get("mode") != "product_http"
               or int(local_operation_field.get("sent_count") or 0) <= 0)):
        actions.append(
            "本機/LINE field sampler 尚未送出產品任務；請在小言執行中用 --operator-confirm 重跑。"
        )
    elif (stage != "ready_to_publish"
          and local_operation_field_readiness
          and local_operation_field_readiness.get("passed") is not True):
        missing = [
            str(item).split(":", 1)[-1]
            for item in (local_operation_field_readiness.get("blockers") or [])
            if str(item).startswith("required_local_task_not_passed:")
        ]
        if missing:
            actions.append(
                "本機/LINE 實機樣本不完整；缺少 task ids："
                + ", ".join(missing)
                + "。"
            )
    elif stage != "ready_to_publish" and not local_operation_field.get("include_send"):
        actions.append(
            "LINE 讀取/草稿/開啟樣本已完成；LINE 送出尚未測試。"
            "只能在一次性測試聊天室中加上 --include-send --i-understand-line-send 測試送出。"
        )
    if stage != "ready_to_publish" and local_operation_field_readiness:
        for item in (local_operation_field_readiness.get("next_actions") or [])[:2]:
            if item and item not in actions:
                actions.append(f"本機操作實機 readiness：{item}")
        if any(
            str(blocker).endswith(":task-34") or str(blocker).endswith(":task-35")
            for blocker in (local_operation_field_readiness.get("blockers") or [])
        ):
            for item in (line_visible_probe or {}).get("next_actions") or []:
                if item and item not in actions:
                    actions.append(f"LINE 可見畫面 probe：{item}")
                    break
    if voice_preflight:
        for item in (voice_preflight.get("next_actions") or [])[:3]:
            if item and item not in actions:
                actions.append(f"語音證據：{item}")
    if skill_smoke:
        for item in (skill_smoke.get("desktop_token_next_actions") or [])[:2]:
            if item and item not in actions:
                actions.append(f"Skill marketplace token: {item}")
        queue = skill_smoke.get("local_upload_queue") or {}
        queued = int(queue.get("queued") or 0) if str(queue.get("queued") or "0").isdigit() else 0
        if queued > 0:
            actions.append(
                "技能市場上傳佇列仍有使用者教學技能待送出；桌面端登入後請呼叫 "
                "POST /api/skills/upload-queue/retry，或重啟對話球讓它重試。"
            )
    if skill_smoke and skill_smoke.get("ok") is not True:
        publish = skill_smoke.get("publish_test_skill") or {}
        reason = str(publish.get("reason") or "")
        if reason == "missing_author_credentials_or_valid_desktop_token":
            if not (skill_smoke.get("desktop_token_next_actions") or []):
                actions.append(
                    "技能市場發布尚未驗證，因為桌面登入 token 缺失或失效；"
                    "請先從小言對話球登入。"
                )
                actions.append(
                    "接著執行：python scripts/skill_marketplace_live_smoke.py "
                    "--publish-test-skill --i-understand-this-publishes-test-skill --use-desktop-token"
                )
        else:
            actions.append("請重跑線上技能市場 smoke：python scripts/skill_marketplace_live_smoke.py")
    elif skill_smoke:
        read_only = skill_smoke.get("read_only") or {}
        skipped_download = any(
            row.get("name") == "public_skill_download_zip" and row.get("skipped")
            for row in read_only.get("checks") or []
            if isinstance(row, dict)
        )
        publish = skill_smoke.get("publish_test_skill") or {}
        if skipped_download and publish.get("skipped"):
            actions.append(
                "技能市場 API 已上線但目前沒有公開技能；請使用測試帳號執行 "
                "skill_marketplace_live_smoke.py 並加上 --publish-test-skill，驗證跨用戶 ZIP 下載。"
            )
    if skill_preflight and skill_preflight.get("passed") is not True:
        actions.append("技能市場 preflight 未通過；請執行：python scripts/skill_marketplace_preflight.py")
    if stage != "ready_to_publish":
        if package_coldstart and package_coldstart.get("ok") is not True:
            actions.append("安裝包 coldstart smoke 未通過；請執行：python scripts/package_coldstart_smoke.py --output reports/package-coldstart-report.json")
        elif not package_coldstart:
            actions.append("尚未看到安裝包 coldstart smoke 報告；建議執行：python scripts/package_coldstart_smoke.py --output reports/package-coldstart-report.json")
        if package_update and package_update.get("ok") is not True:
            actions.append("安裝包更新保留狀態 smoke 未通過；請執行：python scripts/package_update_smoke.py --output reports/package-update-report.json")
        elif not package_update:
            actions.append("尚未看到安裝包更新保留狀態 smoke 報告；建議執行：python scripts/package_update_smoke.py --output reports/package-update-report.json")
    if field.get("all_passed") is not True:
        if packet.get("current") is not True:
            actions.append("Generate the current field packet: python scripts/field_acceptance_packet.py")
        missing = field.get("missing_checks") or []
        first = missing[0] if missing and isinstance(missing[0], dict) else {}
        cmd = first.get("record_command") or "python scripts/field_acceptance_status.py"
        actions.append(f"Record physical field evidence; first command: {cmd}")
    if not actions:
        actions.append("Run: python scripts/formal_release_gate.py --enforce")
    return [_clean_action_text(action) for action in actions]


def dashboard(root: Path = ROOT) -> dict[str, Any]:
    _refresh_safe_operator_reports(root)
    reports = root / "reports"
    dist = root / "dist"
    formal = release_gap_summary.current_formal_report(root)
    gap = _read(reports / "release-gap-summary.json")
    field = _read(reports / "field-acceptance-status.json")
    quality = _read(reports / "field-quality-readiness.json")
    quality_session = _read(reports / "field-quality-session.json")
    quality_audit = _read(reports / "quality-evidence-audit.json")
    operation_speed = _read(reports / "operation-speed-report.json")
    local_operation = _read(reports / "local-operation-preflight.json")
    local_operation_field = _read(reports / "local-operation-field-session-run.json")
    local_operation_field_readiness = _read(reports / "local-operation-field-readiness.json")
    line_visible_probe = _read(reports / "line-visible-probe.json")
    voice_preflight = _read(reports / "voice-evidence-preflight.json")
    voice_tts_self_test = _read(reports / "voice-tts-self-test.json")
    goal_matrix = _read(reports / "goal-acceptance-matrix.json")
    auto_promote = _read(reports / "standby-soak-auto-promote.json")
    field_packet = _read(reports / "field-acceptance-packet.json")
    official_site = _read(reports / "official-site-readiness.json")
    skill_smoke = _read(reports / "skill-marketplace-live-smoke.json")
    skill_preflight = _read(reports / "skill-marketplace-preflight.json")
    public_release = _read(reports / "public-release-packet.json")
    package_coldstart = _read(reports / "package-coldstart-report.json")
    package_update = _read(reports / "package-update-report.json")
    production_acceptance = _read(reports / "production-acceptance-package.json")
    web_manifest = _web_release_manifest(root)
    installer = _read(dist / "installer-report.json")
    release = _read(dist / "release-report.json")
    # Always refresh live-soak progress from the current file. The gap summary may
    # be minutes or hours old while an 8h soak is still running, and the dashboard
    # is the operator-facing view.
    refreshed_live_soak = release_gap_summary.build_summary(root).get("live_soak") or {}
    live_soak = (
        refreshed_live_soak
        if (refreshed_live_soak.get("running") is not None
            or int(refreshed_live_soak.get("sample_count") or 0) > 0)
        else gap.get("live_soak") or {}
    )
    current_gap = {**gap, "live_soak": live_soak}
    stage = _stage(formal, current_gap, field, quality, official_site)
    packet_artifacts = field_packet.get("artifacts") if isinstance(field_packet.get("artifacts"), dict) else {}
    current_installer_sha = installer.get("sha256") or _sha_file(dist / "XiaoyanAI-Setup.sha256")
    current_zip_sha = release.get("sha256")
    packet_current = (
        bool(field_packet)
        and packet_artifacts.get("installer_sha256") == current_installer_sha
        and packet_artifacts.get("clean_zip_sha256") == current_zip_sha
    )
    packet_status = {
        "present": bool(field_packet),
        "current": packet_current,
        "json": "reports/field-acceptance-packet.json",
        "markdown": "reports/field-acceptance-packet.md",
        "installer_sha256": packet_artifacts.get("installer_sha256"),
        "clean_zip_sha256": packet_artifacts.get("clean_zip_sha256"),
    }
    return {
        "schema_version": 1,
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "stage": stage,
        "release_gate_passed": formal.get("release_gate_passed"),
        "evidence_score": formal.get("evidence_score"),
        "missing_required_gates": formal.get("missing_required_gates") or [],
        "installer_integrity": formal.get("installer_integrity") or {},
        "artifacts": {
            "clean_zip_sha256": release.get("sha256"),
            "installer_sha256": current_installer_sha,
            "installer_version": installer.get("version"),
            "installer_signed": (installer.get("signing") or {}).get("signed"),
            "signing_reason": (installer.get("signing") or {}).get("reason"),
        },
        "live_soak": {
            "running": live_soak.get("running"),
            "healthy_now": live_soak.get("healthy_now"),
            "stale": live_soak.get("stale"),
            "stale_after_s": live_soak.get("stale_after_s"),
            "elapsed_s": live_soak.get("elapsed_s"),
            "target_duration_s": (
                live_soak.get("target_duration_s")
                if live_soak.get("target_duration_s") is not None
                else release_gap_summary.DEFAULT_SOAK_TARGET_DURATION_S
            ),
            "remaining_s_for_8h": live_soak.get("remaining_s_for_8h"),
            "sample_count": live_soak.get("sample_count"),
            "failure_count": live_soak.get("failure_count"),
            "last_sample_age_s": live_soak.get("last_sample_age_s"),
            "last_sample_at": live_soak.get("last_sample_at"),
            "last_state": live_soak.get("last_state"),
            "resource_healthy_now": live_soak.get("resource_healthy_now"),
            "resource_failure_reasons": live_soak.get("resource_failure_reasons") or [],
            "resource_summary": live_soak.get("resource_summary") or {},
            "resource_projection": live_soak.get("resource_projection") or {},
        },
        "standby_soak_auto_promote": {
            "present": bool(auto_promote),
            "checked_at": auto_promote.get("checked_at"),
            "waiting": auto_promote.get("waiting"),
            "timed_out": auto_promote.get("timed_out"),
            "source_selection": auto_promote.get("source_selection"),
            "live_status": auto_promote.get("live_status") or {},
            "promotion": auto_promote.get("promotion") or {},
            "refresh_ok": auto_promote.get("refresh_ok"),
        },
        "quality": {
            "evidence_ready": quality.get("evidence_ready"),
            "measured_score": quality.get("measured_score"),
            "missing_samples": quality.get("missing_samples") or [],
            "voice_diagnostics": quality.get("voice_diagnostics") or {},
            "session_guide": _quality_session_guide(quality, quality_session),
            "audit": {
                "task_events": quality_audit.get("task_events") or {},
                "voice_events": quality_audit.get("voice_events") or {},
                "suggestions": quality_audit.get("suggestions") or [],
                "privacy": quality_audit.get("privacy"),
            },
            "runtime_diagnostics": (gap.get("voice_runtime_diagnostics") or {}),
        },
        "operation_speed": {
            "present": bool(operation_speed),
            "task_samples": operation_speed.get("task_samples"),
            "fast_route_coverage": operation_speed.get("fast_route_coverage"),
            "fast_route_latency": operation_speed.get("fast_route_latency") or {},
            "tool_loop_latency": operation_speed.get("tool_loop_latency") or {},
            "critical_local_operations": (
                operation_speed.get("critical_local_operations") or {}
            ),
            "slow_intents": operation_speed.get("slow_intents") or [],
            "slow_route_intents": operation_speed.get("slow_route_intents") or [],
            "next_actions": _clean_action_list(operation_speed.get("next_actions")),
            "privacy": operation_speed.get("privacy"),
        },
        "local_operation_preflight": {
            "present": bool(local_operation),
            "passed": local_operation.get("passed"),
            "case_count": local_operation.get("case_count"),
            "passed_count": local_operation.get("passed_count"),
            "failed_cases": local_operation.get("failed_cases") or [],
            "coverage": local_operation.get("coverage") or {},
            "evidence_kind": local_operation.get("evidence_kind"),
            "next_actions": _clean_action_list(local_operation.get("next_actions")),
            "privacy": local_operation.get("privacy"),
        },
        "local_operation_field_session": {
            "present": bool(local_operation_field),
            "mode": local_operation_field.get("mode"),
            "client_mode": local_operation_field.get("client_mode"),
            "include_send": local_operation_field.get("include_send"),
            "selected_count": local_operation_field.get("selected_count"),
            "sent_count": local_operation_field.get("sent_count"),
            "results": local_operation_field.get("results") or [],
            "next_actions": _clean_action_list(local_operation_field.get("next_actions")),
            "privacy": local_operation_field.get("privacy"),
            "honesty": _clean_text_value(local_operation_field.get("honesty")),
        },
        "local_operation_field_readiness": {
            "present": bool(local_operation_field_readiness),
            "passed": local_operation_field_readiness.get("passed"),
            "product_http": local_operation_field_readiness.get("product_http"),
            "sent_count": local_operation_field_readiness.get("sent_count"),
            "send_tested": local_operation_field_readiness.get("send_tested"),
            "blockers": local_operation_field_readiness.get("blockers") or [],
            "warnings": local_operation_field_readiness.get("warnings") or [],
            "safe_task_checks": local_operation_field_readiness.get("safe_task_checks") or [],
            "next_actions": _clean_action_list(local_operation_field_readiness.get("next_actions")),
            "privacy": local_operation_field_readiness.get("privacy"),
        },
        "line_visible_probe": {
            "present": bool(line_visible_probe),
            "ready_for_line_visible_sampling": line_visible_probe.get("ready_for_line_visible_sampling"),
            "active_window_available": line_visible_probe.get("active_window_available"),
            "active_app_is_line": line_visible_probe.get("active_app_is_line"),
            "line_window_present": line_visible_probe.get("line_window_present"),
            "line_window_count": line_visible_probe.get("line_window_count"),
            "errors": line_visible_probe.get("errors") or [],
            "next_actions": _clean_action_list(line_visible_probe.get("next_actions")),
            "privacy": line_visible_probe.get("privacy"),
        },
        "voice_evidence_preflight": {
            "present": bool(voice_preflight),
            "passed": voice_preflight.get("passed"),
            "blockers": voice_preflight.get("blockers") or [],
            "warnings": voice_preflight.get("warnings") or [],
            "voice_reply_enabled": voice_preflight.get("voice_reply_enabled"),
            "runtime": voice_preflight.get("runtime") or {},
            "recognition": voice_preflight.get("recognition") or {},
            "tts": voice_preflight.get("tts") or {},
            "next_actions": voice_preflight.get("next_actions") or [],
            "privacy": voice_preflight.get("privacy"),
        },
        "voice_tts_self_test": {
            "present": bool(voice_tts_self_test),
            "ok": voice_tts_self_test.get("ok"),
            "status": voice_tts_self_test.get("status"),
            "reason": voice_tts_self_test.get("reason"),
            "latency_ms": voice_tts_self_test.get("latency_ms"),
            "capture_mode": voice_tts_self_test.get("capture_mode"),
            "formal_evidence": voice_tts_self_test.get("formal_evidence"),
            "checks": voice_tts_self_test.get("checks") or {},
            "next_actions": voice_tts_self_test.get("next_actions") or [],
            "privacy": voice_tts_self_test.get("privacy"),
        },
        "goal_acceptance_matrix": {
            "present": bool(goal_matrix),
            "target": goal_matrix.get("target"),
            "passed_count": goal_matrix.get("passed_count"),
            "total_count": goal_matrix.get("total_count"),
            "completion_ratio": goal_matrix.get("completion_ratio"),
            "all_passed": goal_matrix.get("all_passed"),
            "items": goal_matrix.get("items") or [],
            "blockers": goal_matrix.get("blockers") or [],
            "next_actions": goal_matrix.get("next_actions") or [],
            "privacy": goal_matrix.get("privacy"),
        },
        "field_acceptance": {
            "passed_count": field.get("passed_count"),
            "total_count": field.get("total_count"),
            "missing_count": field.get("missing_count"),
            "all_passed": field.get("all_passed"),
            "missing_checks": field.get("missing_checks") or [],
            "next_missing_check": field.get("next_missing_check"),
            "next_record_command": field.get("next_record_command"),
            "packet": packet_status,
        },
        "official_site": {
            "present": bool(official_site),
            "site": official_site.get("site"),
            "required_ok": official_site.get("required_ok"),
            "compatibility_warnings": official_site.get("compatibility_warnings") or [],
            "checks": official_site.get("checks") or [],
            "privacy": official_site.get("privacy"),
        },
        "skill_marketplace_live_smoke": {
            "present": bool(skill_smoke),
            "site": skill_smoke.get("site"),
            "ok": skill_smoke.get("ok"),
            "cross_user_verified": skill_smoke.get("cross_user_verified"),
            "marketplace_evidence": _skill_marketplace_evidence(skill_smoke),
            "skill_count": ((skill_smoke.get("read_only") or {}).get("skill_count")
                            if skill_smoke else None),
            "desktop_token_status": skill_smoke.get("desktop_token_status") or {},
            "desktop_token_next_actions": skill_smoke.get("desktop_token_next_actions") or [],
            "local_upload_queue": skill_smoke.get("local_upload_queue") or {},
            "read_only": skill_smoke.get("read_only") or {},
            "publish_test_skill": skill_smoke.get("publish_test_skill") or {},
            "privacy": skill_smoke.get("privacy"),
        },
        "skill_marketplace_preflight": {
            "present": bool(skill_preflight),
            "passed": skill_preflight.get("passed"),
            "failed_checks": skill_preflight.get("failed_checks") or [],
            "upload": skill_preflight.get("upload") or {},
            "queue": skill_preflight.get("queue") or {},
            "market": skill_preflight.get("market") or {},
            "user_taught_auto_upload": skill_preflight.get("user_taught_auto_upload") or {},
            "evidence_kind": skill_preflight.get("evidence_kind"),
            "privacy": skill_preflight.get("privacy"),
        },
        "public_release": {
            "present": bool(public_release),
            "ok": public_release.get("ok"),
            "release": public_release.get("release") or {},
            "render_env": public_release.get("render_env") or {},
            "privacy": public_release.get("privacy"),
        },
        "package_coldstart_smoke": {
            "present": bool(package_coldstart),
            "ok": package_coldstart.get("ok"),
            "boots": package_coldstart.get("boots") or [],
            "packaged_understanding": package_coldstart.get("packaged_understanding") or {},
            "package_unchanged": package_coldstart.get("package_unchanged"),
            "runtime_external_to_package": package_coldstart.get("runtime_external_to_package"),
            "unicode_space_path_preflight": package_coldstart.get("unicode_space_path_preflight"),
            "honesty": _clean_text_value(package_coldstart.get("honesty")),
            "privacy": "local_package_smoke_summary_no_user_data",
        },
        "package_update_smoke": {
            "present": bool(package_update),
            "ok": package_update.get("ok"),
            "checks": package_update.get("checks") or {},
            "preservation_check_count": package_update.get("preservation_check_count"),
            "honesty": _clean_text_value(package_update.get("honesty")),
            "privacy": "local_package_update_summary_no_user_data",
        },
        "production_acceptance": {
            "present": bool(production_acceptance),
            "ok": production_acceptance.get("ok"),
            "automated_ok": production_acceptance.get("automated_ok", production_acceptance.get("ok")),
            "field_ready": production_acceptance.get("field_ready"),
            "release_ready": production_acceptance.get("release_ready"),
            "summary": production_acceptance.get("summary") or {},
            "manual_required": production_acceptance.get("manual_required") or [],
            "not_applicable": production_acceptance.get("not_applicable") or [],
            "honesty": production_acceptance.get("honesty"),
            "privacy": "summary_and_manual_check_ids_only_no_user_data",
        },
        "web_release_manifest": web_manifest,
        "next_actions": _next_actions(stage, current_gap, field, quality,
                                      packet_status, quality_session, official_site,
                                      skill_smoke, skill_preflight, public_release,
                                      operation_speed, local_operation, local_operation_field,
                                      local_operation_field_readiness, web_manifest, quality_audit,
                                      voice_preflight, voice_tts_self_test, auto_promote,
                                      line_visible_probe, package_coldstart, package_update),
        "privacy": "summary_only_no_messages_audio_urls_accounts_paths_or_payloads",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="reports/release-dashboard.json")
    parser.add_argument("--enforce", action="store_true")
    args = parser.parse_args()
    result = dashboard(ROOT)
    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if args.enforce and result["release_gate_passed"] is not True else 0


if __name__ == "__main__":
    raise SystemExit(main())
