"""app_find / app_install - get a program the task needs, with the owner's yes.

Owner (2026-10-09): when a task needs another program to be done properly, 小言 says
which one and why, and after the owner agrees it downloads, installs and uses it.
`app_find` looks (read only); `app_install` asks every time (safety `install_app`, high)
and installs only from winget's own repository (app/system/app_installer.py), then
checks the program is really there before saying so.
"""

from __future__ import annotations

from app.agent import progress_bus
from app.system import app_installer
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    return app_installer.available()


def _find(payload: dict) -> ToolResult:
    query = str(payload.get("query") or "").strip()
    if not query:
        return results.fail("missing_query", "要找哪個程式？給我名字或用途（例如：VLC、7-Zip、看 PDF 的程式）。")
    found = app_installer.search(query, limit=6)
    if not found:
        return ToolResult(success=True, executed=True, verified=True,
                          summary=f"Windows 官方套件庫（winget）找不到「{query}」。換個英文名稱或用途再找一次，"
                                  "或請使用者說明是哪個程式。",
                          data={"query": query, "packages": []},
                          verification_evidence=["winget_search"])
    for pkg in found[:3]:
        pkg["installed"] = app_installer.is_installed(pkg["id"], pkg["name"])
    top = found[0]
    lines = [f"・{p['name']}（{p['id']}，{p['version']}）" + ("　已安裝" if p.get("installed") else "")
             for p in found]
    summary = (f"winget 找到 {len(found)} 個：\n" + "\n".join(lines) +
               "\n已安裝的直接用；要裝新的，先跟使用者說要裝哪個、為什麼需要，再用 app_install（會先問他）。")
    if top.get("installed"):
        summary = f"「{top['name']}」這台電腦已經裝了，不用再裝。\n" + summary
    return results.ok(summary, {"query": query, "packages": found},
                      executed=True, verified=True, verification_evidence=["winget_search"])


# How long the turn waits for an install before it carries on in the background.
WAIT_IN_TURN_S = 25.0

_WHY = {
    "permission_declined": "Windows 的權限視窗沒有按「是」，所以沒有裝上。",
    "install_timeout": "安裝等了 15 分鐘還沒完成，我先停下來了；可能還在背景進行，晚點再確認一次。",
    "installer_hash_mismatch": "下載到的安裝檔和官方登記的不一致，為了安全我沒有安裝。",
    "package_not_found": "官方套件庫找不到這個程式。",
}


def _finished(package_id: str, r: dict) -> ToolResult:
    name = r.get("name") or package_id
    if r.get("already"):
        return results.ok(f"「{name}」這台電腦已經裝了，沒有重裝，可以直接用。",
                          {"package_id": package_id, "name": name, "already_installed": True},
                          executed=False, verified=True, verification_evidence=["already_installed"])
    if r.get("ok"):
        return results.ok(f"已安裝「{name}」，也確認系統裡找得到它了。現在可以打開來用。",
                          {"package_id": package_id, "name": name},
                          executed=True, verified=True,
                          verification_evidence=["winget_install_exit_0" if r.get("exit_code") == 0
                                                 else "winget_install_finished", "installed_after"])
    why = _WHY.get(r.get("reason", ""), "安裝沒有成功，系統裡也找不到它。")
    return ToolResult(success=False, executed=True, verified=False,
                      summary=f"「{name}」{why}", error_type=r.get("reason") or "install_failed",
                      error_message=why,
                      data={"package_id": package_id, "name": name, "output_tail": r.get("output_tail", "")})


def _tell_when_done(package_id: str, name: str, conversation_id: str):
    """What an install that outlived its turn says when it ends: a notice, and the
    first line aloud when 小言 may speak (the same way a watched page is reported)."""
    def done(r: dict) -> None:
        shown = (r or {}).get("name") or name or package_id
        if (r or {}).get("ok"):
            title = f"「{shown}」裝好了"
            body = f"「{shown}」已經裝好，也確認系統裡找得到它了，可以打開來用。"
        else:
            title = f"「{shown}」沒有裝成功"
            body = f"「{shown}」{_WHY.get((r or {}).get('reason', ''), '安裝沒有成功，系統裡也找不到它。')}"
        try:
            from app.runtime import notifications

            notifications.add("app", title, body, conversation_id=conversation_id)
        except Exception:  # noqa: BLE001
            pass
        try:
            from app.orb import voice_out
            from app.voice import runtime as voice_runtime

            if voice_runtime.server_may_speak():
                voice_runtime.wait_until_owner_is_quiet()
                voice_out.speak(body, after_current=True)
        except Exception:  # noqa: BLE001 - the notice stands even when nothing speaks
            pass
    return done


def _install(payload: dict) -> ToolResult:
    package_id = str(payload.get("package_id") or "").strip()
    if not app_installer.valid_id(package_id):
        return results.fail("invalid_package_id", "要裝哪個程式？先用 app_find 找到它的套件識別碼。")
    name = str(payload.get("display_name") or "").strip() or package_id
    progress_bus.report(f"正在從 Windows 官方套件庫安裝 {name}…")
    state = {"in_turn": True}
    tell = _tell_when_done(package_id, name, str(payload.get("conversation_id") or ""))

    def on_done(r: dict) -> None:
        if not state["in_turn"]:
            tell(r)

    job = app_installer.start_install(package_id, on_done=on_done)
    waited = 0.0
    while waited < WAIT_IN_TURN_S and not job["done"].is_set():
        job["done"].wait(1.0)
        waited += 1.0
        if waited % 5 == 0:
            progress_bus.report(f"正在安裝 {name}…（{int(waited)} 秒）")
    if job["done"].is_set():
        state["in_turn"] = False
        return _finished(package_id, job["result"] or {})
    state["in_turn"] = False
    if job["done"].is_set():                 # it ended in the moment between
        return _finished(package_id, job["result"] or {})
    info = app_installer.details(package_id) or {}
    shown = info.get("name") or name
    mb = app_installer.installer_mb(info.get("installer_url", ""))
    size = f"安裝檔約 {mb} MB，" if mb else ""
    return ToolResult(
        success=True, executed=True, verified=False,
        summary=(f"「{shown}」正在背景下載安裝（{size}要幾分鐘）。還沒裝好，不要說已經裝好；"
                 "跟使用者說裝好時小言會通知他，這段時間可以先做別的事。"
                 "如果跳出 Windows 權限視窗，請他按「是」。"),
        data={"package_id": package_id, "name": shown, "installing": True, "installer_mb": mb})


def _map_find(args: dict) -> dict:
    return {"query": str(args.get("query") or args.get("name") or "")}


def _map_install(args: dict) -> dict:
    return {"package_id": str(args.get("package_id") or args.get("id") or ""),
            "display_name": str(args.get("display_name") or ""),
            "reason": str(args.get("reason") or "")}


register(ToolSpec(
    name="app_find",
    description=("找 Windows 程式：查 Windows 官方套件庫（winget）有哪些符合的程式，並看這台電腦是否已經裝了。"
                 "任務需要某個程式（打不開、找不到、或要用特定軟體才做得好）時先用這個；只查不裝。"),
    parameters_schema={"type": "object", "properties": {
        "query": {"type": "string", "description": "程式名稱或用途關鍵字，英文名稱最準（例如 VLC、7zip、OBS）"}},
        "required": ["query"]},
    handler=_find, capability=_available, payload_mapper=_map_find,
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
    capability_category="query",
))

register(ToolSpec(
    name="app_install",
    description=("安裝 Windows 程式（只從 Windows 官方套件庫 winget）。直接呼叫即可：它會先跳出確認，"
                 "讓使用者看到要裝什麼、從哪裡來、為什麼需要（reason），這就是唯一的一次詢問，"
                 "不要另外用文字先問。裝好會確認真的裝上，之後接著用它完成原本的任務；大的程式（例如幾百 MB）超過半分鐘會在背景繼續裝，回覆會說還在裝，裝好時小言會通知使用者。"
                 "若跳出 Windows 權限視窗，請使用者自己按「是」。"),
    parameters_schema={"type": "object", "properties": {
        "package_id": {"type": "string", "description": "app_find 找到的套件識別碼，例如 VideoLAN.VLC"},
        "display_name": {"type": "string", "description": "程式名稱，給使用者看的"},
        "reason": {"type": "string", "description": "這個任務為什麼需要它（一句話）"}},
        "required": ["package_id"]},
    handler=_install, capability=_available, payload_mapper=_map_install,
    risk_level="high", state=STABLE, has_integration_test=True, domain="system",
    capability_category="other",
))


def _uninstall(payload: dict) -> ToolResult:
    """Remove a program the owner names (asked first: safety `uninstall_app`, high)."""
    name = str(payload.get("name") or "").strip()
    package_id = str(payload.get("package_id") or "").strip()
    if not package_id:
        if not name:
            return results.fail("missing_name", "要移除哪個程式？")
        found = app_installer.installed_matches(name)
        exact = [f for f in found if f["name"].lower() == name.lower()]
        pick = exact if len(exact) == 1 else (found if len(found) == 1 else [])
        if not found:
            return results.fail("not_installed", f"這台電腦找不到叫「{name}」的程式，可能本來就沒有裝。",
                                data={"name": name})
        if not pick:
            lines = "、".join(f"{f['name']}（{f['id']}）" for f in found[:6])
            return results.fail("ambiguous_program", f"找到好幾個符合「{name}」的程式：{lines}。要移除哪一個？",
                                data={"name": name, "matches": found})
        package_id, name = pick[0]["id"], pick[0]["name"]
    progress_bus.report(f"正在移除 {name or package_id}…")
    r = app_installer.uninstall(package_id, name)
    shown = r.get("name") or name or package_id
    if r.get("ok"):
        return results.ok(f"已移除「{shown}」，系統裡也確認找不到它了。", {"package_id": package_id, "name": shown},
                          executed=True, verified=True, verification_evidence=["absent_after_uninstall"])
    why = {"permission_declined": "Windows 的權限視窗沒有按「是」，所以沒有移除。",
           "uninstall_timeout": "移除等了 15 分鐘還沒完成，可能有視窗在等你按。"}.get(
        r.get("reason", ""), "移除沒有成功，程式還在（有些程式會跳出自己的移除視窗，要在那裡按下一步）。")
    return ToolResult(success=False, executed=True, verified=False, summary=f"「{shown}」{why}",
                      error_type=r.get("reason") or "uninstall_failed", error_message=why,
                      data={"package_id": package_id, "name": shown, "output_tail": r.get("output_tail", "")})


register(ToolSpec(
    name="app_uninstall",
    description=("移除這台電腦上的程式（使用者說要刪掉、解除安裝某個軟體時）。直接呼叫即可：會先跳出確認。"
                 "name 給程式名稱；找到好幾個時會列出來，再用 package_id 指定。"),
    parameters_schema={"type": "object", "properties": {
        "name": {"type": "string", "description": "程式名稱，例如 7-Zip、LINE"},
        "package_id": {"type": "string", "description": "上一次列出的識別碼（有好幾個符合時用）"}}},
    handler=_uninstall, capability=_available,
    payload_mapper=lambda a: {"name": str(a.get("name") or ""), "package_id": str(a.get("package_id") or "")},
    risk_level="high", state=STABLE, has_integration_test=True, domain="system",
    capability_category="system",
))
