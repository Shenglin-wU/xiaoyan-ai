"""Generate a current, privacy-safe field acceptance packet.

The physical Windows checks are the last hard gate before claiming the release
is ready. A static runbook goes stale whenever the installer is rebuilt, so this
script derives the current installer hashes and record commands from the
workspace and writes JSON + Markdown packets for field test machines.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import RELEASE_VERSION  # noqa: E402
from app.runtime.release_requirements import FIELD_LABELS, FIELD_LABELS_ZH  # noqa: E402
from scripts import release_gap_summary  # noqa: E402


MOJIBAKE_MARKERS = (
    "\ufffd",
    "嚙",
    "銝",
    "蝣",
    "摰",
    "閬",
    "霈",
    "隤",
    "",
    "",
    "",
    "",
    "",
)


_CHECK_STEPS = {
    "windows_10_clean_install": [
        "使用沒有預先安裝 Python 的 Windows 10 乾淨電腦。",
        "用一般使用者權限下載並執行 dist/XiaoyanAI-Setup.exe。",
        "確認安裝、啟動、登入、對話球顯示、基本文字指令、更新檢查與解除安裝都能完成。",
    ],
    "windows_11_clean_install": [
        "使用沒有預先安裝 Python 的 Windows 11 乾淨電腦。",
        "確認安裝過程不跳出 CMD 視窗、不要求使用者手動安裝套件。",
        "確認桌面捷徑、開機啟動、登入保留、對話球開關與重新啟動都正常。",
    ],
    "chinese_account_path": [
        "在中文 Windows 帳號或含中文路徑的使用者目錄下安裝。",
        "確認 runtime、venv、log、模型與設定檔都能建立，不會因路徑編碼失敗。",
        "確認對話球、語音引擎、診斷包與解除安裝都能處理中文路徑。",
    ],
    "physical_microphone_stt_tts": [
        "確認 Windows 麥克風權限允許小言使用。",
        "用實體麥克風完成至少 20 句語音辨識，包含短句、任務句、台灣詞與中英混合詞。",
        "確認辨識文字會快速顯示，低信心不直接執行；確認小言回覆會開始朗讀，且新指令會中斷舊朗讀。",
    ],
    "windows_sleep_resume": [
        "讓小言保持待機 8 到 12 小時。",
        "讓 Windows 進入睡眠後再喚醒。",
        "確認隔天第一次叫醒、網路重連、keepalive、語音狀態與對話球都不需要手動重開。",
    ],
    "slow_unstable_network": [
        "在慢速或間歇斷線網路下執行首次安裝。",
        "確認語音套件或模型下載會顯示進度、失敗可重試，也可略過語音先進入小言。",
        "確認雲端 STT 逾時會快速切換備援或顯示明確狀態，不會卡在語音辨識中。",
    ],
    "signed_in_web_tools": [
        "在已登入 ChatGPT、Claude、Google Docs 的真實瀏覽器環境中測試。",
        "測試觀察頁面、填寫內容、提交、等待結果與驗證完成狀態。",
        "確認小言不讀取 cookie、密碼、完整歷史或敏感 token；失敗時能說明卡在哪一步。",
    ],
    "skill_marketplace_cross_user": [
        "A 用戶登入小言，教小言一個技能，確認技能名稱、觸發語與步驟可以儲存。",
        "確認 A 用戶可將技能上傳到官網技能頁，報告中不得包含 Email、Token 或私人內容。",
        "若離線或上傳失敗，確認 upload_queue 會保留匿名佇列，恢復網路後可重試。",
        "B 用戶使用另一個帳號登入官網技能頁，能看到 A 上傳的公開技能。",
        "B 用戶下載技能 ZIP 並安裝，確認 ZIP 安全檢查、manifest 驗證與 zip slip 防護有效。",
        "B 用戶用技能觸發語執行，確認不是只下載檔案，而是真的讓自己的小言學會該技能。",
    ],
    "real_upgrade_and_uninstall": [
        "從前一版安裝檔升級到目前版本，確認登入、稱呼、設定、技能、記憶與日誌保留。",
        "確認更新流程會驗 SHA256、關閉舊程序、安裝新版並重新啟動。",
        "從 Windows 設定解除安裝，確認對話球、開機啟動、桌面捷徑與背景程序都被清理。",
    ],
}


def contains_mojibake(text: str) -> bool:
    return any(marker in text for marker in MOJIBAKE_MARKERS)


def _field_label(check_id: str, fallback: str) -> str:
    return FIELD_LABELS_ZH.get(check_id, fallback)


def _field_steps(check_id: str) -> list[str]:
    return list(_CHECK_STEPS.get(check_id, []))


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    return value if isinstance(value, dict) else {}


def _sha256(path: Path) -> str:
    if not path.is_file():
        return ""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _record_command(check_id: str) -> str:
    return (
        f"python scripts/record_field_acceptance.py --check {check_id} "
        "--evidence-file <redacted-file> --summary \"<8-240 chars>\" "
        "--result pass --installer dist/XiaoyanAI-Setup.exe --confirm-redacted"
    )


def _draft_command(check_id: str) -> str:
    return (
        f"python scripts/field_evidence_draft.py --check {check_id} "
        "--note \"<redacted operator note>\""
    )


def _current_live_soak(root: Path, dashboard: dict[str, Any]) -> dict[str, Any]:
    formal = _read_json(root / "reports" / "formal-release-gate.json")
    formal_soak = formal.get("soak") if isinstance(formal.get("soak"), dict) else {}
    if formal_soak.get("passed") is True and formal_soak.get("release_evidence") is True:
        out = dict(formal_soak)
        out["source_preference"] = "completed_formal_release_evidence"
        return out
    try:
        live = (release_gap_summary.build_summary(root).get("live_soak") or {})
    except Exception:  # noqa: BLE001
        live = {}
    if live.get("running") is not None or int(live.get("sample_count") or 0) > 0:
        return live
    return dashboard.get("live_soak") or {}


def _local_operation_field(root: Path, dashboard: dict[str, Any]) -> dict[str, Any]:
    readiness = _read_json(root / "reports" / "local-operation-field-readiness.json")
    dashboard_value = dashboard.get("local_operation_field_readiness")
    if not isinstance(dashboard_value, dict):
        dashboard_value = {}
    blockers = readiness.get("blockers")
    warnings = readiness.get("warnings")
    next_actions = readiness.get("next_actions")
    if not readiness:
        blockers = ["local_operation_field_readiness_missing"]
        warnings = warnings if isinstance(warnings, list) else []
        next_actions = [
            "Run: python scripts/local_operation_field_session.py --operator-confirm",
            "Run: python scripts/local_operation_field_readiness.py",
        ]
    return {
        "passed": readiness.get("passed") is True,
        "product_http": readiness.get("product_http") is True,
        "sent_count": int(readiness.get("sent_count") or 0),
        "safe_task_checks": readiness.get("safe_task_checks") or [],
        "send_tested": readiness.get("send_tested") is True,
        "blockers": blockers if isinstance(blockers, list) else [],
        "warnings": warnings if isinstance(warnings, list) else [],
        "next_actions": next_actions if isinstance(next_actions, list) else [],
        "dashboard_passed": dashboard_value.get("passed") is True,
        "privacy": (
            readiness.get("privacy")
            or "task_ids_intents_routes_statuses_timings_only_no_prompts_no_line_content_no_paths_no_accounts"
        ),
    }


def build_packet(root: Path = ROOT) -> dict[str, Any]:
    root = root.resolve()
    installer = root / "dist" / "XiaoyanAI-Setup.exe"
    clean_zip = root / "dist" / "newxiaoyan-clean.zip"
    installer_report = _read_json(root / "dist" / "installer-report.json")
    release_report = _read_json(root / "dist" / "release-report.json")
    dashboard = _read_json(root / "reports" / "release-dashboard.json")
    field_status = _read_json(root / "reports" / "field-acceptance-status.json")

    status_by_id = {
        str(row.get("check_id") or ""): row
        for row in field_status.get("checks", [])
        if isinstance(row, dict)
    }
    checks = []
    for check_id, label in FIELD_LABELS.items():
        current = status_by_id.get(check_id, {})
        checks.append({
            "check_id": check_id,
            "label": label,
            "label_zh": _field_label(check_id, label),
            "steps_zh": _field_steps(check_id),
            "passed": current.get("passed") is True,
            "validation": current.get("validation") or "not_recorded",
            "record_count": int(current.get("record_count") or 0),
            "draft_command": None if current.get("passed") is True else _draft_command(check_id),
            "record_command": None if current.get("passed") is True else _record_command(check_id),
        })

    return {
        "schema_version": 1,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "release_version": RELEASE_VERSION,
        "artifacts": {
            "installer": "dist/XiaoyanAI-Setup.exe",
            "installer_present": installer.is_file(),
            "installer_sha256": _sha256(installer),
            "installer_report_sha256": str(installer_report.get("sha256") or ""),
            "installer_signed": bool((installer_report.get("signing") or {}).get("signed")),
            "clean_zip": "dist/newxiaoyan-clean.zip",
            "clean_zip_present": clean_zip.is_file(),
            "clean_zip_sha256": _sha256(clean_zip),
            "release_report_sha256": str(release_report.get("sha256") or ""),
        },
        "current_gate": {
            "stage": dashboard.get("stage") or "",
            "release_gate_passed": dashboard.get("release_gate_passed") is True,
            "evidence_score": dashboard.get("evidence_score"),
            "missing_required_gates": dashboard.get("missing_required_gates") or [],
            "live_soak": _current_live_soak(root, dashboard),
            "local_operation_field": _local_operation_field(root, dashboard),
        },
        "field_checks": checks,
        "operator_steps": [
            "先確認 artifacts.installer 指向本次要測的安裝檔，且 SHA256 與 packet 內記錄一致。",
            "測試前請關閉舊版小言，或先完成解除安裝再安裝新版。",
            "每項測試只記錄脫敏證據；不要放入 Email、Token、API key、Cookie、完整路徑或私人對話內容。",
            "測試通過後，用該項 record_command 登錄正式 field evidence。",
            "確認 reports/field-evidence-records 產生新紀錄。",
            "最後重跑 scripts/formal_release_gate.py 與 scripts/release_dashboard.py。",
        ],
        "privacy": "no_messages_audio_urls_accounts_paths_or_payloads",
    }


def render_markdown(packet: dict[str, Any]) -> str:
    art = packet["artifacts"]
    gate = packet["current_gate"]
    local_operation = gate.get("local_operation_field") or {}
    lines = [
        "# 小言 AI 正式上線實機驗收 Packet",
        "",
        f"- 產生時間 UTC：`{packet['generated_at']}`",
        f"- 小言版本：`{packet['release_version']}`",
        f"- 安裝檔：`{art['installer']}`",
        f"- 安裝檔 SHA256：`{art['installer_sha256'] or 'missing'}`",
        f"- 乾淨 ZIP SHA256：`{art['clean_zip_sha256'] or 'missing'}`",
        f"- 目前 Gate 階段：`{gate.get('stage') or 'unknown'}`",
        f"- 證據分數：`{gate.get('evidence_score')}`",
        "",
        "## 本機操作與 LINE 驗收狀態",
        "",
        f"- passed: `{bool(local_operation.get('passed'))}`",
        f"- product_http: `{bool(local_operation.get('product_http'))}`",
        f"- sent_count: `{local_operation.get('sent_count') or 0}`",
        f"- LINE send tested: `{bool(local_operation.get('send_tested'))}`",
        f"- privacy: `{local_operation.get('privacy') or 'unknown'}`",
        "",
    ]
    blockers = local_operation.get("blockers") or []
    warnings = local_operation.get("warnings") or []
    next_actions = local_operation.get("next_actions") or []
    if blockers:
        lines.extend(["### Blockers", ""])
        lines.extend(f"- `{item}`" for item in blockers)
        lines.append("")
    if warnings:
        lines.extend(["### Warnings", ""])
        lines.extend(f"- `{item}`" for item in warnings)
        lines.append("")
    if next_actions:
        lines.extend(["### Next actions", ""])
        lines.extend(f"- {item}" for item in next_actions)
        lines.append("")
    lines.extend(["## 實機驗收項目", ""])
    for row in packet["field_checks"]:
        status = "已通過" if row["passed"] else row["validation"]
        command = row["record_command"] or "已完成"
        lines.extend([
            f"### {row.get('label_zh') or row['label']}",
            "",
            f"- check id：`{row['check_id']}`",
            f"- 目前狀態：`{status}`",
            "- 測試步驟：",
        ])
        for step in row.get("steps_zh") or []:
            lines.append(f"  - {step}")
        lines.extend([
            f"- 產生脫敏證據草稿：`{row['draft_command'] or '已完成'}`",
            f"- 登錄正式證據：`{command}`",
            "",
        ])
    lines += [
        "## 操作順序",
        "",
    ]
    for idx, step in enumerate(packet["operator_steps"], 1):
        lines.append(f"{idx}. {step}")
    lines += [
        "",
        "資料保護：請勿上傳原始語音、私人對話、完整檔案路徑、Email、Token、API key、Cookie、密碼或任何可識別個人的內容。",
    ]
    return "\n".join(lines) + "\n"


def _assert_readable(packet: dict[str, Any], markdown: str) -> None:
    text = json.dumps(packet, ensure_ascii=False) + "\n" + markdown
    if contains_mojibake(text):
        raise ValueError("field_acceptance_packet_contains_mojibake")


def write_packet(root: Path = ROOT, *, json_output: Path | None = None,
                 md_output: Path | None = None) -> dict[str, Any]:
    packet = build_packet(root)
    markdown = render_markdown(packet)
    _assert_readable(packet, markdown)
    json_path = json_output or (root / "reports" / "field-acceptance-packet.json")
    md_path = md_output or (root / "reports" / "field-acceptance-packet.md")
    if not json_path.is_absolute():
        json_path = root / json_path
    if not md_path.is_absolute():
        md_path = root / md_path
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(packet, ensure_ascii=False, indent=2), encoding="utf-8")
    # Windows PowerShell 5 and some field-test editors still mis-detect UTF-8
    # markdown without a BOM. JSON stays plain UTF-8 for tools; the
    # human-facing markdown uses UTF-8 BOM on purpose.
    md_path.write_text(markdown, encoding="utf-8-sig")
    return {"ok": True, "json": str(json_path), "markdown": str(md_path), "packet": packet}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json-output", default="reports/field-acceptance-packet.json")
    parser.add_argument("--md-output", default="reports/field-acceptance-packet.md")
    args = parser.parse_args()
    result = write_packet(ROOT, json_output=Path(args.json_output), md_output=Path(args.md_output))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
