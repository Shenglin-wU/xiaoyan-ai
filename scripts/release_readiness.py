"""Production-readiness gate for the Windows Xiaoyan AI installer.

This is a source/package preflight, not a replacement for a clean-machine
install test.  It catches the release mistakes that ordinary users cannot
recover from: missing launchers, missing voice dependencies, broken desktop
auth wiring, dirty runtime data, and installer scripts that would surface CMD
windows or leave the orb running after uninstall.

Run:
    python scripts/release_readiness.py
    python scripts/release_readiness.py --zip dist/newxiaoyan-clean.zip
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace") if path.exists() else ""


def _read_json(path: Path) -> dict:
    text = _read(path)
    if not text:
        return {}
    try:
        value = json.loads(text)
    except Exception:  # noqa: BLE001
        return {}
    return value if isinstance(value, dict) else {}


def _check(name: str, ok: bool, detail: str = "", fix: str = "", severity: str = "error") -> dict:
    return {
        "name": name,
        "ok": bool(ok),
        "severity": severity,
        "detail": detail,
        "fix": fix,
    }


def _contains_all(text: str, needles: list[str]) -> bool:
    return all(n in text for n in needles)


def _contains_any(text: str, needles: list[str]) -> bool:
    return any(n in text for n in needles)


def _version_ok(version: str) -> bool:
    return bool(re.fullmatch(r"\d+\.\d+\.\d+", version.strip()))


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def run_checks(zip_path: Path | None = None) -> dict:
    checks: list[dict] = []

    required_files = [
        "app/main.py",
        "app/orb/app.py",
        "app/orb/auth.py",
        "app/orb/cloud_stt.py",
        "app/orb/voice_native.py",
        "app/orb/voice_out.py",
        "app/api/skills.py",
        "app/agent/skill_share.py",
        "app/agent/skills/teach_skill.py",
        "app/skills/store.py",
        "app/runtime/startup_diagnostics.py",
        "app/runtime/diagnostic_bundle.py",
        "app/runtime/problem_reporting.py",
        "app/orb/problem_report_dialog.py",
        "app/runtime/upgrade_guard.py",
        "app/runtime/release_requirements.py",
        "app/voice/latency_metrics.py",
        "app/voice/voice_lexicon.py",
        "app/voice/transcript_filter.py",
        "requirements-runtime.txt",
        "requirements-voice.txt",
        "XiaoyanLauncher.pyw",
        "app/bootstrap/launcher.py",
        "app/bootstrap/progress_window.py",
        "app/bootstrap/stop.py",
        "app/bootstrap/autostart.py",
        "app/bootstrap/user_data.py",
        "start-xiaoyan-orb.bat",
        "啟動小言.bat",
        "啟動小言對話球.bat",
        "安裝語音引擎.bat",
        "停止小言.bat",
        "修復小言.bat",
        "scripts/install_voice_engine.ps1",
        "scripts/production_smoke_check.py",
        "scripts/production_acceptance.py",
        "scripts/live_task_acceptance.py",
        "scripts/package_coldstart_smoke.py",
        "scripts/package_update_smoke.py",
        "scripts/stt_accuracy_baseline.py",
        "scripts/understanding_baseline.py",
        "scripts/data/understanding_eval.json",
        "scripts/standby_soak_test.py",
        "scripts/formal_release_gate.py",
        "scripts/record_field_acceptance.py",
        "scripts/field_acceptance_status.py",
        "scripts/field_acceptance_packet.py",
        "scripts/release_gap_summary.py",
        "scripts/release_dashboard.py",
        "scripts/local_operation_preflight.py",
        "scripts/local_operation_field_session.py",
        "scripts/local_operation_field_readiness.py",
        "scripts/skill_marketplace_preflight.py",
        "scripts/prepare_public_release.py",
        "scripts/skill_marketplace_live_smoke.py",
        "scripts/promote_standby_soak.py",
        "scripts/auto_promote_standby_soak.py",
        "scripts/field_quality_readiness.py",
        "scripts/field_quality_session.py",
        "scripts/run_product_quality_session.py",
        "scripts/quality_evidence_audit.py",
        "scripts/installer.iss",
        "scripts/build_release.py",
        "scripts/build_installer.py",
        "scripts/verify_release.py",
    ]
    missing = [p for p in required_files if not (ROOT / p).exists()]
    checks.append(_check(
        "required_release_files",
        not missing,
        f"missing={missing}",
        "把缺少的啟動器、語音安裝腳本或 runtime 檔案補回 release allow-list。",
    ))

    app_init = _read(ROOT / "app" / "__init__.py")
    m = re.search(r'RELEASE_VERSION\s*=\s*"([^"]+)"', app_init)
    version = m.group(1) if m else ""
    checks.append(_check(
        "public_release_version",
        bool(version) and _version_ok(version),
        f"RELEASE_VERSION={version or 'missing'}",
        "app/__init__.py 的 RELEASE_VERSION 必須是 x.y.z。",
    ))

    launcher = _read(ROOT / "XiaoyanLauncher.pyw")
    boot = _read(ROOT / "app" / "bootstrap" / "launcher.py")
    user_data_initializer = _read(ROOT / "app" / "bootstrap" / "user_data.py")
    # what the installer does, without its comments (which say what it no longer does)
    installer_text = "\n".join(
        line for line in _read(ROOT / "scripts" / "installer.iss").splitlines()
        if not line.lstrip().startswith((";", "//"))).lower()
    checks.append(_check(
        "no_script_host_launcher",
        "app.bootstrap.launcher" in launcher
        and "pythonw.exe" in installer_text and "xiaoyanlauncher.pyw" in installer_text
        and "wscript" not in installer_text and "executionpolicy" not in installer_text
        and "powershell" not in installer_text,
        "Shortcuts start XiaoyanLauncher.pyw with the bundled pythonw.exe; no wscript/PowerShell bypass.",
        "桌面捷徑應由內建 pythonw.exe 啟動 XiaoyanLauncher.pyw，不經 wscript 或 PowerShell。",
    ))
    checks.append(_check(
        "packaged_user_data_is_durable",
        "user_data.configure" in boot
        and _contains_all(user_data_initializer, ["LOCALAPPDATA", "XiaoyanAI", "orb_state.json", '"db"']),
        "Packaged installs must keep identity, settings, and memory outside the replaceable app tree.",
        "請讓啟動器先設定持久資料路徑，並遷移舊版名稱、稱呼與資料庫。",
    ))
    checks.append(_check(
        "first_run_runtime_install",
        _contains_all(boot, ["def ensure_python", "def ensure_pip", "RUNTIME_IMPORTS", "def healthy"]),
        "The launcher must bootstrap Python, pip, runtime imports, and healthz.",
        "修復 app/bootstrap/launcher.py 的初次啟動流程。",
    ))
    checks.append(_check(
        "default_launcher_uses_supervisor",
        "app.runtime.supervisor" in boot and '"uvicorn", "app.main' not in boot,
        "The normal launcher must enter through Supervisor; direct uvicorn bypasses hang recovery.",
        "啟動器應啟動 app.runtime.supervisor，不可直接啟動 uvicorn。",
    ))
    checks.append(_check(
        "first_run_voice_install",
        _contains_all(boot, ["def ensure_voice", "VOICE_IMPORTS", "voice_req", "faster_whisper", "sounddevice", "edge_tts"]),
        "The launcher must install/check native voice packages.",
        "語音套件必須在第一次啟動流程內安裝或明確檢查。",
    ))
    checks.append(_check(
        "voice_model_prepared",
        _contains_all(boot, ["WhisperModel", "download_root", "whisper_models", "voice_model_stamp"]),
        "First run should prepare the local STT model or fail with a clear log.",
        "補上 Whisper 模型下載/快取/戳記檢查。",
    ))
    checks.append(_check(
        "setup_logs_stdout_stderr",
        _contains_all(boot, ["stdout=out", "stderr=err", "first-run-setup.log"]),
        "Installer bootstrap should capture subprocess stdout/stderr.",
        "Run-Process 要把套件安裝輸出寫到 runtime/logs。",
    ))
    checks.append(_check(
        "voice_install_retry_or_skip",
        _contains_all(boot, ["voice_with_retry", "MB_ABORTRETRYIGNORE", "略過語音元件"]),
        "First run should let users retry voice setup or enter Xiaoyan in text mode.",
        "語音套件/模型失敗時不能讓整個小言無法使用。",
    ))

    voice_req = _read(ROOT / "requirements-voice.txt")
    voice_needles = ["faster-whisper", "sounddevice", "edge-tts", "opencc", "pypinyin"]
    missing_voice = [n for n in voice_needles if n not in voice_req]
    checks.append(_check(
        "voice_dependencies_present",
        not missing_voice,
        f"missing={missing_voice}",
        "requirements-voice.txt 必須包含 STT、麥克風、神經語音與中文轉換套件。",
    ))

    runtime_req = _read(ROOT / "requirements-runtime.txt")
    heavy_runtime = [n for n in ["faster-whisper", "onnxruntime", "pytest"] if n in runtime_req]
    checks.append(_check(
        "runtime_dependencies_not_heavy",
        not heavy_runtime,
        f"heavy={heavy_runtime}",
        "大型語音/測試套件不要放進 requirements-runtime.txt，避免一般安裝卡住。",
    ))

    auth_py = _read(ROOT / "app" / "orb" / "auth.py")
    checks.append(_check(
        "desktop_cloud_auth_endpoint",
        _contains_all(auth_py, ["twfzai.com", "/api/desktop/auth", "orb_auth.json", "stored_token"]),
        "Desktop orb must authenticate against the website and store only a local token.",
        "確認 app/orb/auth.py 使用官網 /api/desktop/auth，不要吃本機假帳密。",
    ))

    runtime_api = _read(ROOT / "app" / "api" / "runtime.py")
    checks.append(_check(
        "runtime_diagnostics_endpoint",
        ("/api/runtime/diagnostics" in runtime_api or "/runtime/diagnostics" in runtime_api)
        and "startup_diagnostics" in runtime_api,
        "Runtime diagnostics endpoint should be available after install.",
        "補上 /api/runtime/diagnostics，讓實機問題可直接匯出狀態。",
    ))
    checks.append(_check(
        "runtime_diagnostic_bundle_endpoint",
        ("/runtime/diagnostic-bundle" in runtime_api) and "diagnostic_bundle" in runtime_api,
        "Runtime diagnostic bundle endpoint should write a redacted field-test report.",
        "補上 /api/runtime/diagnostic-bundle，降低實機回報成本。",
    ))
    checks.append(_check(
        "voice_latency_metrics",
        (ROOT / "app" / "voice" / "latency_metrics.py").exists()
        and "/runtime/voice-latency" in runtime_api,
        "Voice latency history and percentile endpoint must ship with the runtime.",
        "Restore app/voice/latency_metrics.py and the runtime API endpoint.",
    ))
    voice_latency_source = _read(ROOT / "app" / "voice" / "latency_metrics.py")
    orb_voice_source = _read(ROOT / "app" / "orb" / "voice_native.py")
    orb_app_source = _read(ROOT / "app" / "orb" / "app.py")
    standby_runtime_source = _read(ROOT / "app" / "voice" / "standby_runtime.py")
    keepalive_source = _read(ROOT / "app" / "runtime" / "keepalive.py")
    checks.append(_check(
        "desktop_orb_single_microphone_owner",
        _contains_all(standby_runtime_source, [
            "XIAOYAN_HEADLESS_STANDBY_VOICE",
            "desktop_orb_owns_microphone",
            "automatic_start_allowed",
        ]) and 'or bool(st.get("suppressed"))' in keepalive_source,
        "The desktop orb must be the only default microphone owner; legacy headless voice is explicit opt-in.",
        "禁止 keepalive 依舊設定自動啟動第二套收音器；headless 語音只能明確 opt-in。",
    ))
    checks.append(_check(
        "physical_voice_evidence_provenance",
        _contains_all(voice_latency_source, [
            "capture_mode", "physical_mic", "excluded_non_physical_events",
        ]) and "capture_mode=\"physical_mic\"" in orb_voice_source
        and "capture_mode=\"physical_mic\"" in orb_app_source,
        "Formal voice latency evidence must originate from the native physical microphone path.",
        "Restore physical_mic capture markers in native STT/TTS and filter other modes from scorecard evidence.",
    ))
    checks.append(_check(
        "quality_scorecard",
        (ROOT / "app" / "runtime" / "quality_metrics.py").exists()
        and "/runtime/quality-scorecard" in runtime_api
        and (ROOT / "scripts" / "quality_baseline.py").exists(),
        "Task success, verification, and latency gates must be measurable before release.",
        "Restore quality_metrics, the scorecard endpoint, and quality_baseline.py.",
    ))
    quality_source = _read(ROOT / "app" / "runtime" / "quality_metrics.py")
    checks.append(_check(
        "task_evidence_client_allowlist",
        _contains_all(quality_source, [
            "_FIELD_EVIDENCE_MODES", "web", "fast", "voice_direct",
            "remote_relay", "client_mode in _FIELD_EVIDENCE_MODES",
        ]),
        "Only registered product clients may contribute real-user task evidence.",
        "Restore the explicit web/fast/voice_direct/remote_relay evidence allow-list.",
    ))
    formal_gate = _read(ROOT / "scripts" / "formal_release_gate.py")
    checks.append(_check(
        "formal_release_evidence_gate",
        _contains_all(formal_gate, [
            "quality_metrics.scorecard", "production-acceptance-package.json",
            "standby-soak-8h.json", "FIELD_CHECK_IDS", "release_gate_passed",
        ]),
        "Formal release must aggregate package, live quality, soak, and physical evidence.",
        "Restore scripts/formal_release_gate.py and the shared physical acceptance requirements.",
    ))
    auto_promote = _read(ROOT / "scripts" / "auto_promote_standby_soak.py")
    checks.append(_check(
        "standby_soak_auto_promote",
        _contains_all(auto_promote, [
            "promote_standby_soak.py", "formal_release_gate.py",
            "release_dashboard.py", "standby-soak-live-current.json",
            "standby-soak-8h.json",
        ]),
        "Completed 8h soak should have an operator-safe auto-promote path.",
        "Restore scripts/auto_promote_standby_soak.py so completed soak evidence is promoted and reports are refreshed without manual drift.",
    ))
    skill_share = _read(ROOT / "app" / "agent" / "skill_share.py")
    teach_skill = _read(ROOT / "app" / "agent" / "skills" / "teach_skill.py")
    skill_api = _read(ROOT / "app" / "api" / "skills.py")
    skill_store = _read(ROOT / "app" / "skills" / "store.py")
    orb_app = _read(ROOT / "app" / "orb" / "app.py")
    keepalive = _read(ROOT / "app" / "runtime" / "keepalive.py")
    diagnostic_bundle = _read(ROOT / "app" / "runtime" / "diagnostic_bundle.py")
    checks.append(_check(
        "skill_marketplace_flow",
        _contains_all(skill_share, [
            "upload_skill_dir", "Authorization", "Bearer", "/api/skills",
            "market_list", "install_from_market", "install_from_data",
            "_local_skill_id", "process_upload_queue", "queued_upload_status",
            "_enqueue_upload", "skill_upload_queue.json",
        ])
        and _contains_all(teach_skill, [
            "upload_in_background", '"share": True', '"share": False', "技能市集",
        ])
        and _contains_all(skill_api, [
            '"/skills/market"', '"/skills/market-install"', "install_from_market",
            '"/skills/install-zip"', "UploadFile", "install_from_zip_bytes",
            '"/skills/upload-queue"', '"/skills/upload-queue/retry"',
        ])
        and _contains_all(skill_store, [
            "install_from_zip_bytes", "owner_confirmation_required",
            "unsafe_zip_path", "multiple_skill_roots",
        ])
        and _contains_all(orb_app, [
            "open_skill_market", "/api/skills/market", "/api/skills/market-install",
        ])
        and _contains_all(keepalive, [
            "queued_upload_status", "process_upload_queue",
            "XIAOYAN_SKILL_UPLOAD_RETRY_S", "last_skill_queue_retry_result",
        ]),
        "User-taught skills must upload to the website marketplace and install back into the desktop orb.",
        "Restore the teach_skill -> skill_share upload path, desktop skill market UI, and /api/skills market/install routes.",
    ))
    checks.append(_check(
        "skill_marketplace_diagnostics",
        _contains_all(skill_share, [
            "upload_rejected", "upload_unreachable", "market_rejected",
            "market_unreachable", "_http_error_detail", "_url_error_reason",
            "_SENSITIVE_REPLACEMENTS", "Bearer <redacted>", "<email>", "<path>",
        ])
        and _contains_all(diagnostic_bundle, [
            "auto_retry", "last_skill_queue_retry_result",
            "counts_and_reason_codes_only_no_token_no_skill_content",
        ]),
        "Skill marketplace failures must be diagnosable without leaking tokens, emails, paths, or URL parameters.",
        "Restore HTTPError/URLError handling and redaction in app/agent/skill_share.py.",
    ))
    official_site = _read(ROOT / "scripts" / "official_site_readiness.py")
    checks.append(_check(
        "official_site_readiness_probe",
        _contains_all(official_site, [
            "/api/skills", "/api/skills/market", "/api/desktop/problem-reports",
            "/api/version", "version_api_download_asset", "/skills", "/download",
            "public_endpoints_only_no_login_no_tokens_no_user_data",
        ]),
        "Release operators must have a read-only probe for public website compatibility endpoints.",
        "Restore scripts/official_site_readiness.py so deployment drift is visible before field testing.",
    ))
    session_json = _read(ROOT / "reports" / "field-quality-session.json")
    session_md = _read(ROOT / "reports" / "field-quality-session.md")
    session_data = _read_json(ROOT / "reports" / "field-quality-session.json")
    mojibake_markers = [
        "\ufffd", "?\uf55d", "?\uea53", "?\uec2b", "?\uf698",
        "\u64a0\ue434", "\u5697", "\u8763", "\u929d",
        "\u8751", "\u761d", "\ue434", "\uebed", "\uee01", "\uf5fb",
    ]
    session_prompts = [
        str(row.get("prompt") or "")
        for row in (
            (session_data.get("next_task_prompts") or [])
            + (session_data.get("next_voice_prompts") or [])
        )
        if isinstance(row, dict)
    ]
    required_prompt_fragments = [
        "\u5c0f\u8a00\uff0c\u65e9\u5b89",
        "YouTube",
        "\u623f\u5730\u7522\u65b0\u805e",
    ]
    json_readable = bool(session_data) and all(
        any(fragment in prompt for prompt in session_prompts)
        for fragment in required_prompt_fragments
    ) and session_data.get("privacy") == "summary_only_no_messages_audio_urls_accounts_paths"
    checks.append(_check(
        "field_quality_session_readable",
        json_readable
        and not _contains_any(session_json, mojibake_markers)
        and (not session_md or (
            _contains_all(session_md, [
                "\u5c0f\u8a00 AI \u5be6\u6a5f\u54c1\u8cea\u8207\u8a9e\u97f3\u6a23\u672c\u6536\u96c6 Session",
                "\u4e0b\u4e00\u6279\u6587\u5b57\u4efb\u52d9",
                "\u4e0b\u4e00\u6279\u8a9e\u97f3\u4efb\u52d9",
                "python scripts/local_operation_field_session.py --dry-run",
                "python scripts/local_operation_field_readiness.py",
                "summary_only_no_messages_audio_urls_accounts_paths",
            ])
            and not _contains_any(session_md, mojibake_markers)
        )),
        "Field quality session prompts must be readable Traditional Chinese.",
        "Regenerate scripts/field_quality_session.py and run scripts/field_quality_session.py; mojibake prompts cannot be used for formal field testing.",
    ))
    field_recorder = _read(ROOT / "scripts" / "record_field_acceptance.py")
    checks.append(_check(
        "field_evidence_integrity_gate",
        _contains_all(formal_gate, [
            "installer_sha256", "artifact_integrity_failed", "windows_build",
            "user_profile_has_non_ascii", "field-evidence-records",
        ]) and _contains_all(field_recorder, [
            "--confirm-redacted", "installer_sha256", "size_bytes", "FIELD_CHECK_IDS",
        ]),
        "Physical acceptance records must be release-bound, redacted, and artifact-hash verified.",
        "Restore scripts/record_field_acceptance.py and the structured record validation in formal_release_gate.py.",
    ))
    checks.append(_check(
        "update_state_preservation",
        (ROOT / "app" / "runtime" / "upgrade_guard.py").exists()
        and "capture_before_update" in _read(ROOT / "app" / "orb" / "updater.py"),
        "Updater must capture privacy-safe state fingerprints before launching an update.",
        "Wire upgrade_guard.capture_before_update into the existing updater path.",
    ))

    installer = _read(ROOT / "scripts" / "installer.iss")
    checks.append(_check(
        "installer_desktop_shortcut",
        "{userdesktop}\\小言 AI" in installer and "{#MyAppLauncher}" in installer,
        "Installer should create a clear desktop shortcut named 小言 AI.",
        "Inno Setup [Icons] 要建立桌面小言 AI 捷徑。",
    ))
    checks.append(_check(
        "installer_uninstall_cleanup",
        _contains_all(installer, ["[UninstallRun]", "--stop", "[UninstallDelete]", "{app}\\runtime"]),
        "Uninstall should stop Xiaoyan and remove install-local runtime data.",
        "解除安裝前要停止服務/對話球，並清理 {app}\\runtime。",
    ))
    autostart_manager = _read(ROOT / "app" / "bootstrap" / "autostart.py")
    checks.append(_check(
        "installer_autostart_lifecycle",
        _contains_all(installer, ["--autostart install", "--autostart remove", "RemoveXiaoyanAutostart"])
        and _contains_all(autostart_manager, [
            "XiaoyanSupervisor", "XiaoyanLauncher.pyw", '"ONLOGON"', '"0000:10"', '"LIMITED"',
            '"/Query"', "RUN_KEY", "run_key",
        ]),
        "Installer must create, verify, repair, and remove autostart with a no-admin fallback.",
        "安裝與升級時建立/修復排程；被 Windows 拒絕時改用使用者 Run 機碼，解除安裝兩者都移除。",
    ))
    checks.append(_check(
        "installer_postinstall_launch_optional",
        "postinstall" in installer and "unchecked" in installer and "安裝完成後立即啟動小言" not in installer,
        "Installer should not auto-launch Xiaoyan by default on the finish page.",
        "把完成頁啟動小言改成可選且預設不勾，避免慢電腦第一次啟動卡住完成頁。",
    ))
    checks.append(_check(
        "installer_upgrade_process_handoff",
        _contains_all(installer, [
            "PrepareToInstall", "stop.py", "XIAOYANUPDATE",
            "IsXiaoyanUpdate", "ewWaitUntilTerminated",
        ]) and "/XIAOYANUPDATE=1" in _read(ROOT / "app" / "orb" / "updater.py"),
        "An in-app update must stop the old process tree before replacing files and restart only the new build.",
        "更新器需標記更新模式；安裝前停止舊版，安裝後只啟動新版。",
    ))

    build_release = _read(ROOT / "scripts" / "build_release.py")
    checks.append(_check(
        "release_allowlist_has_voice_and_launchers",
        _contains_all(build_release, ["requirements-voice.txt", "scripts/install_voice_engine.ps1", "XiaoyanLauncher.pyw", "啟動小言對話球.bat"]),
        "Clean release allow-list must include voice and launch files.",
        "把所有 end-user 必需檔加進 scripts/build_release.py 的 INCLUDE/required。",
    ))
    checks.append(_check(
        "windows_release_excludes_mac_bundle",
        '"mac"' not in build_release and "'mac'" not in build_release,
        "Windows installer source should not ship unfinished Mac app assets.",
        "Mac 版請走獨立 build_mac_package.py；Windows release 不混放 Mac。",
    ))

    build_installer = _read(ROOT / "scripts" / "build_installer.py")
    checks.append(_check(
        "installer_python_runtime_trimmed",
        "PY_RUNTIME_SKIP_DIRS" in build_installer and "idlelib" in build_installer and '"test"' in build_installer,
        "Bundled Python runtime should omit tests/idlelib/site-packages from the build machine.",
        "精簡 Python runtime，降低安裝檔體積與掃毒誤判。",
    ))
    installer_report = ROOT / "dist" / "installer-report.json"
    installer_report_error = ""
    installer_rep = _read_json(installer_report)
    if installer_report.exists() and not installer_rep:
        installer_report_error = "installer-report unreadable"
    checks.append(_check(
        "installer_runtime_unicode_user_path",
        bool(installer_rep.get("ok")
             and (installer_rep.get("runtime_user_path_probe") or {}).get("ok")
             and (installer_rep.get("runtime_user_path_probe") or {}).get("unicode_space_path")),
        installer_report_error or str(installer_rep.get("runtime_user_path_probe") or {}),
        "重新執行 scripts/build_installer.py；內附 Python 必須在中文加空白路徑建立 venv 並載入 pip/tkinter。",
    ))
    release_report = ROOT / "dist" / "release-report.json"
    release_rep = _read_json(release_report)
    checks.append(_check(
        "installer_matches_clean_zip",
        bool(
            installer_rep.get("ok")
            and release_rep.get("required_present") is True
            and release_rep.get("clean_state_ok") is True
            and int(installer_rep.get("staged_files") or -1) == int(release_rep.get("file_count") or -2)
        ),
        f"installer_staged={installer_rep.get('staged_files')} clean_zip_files={release_rep.get('file_count')} clean_state={release_rep.get('clean_state_ok')}",
        "重新執行 scripts/build_installer.py，確保安裝檔是從最新 verified-clean ZIP 抽出的。",
    ))
    exe = ROOT / "dist" / "XiaoyanAI-Setup.exe"
    actual_installer_sha = _sha256(exe) if exe.exists() else ""
    sha_file = ROOT / "dist" / "XiaoyanAI-Setup.sha256"
    sha_file_text = _read(sha_file)
    reported_sha = str(installer_rep.get("sha256") or "").strip().lower()
    checks.append(_check(
        "installer_sha256_matches_artifact",
        bool(
            exe.exists()
            and reported_sha
            and actual_installer_sha.lower() == reported_sha
            and reported_sha in sha_file_text.lower()
        ),
        f"reported={reported_sha or 'missing'} actual={actual_installer_sha or 'missing'}",
        "重新執行 scripts/build_installer.py；EXE、installer-report.json 與 XiaoyanAI-Setup.sha256 必須一致。",
    ))
    require_codesign = os.environ.get("XIAOYAN_REQUIRE_CODESIGN", "").strip().lower() in {
        "1", "true", "yes", "on"
    }
    if require_codesign and installer_report.exists():
        try:
            signed = bool((installer_rep.get("signing") or {}).get("signed"))
            checks.append(_check(
                "authenticode_signed_installer",
                signed,
                str(installer_rep.get("signing") or {}),
                "若啟用嚴格簽章 gate，請安裝 Windows SDK signtool 並設定 Code Signing 憑證。",
                severity="warning",
            ))
        except Exception as exc:  # noqa: BLE001
            checks.append(_check(
                "authenticode_signed_installer",
                False,
                f"installer-report unreadable:{type(exc).__name__}",
                "重新執行 scripts/build_installer.py。",
                severity="warning",
            ))

    if zip_path:
        sys.path.insert(0, str(SCRIPTS))
        import verify_release  # noqa: PLC0415

        rep = verify_release.verify(zip_path)
        checks.append(_check(
            "clean_release_zip",
            bool(rep.get("ok")),
            f"forbidden_count={rep.get('forbidden_count')} clean_state={rep.get('clean_state_checks')}",
            "重新執行 scripts/build_release.py，直到 verify_release 通過。",
        ))

    errors = [c for c in checks if not c["ok"] and c["severity"] == "error"]
    warnings = [c for c in checks if not c["ok"] and c["severity"] == "warning"]
    return {
        "ok": not errors,
        "summary": f"{len(checks) - len(errors) - len(warnings)}/{len(checks)} checks passed",
        "error_count": len(errors),
        "warning_count": len(warnings),
        "checks": checks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--zip", dest="zip_path", default="")
    parser.add_argument(
        "--output",
        default="reports/release-readiness-latest.json",
        help="Write the readiness report as UTF-8 JSON.",
    )
    args = parser.parse_args(argv)
    zip_path = Path(args.zip_path) if args.zip_path else None
    rep = run_checks(zip_path)
    output = ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
