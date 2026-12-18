"""User-facing, privacy-safe health checks for Xiaoyan.

The doctor reports reason codes and plain-language cause/impact/fix guidance.
It never includes conversations, secrets, email addresses, URLs with query
parameters, or absolute filesystem paths.
"""

from __future__ import annotations

from typing import Callable


def _item(check_id: str, ok: bool, *, cause: str, impact: str, fix: str,
          repair_id: str = "", details: dict | None = None) -> dict:
    return {
        "id": check_id,
        "ok": bool(ok),
        "status": "正常" if ok else "需要處理",
        "cause": "" if ok else cause,
        "impact": "" if ok else impact,
        "fix": "" if ok else fix,
        "repair_id": repair_id if not ok else "",
        "details": details or {},
    }


def _safe_call(fn: Callable[[], dict], fallback: dict) -> dict:
    try:
        value = fn()
        return value if isinstance(value, dict) else fallback
    except Exception as exc:  # noqa: BLE001 - diagnostics must never crash the app
        return {**fallback, "reason": type(exc).__name__}


def run() -> dict:
    from app.agent.providers import base as provider_base
    from app.browser import runtime_router
    from app.orb import auth, updater, voice_out
    from app.providers import provider_config
    from app.runtime import service_manager, session_state, upgrade_guard
    from app.voice import diagnostics as voice_diagnostics
    from app.voice import tts_provider_registry
    from app.voice.stt import registry as stt_registry

    service = _safe_call(service_manager.read_state, {})
    session = _safe_call(session_state.detect, {"interactive": False})
    voice = _safe_call(lambda: voice_diagnostics.summarize_native_health(_native_health()),
                       {"overall": "unknown", "issues": ["voice_status_unavailable"]})
    stt = _safe_call(stt_registry.status, {"providers": []})
    stt_runtime = stt.get("runtime") if isinstance(stt.get("runtime"), dict) else {}
    tts = _safe_call(tts_provider_registry.status, {"available": False})
    selected = provider_config.active_provider()
    caps = provider_base.capabilities(selected)
    update = _safe_call(lambda: updater.update_plan(auth.latest_version()), {})
    preservation = _safe_call(upgrade_guard.verify_after_update, {"available": False})

    service_ok = bool(service_manager.is_running() or service.get("state") in {"starting", "ready", "busy"})
    voice_ok = voice.get("overall") not in {"broken", "needs_attention", "unknown"}
    stt_ok = any(bool(p.get("available")) for p in stt.get("providers") or [])
    provider_ok = bool(provider_config.get_active_key(selected) and caps.get("text") and caps.get("tool_use"))
    browser_mode = str(_safe_value(runtime_router.runtime_mode, "unavailable"))
    browser_ok = browser_mode != "unavailable"
    update_ok = bool(update) and update.get("reason") not in {"download_missing", "sha256_missing", "invalid_manifest"}
    preserve_ok = not preservation.get("available") or bool(preservation.get("ok"))

    checks = [
        _item("main_service", service_ok,
              cause="主程式尚未啟動，或 Supervisor 沒有持有唯一執行個體。",
              impact="小言球可能無法連線，或同一任務被重複送出。",
              fix="重新啟動小言背景服務；若仍失敗，匯出診斷包。"),
        _item("login_cloud", bool(auth.stored_token()),
              cause="這台電腦沒有有效登入狀態。", impact="無法使用會員與雲端能力。",
              fix="請在小言球重新登入；不會要求提供 API Token。"),
        _item("microphone", voice_ok,
              cause="麥克風權限、裝置格式或連線狀態異常。",
              impact="收音可能中斷、延遲或辨識失敗。",
              fix="確認 Windows 麥克風權限，然後執行重新連線。",
              repair_id="voice_reconnect",
              details={"overall": voice.get("overall"),
                       "issue_codes": list(voice.get("issues") or [])[:8]}),
        _item("stt", stt_ok,
              cause="目前沒有可用的雲端或本機語音辨識引擎。",
              impact="語音無法轉成文字，但文字操作仍可使用。",
              fix="檢查網路或安裝本機語音套件；可先略過語音使用文字版。",
              repair_id="stt_reconnect",
              details={
                  "active_provider": stt_runtime.get("active_provider") or "none",
                  "fallback_reason": stt_runtime.get("fallback_reason") or "",
                  "last_latency_ms": stt_runtime.get("last_latency_ms"),
                  "last_route": stt_runtime.get("last_route") or "",
                  "providers": [
                      {"name": p.get("provider"), "available": bool(p.get("available")),
                       "mode": p.get("mode") or "",
                       "reason": p.get("reason") or ""}
                      for p in (stt.get("providers") or [])[:6]
                  ],
                  "local_model": stt.get("local_model") or {},
              }),
        _item("tts", bool(tts.get("available") and voice_out.is_enabled()),
              cause="語音輸出已關閉或沒有可用的 TTS 引擎。",
              impact="小言會顯示文字，但不會朗讀。",
              fix="開啟語音輸出或修復語音套件。"),
        _item("brain", provider_ok,
              cause="所選大腦缺少金鑰或不支援工具操作。",
              impact="一般對話或複雜任務無法執行。",
              fix="到設定頁選擇大腦並儲存對應 API Key。",
              details={"provider": selected, "capabilities": caps}),
        _item("browser_desktop", browser_ok and bool(session.get("interactive")),
              cause="瀏覽器執行環境不可用，或 Windows 目前不是互動桌面。",
              impact="小言無法可靠操作視窗與網站。",
              fix="解鎖 Windows、保持登入桌面，再重新執行診斷。",
              details={"browser_mode": browser_mode,
                       "interactive_session": bool(session.get("interactive"))}),
        _item("update_integrity", update_ok,
              cause="更新資訊缺少下載檔、SHA256 或有效 manifest。",
              impact="為避免不完整更新，小言不會安裝新版。",
              fix="重新檢查更新；若仍失敗，請回報更新檢查結果。"),
        _item("profile_preservation", preserve_ok,
              cause="更新後的登入、名稱、稱呼或記憶保存驗證未通過。",
              impact="更新後可能需要重新設定個人化資料。",
              fix="先不要更新，匯出診斷包後進行修復。"),
    ]
    failed = [item["id"] for item in checks if not item["ok"]]
    return {
        "ok": not failed,
        "summary": "所有核心檢查正常" if not failed else f"有 {len(failed)} 項需要處理",
        "checks": checks,
        "failed_check_ids": failed,
        "privacy": "no_conversation_no_token_no_email_no_url_query_no_full_path",
    }


def repair(repair_id: str) -> dict:
    if repair_id not in {"voice_reconnect", "stt_reconnect"}:
        return {"ok": False, "reason": "unsupported_or_unsafe_repair"}
    try:
        from app.voice.stt import registry as stt_registry

        cloud = stt_registry.cloud_provider()
        reset = getattr(cloud, "reset_connection", None)
        if callable(reset):
            reset()
        native = _native_instance()
        reconnect = getattr(native, "reconnect", None)
        if callable(reconnect):
            reconnect()
        return {"ok": True, "repair_id": repair_id, "next_step": "run_doctor_again"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "repair_id": repair_id, "reason": type(exc).__name__}


def _native_instance():
    from app.orb import voice_native

    return getattr(voice_native.NativeVoice, "_instance", None)


def _native_health() -> dict:
    native = _native_instance()
    return native.health() if native is not None and hasattr(native, "health") else {}


def _safe_value(fn: Callable[[], object], fallback: object) -> object:
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return fallback
