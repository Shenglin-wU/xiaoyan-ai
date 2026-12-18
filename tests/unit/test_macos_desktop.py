"""macOS 桌面控制(AppleScript 驅動 + 依平台選 worker)的離線測試。

純指令組裝(escape/resolve/key_script/script_*)直接測;worker 分派用 mock 掉的驅動測回傳格式。
真機(需 Mac + 輔助使用權限)行為仍需在 Mac 上驗證。
"""
from __future__ import annotations

from app import hostos
from app.desktop import macos_worker, service
from app.desktop.drivers import macos


# ── 純指令組裝 ────────────────────────────────────────────────
def test_escape_applescript():
    assert macos.escape_applescript('a"b\\c') == 'a\\"b\\\\c'


def test_resolve_app_map_and_passthrough():
    assert macos.resolve_app("記事本") == "TextEdit"
    assert macos.resolve_app("Safari") == "Safari"
    assert macos.resolve_app("某個沒對照的App") == "某個沒對照的App"


def test_key_script_shortcuts_and_named_and_unknown():
    assert "command down" in macos.key_script("copy")
    assert "command down" in macos.key_script("cmd+c")
    assert macos.key_script("enter") == 'tell application "System Events" to key code 36'
    assert macos.key_script("escape").endswith("key code 53")
    assert macos.key_script("zzz") is None


def test_list_windows_script_bounds():
    s = macos.script_list_windows(9999)
    assert "c >= 200" in s          # capped at 200
    s2 = macos.script_list_windows(5)
    assert "c >= 5" in s2


# ── worker 分派 + 回傳格式(mock 驅動) ─────────────────────────
def test_worker_get_active_window(monkeypatch):
    monkeypatch.setattr(macos, "get_frontmost", lambda: {"ok": True, "app_name": "Safari", "title": "首頁"})
    r = macos_worker.execute("get_active_window", {})
    assert r["success"] and r["app_name"] == "Safari" and r["title"] == "首頁"


def test_worker_list_windows(monkeypatch):
    monkeypatch.setattr(macos, "list_windows",
                        lambda max_windows=60: {"ok": True, "windows": [{"app_name": "Finder", "title": "下載"}]})
    r = macos_worker.execute("list_windows", {})
    assert r["success"] and r["count"] == 1 and r["windows"][0]["app_name"] == "Finder"


def test_worker_type_text_is_honest_unverified(monkeypatch):
    monkeypatch.setattr(macos, "type_text", lambda text: {"ok": True, "error": ""})
    r = macos_worker.execute("type_text", {"text": "你好"})
    assert r["success"] and r["chars_sent"] == 2
    assert r["verified"] is False and r["verification_evidence"] == []   # 不假裝已驗證


def test_worker_accessibility_error_mapped(monkeypatch):
    monkeypatch.setattr(macos, "type_text",
                        lambda text: {"ok": False, "error": "System Events got an error: not allowed assistive"})
    r = macos_worker.execute("type_text", {"text": "x"})
    assert r["success"] is False and r["error_type"] == "accessibility_permission_needed"


def test_worker_press_key_unknown(monkeypatch):
    r = macos_worker.execute("press_key", {"key": "zzz"})
    assert r["success"] is False and r["error_type"] == "unknown_key"


def test_worker_screenshot_creates_artifact(monkeypatch):
    def fake_shot(path):
        with open(path, "wb") as f:
            f.write(b"\x89PNGfake")
        return {"ok": True, "error": ""}

    monkeypatch.setattr(macos, "screenshot", fake_shot)
    r = macos_worker.execute("screenshot", {})
    assert r["success"] and r["mime"] == "image/png" and r["bytes"] > 0
    assert r["local_path"].endswith(".png")


def test_worker_not_implemented_is_honest():
    r = macos_worker.execute("snapshot", {})
    assert r["success"] is False and r["error_type"] == "not_implemented_on_macos"


def test_worker_click_at_dispatches(monkeypatch):
    monkeypatch.setattr(macos, "click_at", lambda x, y: {"ok": True, "error": ""})
    r = macos_worker.execute("click_at", {"x": 100, "y": 200})
    assert r["success"] and r["x"] == 100 and r["y"] == 200 and r["verified"] is False


def test_worker_click_at_honest_without_cliclick(monkeypatch):
    monkeypatch.setattr(macos, "click_at", lambda x, y: {"ok": False, "unavailable": True})
    r = macos_worker.execute("click_at", {"x": 1, "y": 2})
    assert r["success"] is False and r["error_type"] == "coordinate_click_unavailable"
    assert "cliclick" in r["error_message"]


def test_worker_click_at_missing_coords():
    r = macos_worker.execute("click_at", {})
    assert r["success"] is False and r["error_type"] == "missing_coordinates"


def test_worker_unknown_command():
    assert macos_worker.execute("bogus", {})["error_type"] == "unknown_command"


# ── service 依平台選 worker ───────────────────────────────────
def test_service_routes_to_macos_worker_when_mac(monkeypatch):
    monkeypatch.setattr(hostos, "is_mac", lambda: True)
    assert service._worker() is macos_worker


def test_service_routes_to_windows_worker_otherwise(monkeypatch):
    monkeypatch.setattr(hostos, "is_mac", lambda: False)
    from app.desktop import worker
    assert service._worker() is worker
