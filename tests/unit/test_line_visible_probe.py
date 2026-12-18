from __future__ import annotations

import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "scripts" / "line_visible_probe.py"
SPEC = importlib.util.spec_from_file_location("line_visible_probe", PATH)
module = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(module)


class FakeService:
    def __init__(self, active: dict, windows: list[dict] | None = None):
        self.active = active
        self.windows = windows or []

    def execute(self, command: str, payload: dict | None = None) -> dict:
        if command == "get_active_window":
            return self.active
        if command == "list_windows":
            return {"success": True, "windows": self.windows}
        raise AssertionError(command)


def test_line_visible_probe_ready_without_leaking_title():
    service = FakeService(
        {"success": True, "title": "私人客戶聊天室", "process_name": "LINE.exe"},
        [{"title": "私人客戶聊天室", "process_name": "LINE.exe"}],
    )

    report = module.build_report(service_module=service)

    assert report["ready_for_line_visible_sampling"] is True
    assert report["active_app_is_line"] is True
    assert report["line_window_count"] == 1
    assert "私人客戶" not in str(report)
    assert report["privacy"] == "no_titles_no_messages_no_screenshots_no_clipboard_no_accounts_no_paths"


def test_line_visible_probe_detects_line_background_window():
    service = FakeService(
        {"success": True, "title": "Chrome", "process_name": "chrome.exe"},
        [
            {"title": "Chrome", "process_name": "chrome.exe"},
            {"title": "私人客戶聊天室", "process_name": "LINE.exe"},
        ],
    )

    report = module.build_report(service_module=service)

    assert report["ready_for_line_visible_sampling"] is False
    assert report["active_app_is_line"] is False
    assert report["line_window_present"] is True
    assert "一次性/測試 LINE 聊天室切到前景" in report["next_actions"][0]


def test_line_visible_probe_handles_no_line_window():
    service = FakeService(
        {"success": True, "title": "Chrome", "process_name": "chrome.exe"},
        [{"title": "Chrome", "process_name": "chrome.exe"}],
    )

    report = module.build_report(service_module=service)

    assert report["ready_for_line_visible_sampling"] is False
    assert report["line_window_present"] is False
    assert "開啟 LINE" in report["next_actions"][0]
