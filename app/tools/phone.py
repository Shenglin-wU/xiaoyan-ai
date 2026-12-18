"""phone_status / phone_setup / phone_screen / phone_do / phone_get_photos: the owner's
Android phone through adb (app/system/android.py)."""

from __future__ import annotations

import time
from pathlib import Path

from app import paths
from app.system import android
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_HOW = ("連手機的方法：手機「設定 → 關於手機」連點「版本號碼」7 次打開開發人員選項，"
        "再到「開發人員選項」打開「USB 偵錯」，用傳輸線接電腦，手機跳出「允許 USB 偵錯嗎？」按允許。"
        "不想接線：打開「無線偵錯 → 使用配對碼配對」，把畫面上的 IP:連接埠 和配對碼告訴我。")


def _available() -> bool:
    import sys

    return sys.platform == "win32"


def _failed(e: Exception) -> ToolResult:
    if isinstance(e, android.PhoneError):
        return results.fail(e.reason, e.message, data={"how_to_connect": _HOW} if e.reason in (
            "no_phone", "adb_missing") else {})
    return results.fail("phone_failed", f"手機那邊沒有回應（{type(e).__name__}）。")


def _status(payload: dict) -> ToolResult:
    if not android.adb_path():
        state = android.install_state()
        return results.ok(("手機連線工具下載中。" if state == "downloading" else
                           f"還沒裝手機連線工具（adb，約 {android.ADB_MB} MB，{android.ADB_SOURCE}）；要的話我可以裝。"),
                          {"adb": state, "how_to_connect": _HOW}, verified=True)
    try:
        phones = android.devices()
        ready = [p for p in phones if p["state"] == "device"]
        if len(ready) == 1:
            b = android.battery(ready[0]["serial"])
            return results.ok(f"連著「{ready[0]['model'] or ready[0]['serial']}」，電量 {b['level']}%"
                              + ("（充電中）" if b["charging"] else "") + "。",
                              {"phones": phones, "battery": b}, verified=True)
        android.the_phone()                       # says what to do
    except Exception as e:  # noqa: BLE001
        return _failed(e)
    return results.ok("連著好幾支手機。", {"phones": phones}, verified=True)


def _setup(payload: dict) -> ToolResult:
    action = payload.get("action") or "install_adb"
    try:
        if action == "install_adb":
            if android.adb_path():
                return results.ok("手機連線工具已經裝好了。" + _HOW, {"adb": "installed"}, verified=True)
            r = android.install_adb()
            if not r["ok"]:
                return results.fail("install_failed", f"下載手機連線工具沒有成功（{r.get('reason')}）。")
            return results.ok("裝好手機連線工具了。" + _HOW, {"adb": "installed"}, executed=True, verified=True)
        if action == "pair":
            android.pair(payload["host_port"], payload["code"])
            return results.ok("配對成功，接著連線。", {"paired": True}, executed=True, verified=True)
        if action == "connect":
            android.connect(payload["host_port"])
            serial = android.the_phone()
            return results.ok("手機連上了。", {"serial": serial}, executed=True, verified=True)
    except KeyError as e:
        return results.fail("missing", f"少了 {e.args[0]}。")
    except Exception as e:  # noqa: BLE001
        return _failed(e)
    return results.fail("unknown_action", "要 install_adb、pair 還是 connect？")


def _screen(payload: dict) -> ToolResult:
    try:
        serial = android.the_phone(payload.get("serial") or "")
        folder = paths.DATA_ROOT / "artifacts" / "phone"
        folder.mkdir(parents=True, exist_ok=True)
        shot = android.screenshot(serial, folder / f"phone_{time.strftime('%Y%m%d_%H%M%S')}.png")
        items = android.controls(serial)
        front = android.focused(serial)
    except Exception as e:  # noqa: BLE001
        return _failed(e)
    names = [c["name"] for c in items][:60]
    return results.ok(f"看了手機畫面（前景：{front or '不明'}，{len(items)} 個有名字的項目）。",
                      {"local_path": str(shot), "mime": "image/png", "front_app": front,
                       "controls": [{"name": c["name"], "kind": c["kind"], "clickable": c["clickable"]}
                                    for c in items[:60]], "names": names},
                      executed=True, verified=True, verification_evidence=["screencap", "uiautomator_dump"])


def _do(payload: dict) -> ToolResult:
    action = payload.get("action") or ""
    try:
        serial = android.the_phone(payload.get("serial") or "")
        if action == "open_app":
            r = android.open_app(serial, payload.get("app") or "")
            ok = r["verified"]
            text = f"在手機打開了 {payload.get('app')}" if ok else f"叫手機打開 {payload.get('app')}，但前景不是它"
        elif action == "open_url":
            r = android.open_url(serial, payload.get("url") or "")
            ok, text = bool(r["front"]), f"在手機打開網址（前景：{r['front']}）"
        elif action == "tap":
            r = android.tap_named(serial, payload.get("name") or "", str(payload.get("which") or ""))
            ok, text = r["changed"], f"在手機按了「{r['tapped']}」" + ("" if r["changed"] else "，但畫面沒有變")
        elif action == "tap_xy":
            android.tap(serial, int(payload["x"]), int(payload["y"]))
            r, ok, text = {}, False, f"在手機點了 ({payload['x']}, {payload['y']})，看一下畫面確認"
        elif action == "key":
            r = {"key": android.key(serial, payload.get("key") or "")}
            ok, text = True, f"在手機按了「{payload.get('key')}」"
        elif action == "type":
            android.type_text(serial, payload.get("text") or "")
            r, ok, text = {}, True, "在手機打好字了"
        else:
            return results.fail("unknown_action", "要做什麼：open_app、open_url、tap、tap_xy、key 還是 type？")
    except KeyError as e:
        return results.fail("missing", f"少了 {e.args[0]}。")
    except Exception as e:  # noqa: BLE001
        return _failed(e)
    return results.ok(text + "。", r, executed=True, verified=ok)


def _photos(payload: dict) -> ToolResult:
    count = max(1, min(int(payload.get("count") or 10), 200))
    try:
        serial = android.the_phone(payload.get("serial") or "")
        from app.files import known_folders

        into = known_folders.real("Downloads") / "小言作品" / f"手機照片_{time.strftime('%Y%m%d_%H%M')}"
        got = android.newest_photos(serial, count, into)
    except Exception as e:  # noqa: BLE001
        return _failed(e)
    if not got:
        return results.fail("copy_failed", "照片沒有拷過來。")
    return results.ok(f"把手機最新的 {len(got)} 個照片／影片拷到 {into}。",
                      {"folder": str(into), "files": [str(p) for p in got], "local_path": str(into)},
                      executed=True, verified=True, verification_evidence=["files_on_disk"])


_SERIAL = {"serial": {"type": "string", "description": "連著好幾支手機時指定哪一支"}}

register(ToolSpec(
    name="phone_status", capability_category="system",
    description="Android 手機連上了沒、是哪一支、電量多少；還沒連上會說怎麼連。",
    parameters_schema={"type": "object", "properties": {}},
    handler=_status, capability=_available, payload_mapper=lambda a: {},
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
))
register(ToolSpec(
    name="phone_setup", capability_category="system",
    description=(f"連手機的準備：install_adb 下載手機連線工具（adb，約 {android.ADB_MB} MB，{android.ADB_SOURCE}，會先問）；"
                 "pair 用手機「無線偵錯 → 使用配對碼配對」畫面上的 host_port 和 code 配對；connect 用無線偵錯主畫面的 host_port 連線。"),
    parameters_schema={"type": "object", "properties": {
        "action": {"type": "string", "enum": ["install_adb", "pair", "connect"]},
        "host_port": {"type": "string", "description": "例如 192.168.1.23:37123"},
        "code": {"type": "string", "description": "六位數配對碼（pair）"}}},
    handler=_setup, capability=_available, payload_mapper=lambda a: dict(a or {}),
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
))
register(ToolSpec(
    name="phone_screen", capability_category="system",
    description="看 Android 手機現在的畫面：截圖，加上畫面上每個項目的名字（之後可以用 phone_do tap 照名字按）。",
    parameters_schema={"type": "object", "properties": {**_SERIAL}},
    handler=_screen, capability=_available, payload_mapper=lambda a: dict(a or {}),
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
))
register(ToolSpec(
    name="phone_do", capability_category="system",
    description=("操作 Android 手機：open_app 開 App（app＝名字，例如 LINE、YouTube）、open_url 開網址、"
                 "tap 照名字按畫面上的項目（name，先 phone_screen 看名字；同名用 which）、tap_xy 按座標、"
                 "key 按鍵（返回、主畫面、多工、音量大…）、type 打字（只限英數）。送出、付款、刪除這類按鈕會先問。"),
    parameters_schema={"type": "object", "required": ["action"], "properties": {
        "action": {"type": "string", "enum": ["open_app", "open_url", "tap", "tap_xy", "key", "type"]},
        "app": {"type": "string"}, "url": {"type": "string"}, "name": {"type": "string"},
        "which": {"type": "string"}, "x": {"type": "integer"}, "y": {"type": "integer"},
        "key": {"type": "string"}, "text": {"type": "string"}, **_SERIAL}},
    handler=_do, capability=_available, payload_mapper=lambda a: dict(a or {}),
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
))
register(ToolSpec(
    name="phone_get_photos", capability_category="system",
    description="把 Android 手機相機裡最新的幾張照片／影片拷到電腦（下載\\小言作品\\手機照片_日期）。",
    parameters_schema={"type": "object", "properties": {
        "count": {"type": "integer", "description": "幾張（預設 10，最多 200）"}, **_SERIAL}},
    handler=_photos, capability=_available, payload_mapper=lambda a: dict(a or {}),
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
))
