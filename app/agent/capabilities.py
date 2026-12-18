"""Capability awareness.

Reports Xiaoyan's real capability state. A capability being listed here means
the product has a concrete local path for it; risky actions still go through the
normal safety/confirmation gates.
"""

from __future__ import annotations

from app.db import database


def _live_voice_capability() -> dict:
    """Report whether the low-latency live voice backend is available."""
    try:
        from app.agent.providers import live_voice

        d = live_voice.diagnose()
        return {"supported": True, "available": bool(d.get("ready")),
                "authorized": True, "healthy": bool(d.get("ready")),
                "provider": "gemini_live", "reason": d.get("reason", "")}
    except Exception:  # noqa: BLE001
        return {"supported": True, "available": False, "authorized": True,
                "healthy": False, "provider": "gemini_live", "reason": "unavailable"}


def snapshot() -> dict:
    from app import voice
    from app.browser import health as browser_health
    from app.desktop import service as desktop_service
    from app.system import clipboard
    from app.tools import registry

    exposed = set(registry.exposed_tool_names())

    def _has(prefix: str) -> bool:
        return any(n.startswith(prefix) for n in exposed)

    browser_ok = browser_health.capability_ok()
    desktop_ok = desktop_service.capability_ok()
    clip_ok = clipboard.available()
    workspaces = database.list_workspaces()
    vstatus = voice.status()

    return {
        "browser": {"supported": True, "available": browser_ok,
                    "authorized": True, "healthy": browser_ok,
                    "exposed": _has("browser_")},
        "desktop": {"supported": True, "available": desktop_ok,
                    "authorized": True, "healthy": desktop_ok,
                    "exposed": _has("desktop_")},
        "file": {"supported": True, "available": True,
                 "authorized": bool(workspaces), "healthy": True,
                 "exposed": _has("file_"),
                 "authorized_workspaces": [
                     {"path": w["path"], "permission_level": w["permission_level"]}
                     for w in workspaces]},
        "clipboard": {"supported": clip_ok, "available": clip_ok,
                      "authorized": True, "healthy": clip_ok,
                      "exposed": _has("clipboard_")},
        "voice_input": {"supported": True, "available": vstatus["stt"]["available"],
                        "authorized": False, "healthy": vstatus["stt"]["available"]},
        "voice_output": {"supported": True, "available": vstatus["tts"]["available"],
                         "authorized": True, "healthy": vstatus["tts"]["available"],
                         "provider": vstatus["tts"]["provider"]},
        "voice_live": _live_voice_capability(),
        "image_generation": {"supported": True, "available": True,
                             "authorized": True, "healthy": True,
                             "provider": "local_svg_artifact",
                             "reason": (
                                 "local draft visual generator is wired; full image-model "
                                 "backend can be added later"
                             )},
        "skills": {"supported": True, "available": True,
                   "authorized": True, "healthy": True},
        "wakeword": vstatus["wakeword"],
    }


def summary_sentence() -> str:
    """A short, honest, plain-language capability statement."""
    s = snapshot()
    can = []
    if s["browser"]["available"]:
        can.append("操作瀏覽器")
    if s["desktop"]["available"]:
        can.append("操作 Windows 桌面")
    if s["file"]["available"]:
        can.append("處理授權資料夾與文件")
    if s["clipboard"]["available"]:
        can.append("使用剪貼簿")
    if s["image_generation"]["available"]:
        can.append("產生社群草稿配圖與基礎視覺素材")
    can_str = "、".join(can) if can else "目前可用能力有限"
    voice_bit = "可語音回覆" if s["voice_output"]["available"] else "語音回覆尚未可用"
    listen_bit = "可接收語音輸入" if s["voice_input"]["available"] else "語音輸入尚未穩定啟用"
    return (
        f"小言目前可以{can_str}；所有高風險操作都會經過安全流程、確認與結果驗證，"
        "不會假裝完成。"
        f"{voice_bit}，{listen_bit}。"
    )
