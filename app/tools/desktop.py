"""Desktop control tools (開發指令 §2-3).

Wired to app.desktop.service (Win32 via ctypes). Each exposed tool has a real
handler, explicit mapper, capability gate, verification and an integration test.

Exposed: get_active_window, list_windows, open_app, list_apps, focus_window,
snapshot, type_text, set_text, press_key, screenshot, click.
"""

from __future__ import annotations

import os
from pathlib import Path

from app.agent import safety
from app.desktop import service
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    return service.capability_ok()


def _get_active_window(_payload: dict) -> ToolResult:
    r = service.execute("get_active_window")
    if not r.get("success"):
        return results.fail(r.get("error_type", "no_window"), r.get("error_message", ""))
    lead = ("小言的對話視窗後面、你正在用的視窗是" if r.get("behind_xiaoyan")
            else "目前在前景的視窗是")
    return results.ok(f"{lead}「{r.get('title')}」（{r.get('process_name') or '未知程式'}）。",
                      {k: r.get(k) for k in ("title", "process_name", "process_id",
                                             "window_handle", "bounds", "observed_at",
                                             "behind_xiaoyan")},
                      executed=True, verified=True, verification_evidence=["foreground_read"])


def _list_windows(payload: dict) -> ToolResult:
    r = service.execute("list_windows", payload)
    if not r.get("success"):
        return results.fail(r.get("error_type", "list_failed"), r.get("error_message", ""))
    titles = "、".join(w["title"] for w in r["windows"][:6])
    return results.ok(f"目前開啟的視窗有 {r['count']} 個：{titles}……" if r["count"] > 6
                      else f"目前開啟的視窗：{titles}",
                      {"windows": r["windows"], "count": r["count"]},
                      executed=True, verified=True, verification_evidence=["enumerated"])


def _open_app(payload: dict) -> ToolResult:
    r = service.execute("open_app", payload)
    if not r.get("success"):
        return results.fail(r.get("error_type", "open_failed"), r.get("error_message", ""))
    w = r.get("window", {})
    return results.ok(f"已打開「{w.get('title') or payload.get('app_name')}」。",
                      {"window": w, "app_name": r.get("app_name")},
                      executed=True, verified=True,
                      verification_evidence=["window_appeared"])


def _open_path(payload: dict) -> ToolResult:
    raw = str(payload.get("path") or "").strip()
    if not raw:
        return results.fail("missing_path", "請提供要開啟的檔案或資料夾路徑。")
    try:
        path = Path(os.path.expandvars(raw)).expanduser().resolve()
    except Exception:  # noqa: BLE001
        return results.fail("invalid_path", "這個路徑無法解析。")
    if safety.is_read_blocked(str(path)):
        return results.fail("path_blocked", "這個位置屬於系統或敏感資料區，小言不能直接開啟。")
    if not path.exists():
        return results.fail("path_not_found", "找不到這個檔案或資料夾。")
    # Programs, scripts, shortcuts, macro documents and disk images are refused here
    # whoever calls; a type that is neither a known document nor a known program is
    # asked about by the safety gate before it gets this far.
    if safety.open_path_policy(str(path)) == "refuse":
        return results.fail(
            "executable_open_blocked",
            "這看起來是可執行程式或腳本，不能用低風險開檔路徑直接執行。",
        )
    from app.system import defender

    scanned = defender.check_before_opening(str(path))
    if scanned.get("threats"):
        return results.fail("file_has_threat",
                            f"「{path.name}」是從網路下載的，開之前我先用 Windows 防毒掃過：裡面有病毒，"
                            "防毒已經把它隔離，所以沒有打開。不要再從原本的地方下載它。")
    r = service.execute("open_path", {"path": str(path)})
    if not r.get("success"):
        return results.fail(r.get("error_type", "open_path_failed"), r.get("error_message", ""))
    verified = bool(r.get("verified"))
    label = "資料夾" if path.is_dir() else "檔案"
    summary = f"已開啟{label}「{path.name}」。" if verified else f"已要求 Windows 開啟{label}「{path.name}」，但尚未完全確認視窗。"
    if scanned.get("scanned"):
        summary += "（從網路下載的檔案，開之前已用 Windows 防毒掃過，沒有病毒。）"
    return results.ok(
        summary,
        {"name": path.name, "is_dir": path.is_dir(), "window": r.get("window")},
        executed=True,
        verified=verified,
        verification_evidence=r.get("verification_evidence", []),
    )


def _list_apps(payload: dict) -> ToolResult:
    r = service.execute("list_apps", payload)
    if not r.get("success"):
        return results.fail(r.get("error_type", "list_apps_failed"), r.get("error_message", ""))
    apps = r.get("apps", [])
    preview = "、".join(apps[:12]) + ("…" if len(apps) > 12 else "")
    return results.ok(f"這台電腦上找到 {r.get('count', len(apps))} 個可以開的軟體，例如：{preview}",
                      {"apps": apps, "count": r.get("count", len(apps))},
                      executed=True, verified=True, verification_evidence=["scanned_installed"])


def _focus_window(payload: dict) -> ToolResult:
    r = service.execute("focus_window", payload)
    if not r.get("success"):
        return results.fail(r.get("error_type", "focus_failed"), r.get("error_message", ""))
    return results.ok("已切換到指定視窗。" if r.get("verified") else "已嘗試切換視窗。",
                      {"window": r.get("window")},
                      executed=True, verified=bool(r.get("verified")),
                      verification_evidence=r.get("verification_evidence", []))


def _close_window(payload: dict) -> ToolResult:
    r = service.execute("close_window", payload)
    if not r.get("success"):
        return results.fail(r.get("error_type", "close_failed"), r.get("error_message", ""),
                            data={"windows": r.get("windows") or []})
    closed = "、".join(f"「{t}」" for t in r.get("closed") or [])
    if r.get("asks_to_save"):
        text = ("「" + "、".join(r["asks_to_save"]) + "」跳出了要不要存檔的問題，還沒關；"
                "那是你的內容，要存或不存請你決定，或跟我說「不要存，關掉」。")
        if closed:
            text = f"已關掉{closed}。" + text
        return results.ok(text, r, executed=True, verified=False)
    if r.get("still_open"):
        return results.ok(f"送出關閉了，但「{'、'.join(r['still_open'])}」還開著，沒有關成。", r,
                          executed=True, verified=False)
    return results.ok(f"已關掉{closed}，確認視窗已經不見了。", r, executed=True, verified=True,
                      verification_evidence=r.get("verification_evidence", []))


def _m_close(args: dict) -> dict:
    out = {k: args.get(k) for k in ("window_handle", "title", "process_name") if args.get(k)}
    if args.get("all"):
        out["all"] = True
    return out


def _bring_to_front(payload: dict) -> ToolResult:
    # §7 once-per-app visibility + yield to interrupts (operation_visibility_controller).
    from app.agent import cancellation, operation_visibility_controller as ovc
    from app.runtime import lifecycle

    # The WINDOW is what is fronted: a handle-only call was keyed 「desktop_window」, so
    # after one window came forward every other window in the task was skipped.
    app_name = str(payload.get("window_handle") or payload.get("title") or payload.get("app")
                   or payload.get("window") or "desktop_window")
    _vd = ovc.should_bring(lifecycle.current_task() or "_", app_name,
                           cancelling=cancellation.active_cancelled())
    if not _vd["bring"]:
        return results.ok("這個視窗剛才已經移到前面了，我就不重複置頂。",
                          {"skipped": _vd["reason"]}, executed=False, verified=False)
    r = service.execute("bring_to_front", payload)
    if not r.get("success"):
        return results.fail(r.get("error_type", "bring_to_front_failed"),
                            r.get("error_message", ""))
    w = r.get("window", {})
    verified = bool(r.get("verified"))
    if r.get("already_foreground"):
        msg = f"「{w.get('title') or '目標視窗'}」已經在最前面了。"
    else:
        msg = (f"已把「{w.get('title') or '目標視窗'}」移到最前面，你可以看到我的操作。"
               if verified else "已嘗試把視窗移到前面，但未能完全確認。")
    return results.ok(msg,
                      {"window": w, "origin_window_handle": r.get("origin_window_handle"),
                       "already_foreground": r.get("already_foreground", False)},
                      executed=True, verified=verified,
                      verification_evidence=r.get("verification_evidence", []))


def _snapshot(payload: dict) -> ToolResult:
    r = service.execute("snapshot", payload)
    if not r.get("success"):
        return results.fail(r.get("error_type", "snapshot_failed"), r.get("error_message", ""))
    return results.ok(
        f"已讀取「{r['window']['title']}」的畫面內容，共 {r['element_count']} 個控制項。",
        {"window": r["window"], "revision": r["revision"], "elements": r["elements"],
         "element_count": r["element_count"]},
        executed=True, verified=True, verification_evidence=["snapshot_read"])


def _type_text(payload: dict) -> ToolResult:
    r = service.execute("type_text", payload)
    if not r.get("success"):
        return results.fail(r.get("error_type", "type_failed"), r.get("error_message", ""))
    verified = bool(r.get("verified"))
    return results.ok("已輸入文字。" if verified else "已送出文字輸入，但未能完全確認內容。",
                      {"chars_sent": r.get("chars_sent"), "window": r.get("window"),
                       "input_method": r.get("input_method"),
                       "clipboard_restored": r.get("clipboard_restored")},
                      executed=True, verified=verified,
                      verification_evidence=r.get("verification_evidence", []))


def _set_text(payload: dict) -> ToolResult:
    r = service.execute("set_text", payload)
    if not r.get("success"):
        return results.fail(r.get("error_type", "set_text_failed"), r.get("error_message", ""))
    verified = bool(r.get("verified"))
    return results.ok("已設定文字內容。" if verified else "已嘗試設定文字，但未能確認。",
                      {"window": r.get("window")},
                      executed=True, verified=verified,
                      verification_evidence=r.get("verification_evidence", []))


def _press_key(payload: dict) -> ToolResult:
    key = str(payload.get("key", "") or "")
    if safety.parse_key(key) is None:
        return results.fail("unknown_key_combo",
                            f"「{key}」不是我認得的按鍵組合，沒有按下任何鍵。")
    if _is_forbidden_close_key(key):
        return results.fail("close_page_shortcut_forbidden",
                            "This key can close a tab or window and is not allowed during desktop automation.")
    r = service.execute("press_key", payload)
    if not r.get("success"):
        return results.fail(r.get("error_type", "press_key_failed"), r.get("error_message", ""))
    # A key going down is not an effect. Verified only when the worker saw something
    # change (the window in front, or its title); otherwise honestly unverified.
    verified = bool(r.get("verified"))
    evidence = list(r.get("verification_evidence") or []) or ["key_sent"]
    return results.ok(f"已按下：{r.get('key')}" if verified
                      else f"已按下：{r.get('key')}（畫面上看不出明顯變化，還沒確認有效果）",
                      {"key": r.get("key")},
                      executed=True, verified=verified, verification_evidence=evidence)


def _screenshot(payload: dict) -> ToolResult:
    r = service.execute("screenshot")
    if not r.get("success"):
        return results.fail(r.get("error_type", "screenshot_failed"), r.get("error_message", ""))
    # 「截圖，然後存到文件資料夾，檔名 X.png」: the capture's own path is kept from the
    # model, so it could not move the file and said so. The destination is taken here.
    wanted = str((payload or {}).get("path") or "").strip()
    if wanted:
        saved = _save_screenshot_copy(r.get("local_path"), wanted)
        if not saved.get("ok"):
            return results.fail(saved["reason"], saved["message"], data={"path": wanted})
        return results.ok(f"已擷取桌面畫面並存成：{saved['path']}",
                          {"local_path": saved["path"], "bytes": r.get("bytes"),
                           "mime_type": r.get("mime_type"), "saved_to": saved["path"]},
                          executed=True, verified=True,
                          verification_evidence=["artifact_saved", "copied_to_requested_path"])
    return results.ok(f"已擷取桌面畫面並存成檔案（{r.get('bytes')} bytes）。",
                      {  # the store assigns the artifact id when the tracker registers
                         # this file; the worker only knows where it put it.
                         "local_path": r.get("local_path"),
                       "bytes": r.get("bytes"), "mime_type": r.get("mime_type"),
                       "active_window": r.get("active_window")},
                      executed=True, verified=True, verification_evidence=["artifact_saved"])


def _save_screenshot_copy(source, wanted: str) -> dict:
    """Copy the capture to where the user asked: an authorized folder, a new name."""
    import shutil
    from pathlib import Path

    from app.files import workspace_policy
    from app.tools.file_work import free_path

    target = Path(wanted)
    if target.suffix.lower() not in (".png", ".jpg", ".jpeg"):
        target = target.with_suffix(".png")
    if not target.is_absolute() or not workspace_policy.can_write(str(target)):
        return {"ok": False, "reason": "path_not_in_authorized_workspace",
                "message": "這個位置不在你授權的工作區內，截圖沒有存過去。"}
    if not source or not Path(str(source)).is_file():
        return {"ok": False, "reason": "screenshot_file_missing", "message": "截圖檔案不見了。"}
    target = free_path(target)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(source), str(target))
    except OSError as exc:
        from app.files import service as files_service

        return {"ok": False, "reason": "save_failed",
                "message": files_service._explain_write_error(exc, target)}
    return {"ok": True, "path": str(target)}


def _click(payload: dict) -> ToolResult:
    r = service.execute("click", payload)
    if not r.get("success"):
        return results.fail(r.get("error_type", "click_failed"), r.get("error_message", ""),
                            data={"needs_new_snapshot": r.get("needs_new_snapshot", False)})
    verified = bool(r.get("verified"))
    what = {"left": "Clicked", "right": "Opened the context menu on"}[r.get("button", "left")]
    if r.get("clicks") == 2:
        what = "Double-clicked"
    return results.ok(f"{what} the desktop control." if verified
                      else f"{what} the desktop control, but the result was not fully verified.",
                      {"target_ref": r.get("target_ref"), "screen_point": r.get("screen_point"),
                       "window": r.get("window"), "button": r.get("button"),
                       "clicks": r.get("clicks"),
                       "needs_new_snapshot": r.get("needs_new_snapshot", False)},
                      executed=True, verified=verified,
                      verification_evidence=r.get("verification_evidence", []))


def _drag(payload: dict) -> ToolResult:
    r = service.execute("drag", payload)
    if not r.get("success"):
        return results.fail(r.get("error_type", "drag_failed"), r.get("error_message", ""),
                            data={"needs_new_snapshot": r.get("needs_new_snapshot", False)})
    verified = bool(r.get("verified"))
    return results.ok("拖曳完成，畫面有跟著變。" if verified
                      else "拖曳做完了，但畫面沒有看得出來的變化，需要重新看一次才知道結果。",
                      {"from_ref": r.get("from_ref"), "to_ref": r.get("to_ref"),
                       "window": r.get("window"),
                       "needs_new_snapshot": r.get("needs_new_snapshot", False)},
                      executed=True, verified=verified,
                      verification_evidence=r.get("verification_evidence", []))


def _wait_for(payload: dict) -> ToolResult:
    r = service.execute("wait_for", payload)
    if not r.get("success"):
        return results.fail(r.get("error_type", "wait_failed"), r.get("error_message", ""))
    what = r.get("looked_for") or ""
    if r.get("timed_out"):
        # A timeout is a real answer about the world, not a tool failure -- and it must
        # never read as 「done」. The seconds are in it so the model can decide whether to
        # wait again or try something else.
        return results.ok(f"等了 {r.get('waited_seconds')} 秒，「{what}」還是沒有出現。",
                          {"found": False, "timed_out": True,
                           "waited_seconds": r.get("waited_seconds"), "looked_for": what},
                          executed=True, verified=False,
                          verification_evidence=r.get("verification_evidence", []))
    return results.ok(f"「{what}」出現了（等了 {r.get('waited_seconds')} 秒）。",
                      {"found": True, "timed_out": False,
                       "waited_seconds": r.get("waited_seconds"),
                       "looked_for": what, "match": r.get("match")},
                      executed=True, verified=True,
                      verification_evidence=r.get("verification_evidence", []))


def _scroll(payload: dict) -> ToolResult:
    r = service.execute("scroll", payload)
    if not r.get("success"):
        return results.fail(r.get("error_type", "scroll_failed"), r.get("error_message", ""),
                            data={"needs_new_snapshot": r.get("needs_new_snapshot", False)})
    verified = bool(r.get("verified"))
    # Reaching the end is a real answer, not a failure -- it is how the model knows to
    # stop scrolling instead of sending the wheel forever. Not being able to read the
    # position is a third answer, and must not be dressed up as either of the others.
    if verified:
        message = "Scrolled the window."
    elif r.get("position_known"):
        message = "The wheel was sent and nothing moved; this view is already at the end."
    else:
        message = ("The wheel was sent, but this window does not report where it is "
                   "scrolled to, so whether the view moved could not be confirmed.")
    return results.ok(message,
                      {"direction": r.get("direction"), "amount": r.get("amount"),
                       "at_end": r.get("at_end"),
                       "position_known": r.get("position_known"),
                       "window": r.get("window")},
                      executed=True, verified=verified,
                      verification_evidence=r.get("verification_evidence", []))


# --- mappers ---
def _m_empty(_args: dict) -> dict:
    return {}


def _m_open(args: dict) -> dict:
    return {"app_name": args.get("app_name", "")}


def _m_path(args: dict) -> dict:
    return {"path": args.get("path", "")}


def _m_list_apps(args: dict) -> dict:
    return {"limit": args.get("limit", 250)}


def _m_focus(args: dict) -> dict:
    return {k: args.get(k) for k in ("window_handle", "title", "process_name")
            if args.get(k)}


def _m_text(args: dict) -> dict:
    out = {"text": args.get("text", "")}
    if args.get("window_handle"):
        out["window_handle"] = args["window_handle"]
    if args.get("use_clipboard_paste") or args.get("paste"):
        out["use_clipboard_paste"] = True
    return out


def _m_key(args: dict) -> dict:
    return {"key": args.get("key", "")}


def _is_forbidden_close_key(key: str) -> bool:
    """Read the combo the way the driver presses it (safety.closes_page)."""
    return safety.closes_page(safety.parse_key(key))


def target_label(args: dict) -> str:
    """The name of the control a desktop_click names, from the current snapshot."""
    try:
        from app.desktop import worker as desktop_worker

        rec, status = desktop_worker._REGISTRY.resolve(str(args.get("target_ref") or ""), None)
    except Exception:  # noqa: BLE001
        return ""
    if status != "ok" or not rec:
        return ""
    return str(rec.get("name") or rec.get("text") or rec.get("label") or "")


def _m_screenshot(args: dict) -> dict:
    return {"path": str(args.get("path") or "")} if args.get("path") else {}


def _m_snapshot(args: dict) -> dict:
    out = {}
    if args.get("max_controls") is not None:
        out["max_controls"] = args["max_controls"]
    return out


def _m_click(args: dict) -> dict:
    return {"target_ref": args.get("target_ref", ""), "revision": args.get("revision"),
            "button": args.get("button", "left"), "clicks": args.get("clicks", 1)}


def _m_drag(args: dict) -> dict:
    return {"from_ref": args.get("from_ref", ""), "to_ref": args.get("to_ref", ""),
            "revision": args.get("revision")}


def _m_wait(args: dict) -> dict:
    out = {"timeout_seconds": args.get("timeout_seconds", 8), "gone": args.get("gone", False)}
    if args.get("window_title"):
        out["window_title"] = args["window_title"]
    if args.get("control_text"):
        out["control_text"] = args["control_text"]
    return out


def _m_scroll(args: dict) -> dict:
    out = {"direction": args.get("direction", "down"), "amount": args.get("amount", 3)}
    if args.get("target_ref"):
        out["target_ref"] = args["target_ref"]
        out["revision"] = args.get("revision")
    return out


def _m_list(args: dict) -> dict:
    out = {}
    if args.get("max_windows") is not None:
        out["max_windows"] = args["max_windows"]
    return out


_SPECS = [
    ToolSpec(
        name="desktop_get_active_window",
        description="取得目前在前景（使用者正在看）的視窗資訊：標題、程式名稱、位置大小。",
        parameters_schema={"type": "object", "properties": {}},
        handler=_get_active_window, capability=_available, payload_mapper=_m_empty,
        risk_level="low", state=STABLE, has_integration_test=True, domain="desktop",
    ),
    ToolSpec(
        name="desktop_list_windows",
        description="列出目前可見的視窗清單與基本資料（標題、程式名稱）。",
        parameters_schema={"type": "object", "properties": {
            "max_windows": {"type": "integer", "description": "最多回傳幾個視窗（預設 60）"}}},
        handler=_list_windows, capability=_available, payload_mapper=_m_list,
        risk_level="low", state=STABLE, has_integration_test=True, domain="desktop",
    ),
    ToolSpec(
        name="desktop_open_app",
        description="打開一個 Windows 程式或設定頁。支援常用中文與英文名稱（記事本、小畫家、計算機、"
                    "檔案總管…）或可執行檔名。也能直接打開這些設定頁：聲音設定、音量混合器、麥克風設定、"
                    "藍牙設定、網路設定、Wi-Fi 設定、顯示設定、印表機設定、電源設定、儲存空間設定、"
                    "開機啟動、Windows Update、疑難排解、時間設定、預設應用程式。"
                    "自己沒有工具能改的設定，就用這個把使用者帶到正確的設定頁。打開後會確認視窗出現。",
        parameters_schema={"type": "object", "required": ["app_name"], "properties": {
            "app_name": {"type": "string", "description": "程式名稱，例如「記事本」或 notepad"}}},
        handler=_open_app, capability=_available, payload_mapper=_m_open,
        risk_level="low", state=STABLE, has_integration_test=True, domain="desktop",
    ),
    ToolSpec(
        name="desktop_open_path",
        description="用 Windows 預設程式開啟一個使用者檔案或資料夾。"
                    "會拒絕系統/敏感位置與可執行程式、腳本，避免誤執行。",
        parameters_schema={"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string", "description": "要開啟的檔案或資料夾完整路徑"}}},
        handler=_open_path, capability=_available, payload_mapper=_m_path,
        risk_level="low", state=STABLE, has_integration_test=True, domain="desktop",
    ),
    ToolSpec(
        name="desktop_list_apps",
        description="列出這台電腦上『已安裝、可以打開』的軟體名稱（掃描開始選單與登錄檔，唯讀）。"
                    "用在使用者問「我電腦有哪些軟體」「可以開什麼」，或你不確定某個程式是否裝了。",
        parameters_schema={"type": "object", "properties": {
            "limit": {"type": "integer", "description": "最多回傳幾個（預設 250）"}}},
        handler=_list_apps, capability=_available, payload_mapper=_m_list_apps,
        risk_level="low", state=STABLE, has_integration_test=True, domain="desktop",
    ),
    ToolSpec(
        name="desktop_focus_window",
        description="切換到指定的視窗（用視窗 handle、標題或程式名稱指定）。",
        parameters_schema={"type": "object", "properties": {
            "window_handle": {"type": "string", "description": "視窗 handle（來自 list/active）"},
            "title": {"type": "string", "description": "視窗標題關鍵字"},
            "process_name": {"type": "string", "description": "程式名稱，例如 notepad.exe"}}},
        handler=_focus_window, capability=_available, payload_mapper=_m_focus,
        risk_level="low", state=STABLE, has_integration_test=True, domain="desktop",
    ),
    ToolSpec(
        name="desktop_close_window",
        description=("關掉一個程式的視窗（像按右上角的 ✕）：用標題關鍵字（例如「記事本」「下載」）、程式名稱"
                     "（notepad）或視窗 handle 指定；有幾個符合時會列出來問，all=true 全部關。程式若問要不要存檔，"
                     "會照實回報、不會硬關。瀏覽器的分頁用 browser_close_tab 關，不要關整個瀏覽器視窗。"),
        parameters_schema={"type": "object", "properties": {
            "title": {"type": "string", "description": "視窗標題關鍵字"},
            "process_name": {"type": "string", "description": "程式名稱，例如 notepad.exe"},
            "window_handle": {"type": "string", "description": "視窗 handle（來自 desktop_list_windows）"},
            "all": {"type": "boolean", "description": "符合的視窗全部關"}}},
        handler=_close_window, capability=_available, payload_mapper=_m_close,
        risk_level="low", state=STABLE, has_integration_test=True, domain="desktop",
    ),
    ToolSpec(
        name="desktop_bring_to_front",
        description="把要操作的視窗（用 handle、標題或程式名稱指定）移到最前面，"
                    "讓使用者看得到正在操作；會記住原本的視窗以便之後還原，"
                    "並確認該視窗真的在前景。若目標已在前景則不重複搶焦點。",
        parameters_schema={"type": "object", "properties": {
            "window_handle": {"type": "string", "description": "視窗 handle（來自 list/active）"},
            "title": {"type": "string", "description": "視窗標題關鍵字"},
            "process_name": {"type": "string", "description": "程式名稱，例如 chrome.exe"}}},
        handler=_bring_to_front, capability=_available, payload_mapper=_m_focus,
        risk_level="low", state=STABLE, has_integration_test=True, domain="desktop",
    ),
    ToolSpec(
        name="desktop_snapshot",
        description="讀取目前前景視窗的可操作控制項清單（每個有 ref/類型/文字/狀態）。"
                    "操作視窗前先用此工具了解畫面內容。",
        parameters_schema={"type": "object", "properties": {
            "max_controls": {"type": "integer", "description": "最多回傳幾個控制項（預設 80）"}}},
        handler=_snapshot, capability=_available, payload_mapper=_m_snapshot,
        risk_level="low", state=STABLE, has_integration_test=True, domain="desktop",
    ),
    ToolSpec(
        name="desktop_type_text",
        description="把文字輸入到目前焦點所在的輸入區（例如記事本）。輸入後會讀回確認內容。"
                    "適合在已開啟並聚焦的視窗輸入文字。",
        parameters_schema={"type": "object", "required": ["text"], "properties": {
            "text": {"type": "string", "description": "要輸入的文字"},
            "use_clipboard_paste": {"type": "boolean", "description": "內部快速貼上模式，適合已聚焦的草稿輸入"}}},
        handler=_type_text, capability=_available, payload_mapper=_m_text,
        risk_level="low", state=STABLE, has_integration_test=True, domain="desktop",
        capability_category="unbound_text_input",
    ),
    ToolSpec(
        name="desktop_set_text",
        description="直接設定前景視窗主要輸入框的完整文字內容（會取代原內容）。"
                    "適合一次寫入整段內容；完成後會比對確認。",
        parameters_schema={"type": "object", "required": ["text"], "properties": {
            "text": {"type": "string", "description": "要設定的完整文字"},
            "window_handle": {"type": "string", "description": "指定視窗 handle（預設用前景視窗）"}}},
        handler=_set_text, capability=_available, payload_mapper=_m_text,
        risk_level="low", state=STABLE, has_integration_test=True, domain="desktop",
        capability_category="unbound_text_input",
    ),
    ToolSpec(
        name="desktop_press_key",
        description="按下一個按鍵或快捷鍵，例如 Enter、Escape、Tab、Ctrl+C、Ctrl+V、Ctrl+S、Alt+Tab。",
        parameters_schema={"type": "object", "required": ["key"], "properties": {
            "key": {"type": "string", "description": "按鍵名稱或組合，例如 Ctrl+S"}}},
        handler=_press_key, capability=_available, payload_mapper=_m_key,
        risk_level="low", state=STABLE, has_integration_test=True, domain="desktop",
        capability_category="unbound_text_input",
    ),
    ToolSpec(
        name="desktop_screenshot",
        description="擷取目前桌面畫面，存成檔案。只回傳檔案路徑與大小，不會把整張圖片內容傳給模型。"
                    "使用者指定要存到哪裡或檔名時，給 path（完整路徑），會直接存到那裡、不覆蓋既有檔案。",
        parameters_schema={"type": "object", "properties": {
            "path": {"type": "string", "description": "要存到的完整路徑（可省略），例如文件資料夾裡的「截圖.png」"}}},
        handler=_screenshot, capability=_available, payload_mapper=_m_screenshot,
        risk_level="low", state=STABLE, has_integration_test=True, domain="desktop",
    ),
    ToolSpec(
        name="desktop_click",
        description=(
            "Click a control returned by desktop_snapshot using target_ref and revision. "
            "button='right' opens that control's context menu; clicks=2 double-clicks it "
            "(open a file, select a word). Raw coordinates are not accepted."),
        parameters_schema={"type": "object", "required": ["target_ref"], "properties": {
            "target_ref": {"type": "string"},
            "revision": {"type": "integer"},
            "button": {"type": "string", "enum": ["left", "right"]},
            # Not an enum: Gemini rejects non-string enums, and one of them rejected
            # every declaration in the request. The worker refuses anything but 1 or 2.
            "clicks": {"type": "integer",
                       "description": "1 = single click (default), 2 = double click"}}},
        handler=_click, capability=_available, payload_mapper=_m_click,
        risk_level="low", state=STABLE, has_integration_test=True, domain="desktop",
    ),
    ToolSpec(
        name="desktop_scroll",
        description=(
            "Scroll the foreground window up or down with the mouse wheel, so content "
            "below the fold can be read. Give target_ref to scroll inside a particular "
            "control from desktop_snapshot; otherwise the window's middle is used. "
            "Reports at_end=true when nothing moved."),
        parameters_schema={"type": "object", "properties": {
            "direction": {"type": "string", "enum": ["up", "down"]},
            "amount": {"type": "integer", "minimum": 1, "maximum": 10},
            "target_ref": {"type": "string"},
            "revision": {"type": "integer"}}},
        handler=_scroll, capability=_available, payload_mapper=_m_scroll,
        risk_level="low", state=STABLE, has_integration_test=True, domain="desktop",
    ),
    ToolSpec(
        name="desktop_wait_for",
        description=(
            "Wait for something to appear before looking at it. Give window_title to "
            "wait for a window, control_text to wait for a control in the foreground "
            "window, or both to wait for that control inside that particular window "
            "(use both when the app may not be in front). gone=true waits for it to "
            "go away instead. Use after an action that takes time -- saving, loading, "
            "a dialog opening -- rather than snapshotting immediately. Returns "
            "found=false with timed_out=true when it never showed up."),
        parameters_schema={"type": "object", "properties": {
            "window_title": {"type": "string"},
            "control_text": {"type": "string"},
            "gone": {"type": "boolean"},
            "timeout_seconds": {"type": "number", "minimum": 0.5, "maximum": 30}}},
        handler=_wait_for, capability=_available, payload_mapper=_m_wait,
        risk_level="low", state=STABLE, has_integration_test=True, domain="desktop",
    ),
    ToolSpec(
        name="desktop_drag",
        description=(
            "Drag from one control to another, both from the same desktop_snapshot "
            "(from_ref to to_ref): reorder a list, move an item, select a range. "
            "Raw coordinates are not accepted. Asks first, because a drag is the one "
            "mouse action that can put a real thing somewhere else."),
        parameters_schema={"type": "object", "required": ["from_ref", "to_ref"],
                           "properties": {"from_ref": {"type": "string"},
                                          "to_ref": {"type": "string"},
                                          "revision": {"type": "integer"}}},
        handler=_drag, capability=_available, payload_mapper=_m_drag,
        risk_level="medium", state=STABLE, has_integration_test=True, domain="desktop",
    ),
]

for _spec in _SPECS:
    register(_spec)
