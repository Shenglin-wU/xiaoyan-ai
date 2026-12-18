from __future__ import annotations

import time

import json
from pathlib import Path
from types import SimpleNamespace

from app import paths
from app.agent import direct_local_tasks, router
from app.artifacts import service as artifact_service
from app.tools.results import ToolResult


def _final(frames):
    evs = [json.loads(f[6:].strip()) for f in frames if f.startswith("data: ")]
    return next(e["result"] for e in evs if e.get("event") == "result")


def test_direct_screenshot_calls_desktop_tool(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="ok", verified=True,
                          data={"artifact_id": "shot_1", "mime_type": "image/png"})

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("幫我截圖", "c")

    assert env is not None
    assert env["meta"]["reason"] == "direct_screenshot"
    assert env["meta"]["route_latency_ms"] >= 0
    assert env["metrics"]["deterministic_route_latency_ms"] >= 0
    assert calls == [("desktop_screenshot", {})]
    assert env["context_update"]["artifacts"] == ["shot_1"]


def test_real_screenshot_artifact_registration_uses_current_store_contract():
    output = paths.SCREENSHOTS_PATH / "direct-contract.png"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"\x89PNG\r\n\x1a\n")
    result = SimpleNamespace(data={
        "local_path": str(output),
        "mime_type": "image/png",
    })

    aid = direct_local_tasks._artifact_for_result(result, "shot-contract-task")

    artifact = artifact_service.get(aid)
    assert artifact is not None
    assert artifact.task_id == "shot-contract-task"
    assert artifact.type == "screenshot"


def test_direct_open_site_calls_browser_navigate(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="ok", verified=True,
                          data={"url": args["url"]})

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("幫我開啟 Gmail", "c")

    assert env is not None
    assert env["meta"]["reason"] == "direct_open_site"
    assert "開好了" in env["friendly_message"]
    assert calls == [("browser_navigate", {"url": "https://mail.google.com/"})]


def test_direct_time_and_date_do_not_need_tools():
    env = direct_local_tasks.maybe_handle("現在幾點", "c")
    env2 = direct_local_tasks.maybe_handle("今天星期幾", "c")
    env3 = direct_local_tasks.maybe_handle("今天是幾月幾號？", "c")

    assert env is not None and env["meta"]["reason"] == "direct_time"
    assert env["steps"] == []
    assert "現在是" in env["friendly_message"]
    assert env2 is not None and env2["meta"]["reason"] == "direct_date"
    assert "星期" in env2["friendly_message"]
    assert env3 is not None and env3["meta"]["reason"] == "direct_date"
    assert env3["steps"] == []


def test_xiaoyan_status_uses_lightweight_memory_snapshot(monkeypatch):
    calls = []
    monkeypatch.setattr(direct_local_tasks.registry, "dispatch",
                        lambda name, args: calls.append((name, args)))

    env = direct_local_tasks.maybe_handle("幫我檢查小言目前狀態", "status-task")

    assert env is not None
    assert env["meta"]["reason"] == "direct_xiaoyan_status"
    assert env["meta"]["tool_loop"] is False
    assert env["steps"] == []
    assert calls == []
    assert "診斷包" in env["friendly_message"]


def test_environment_app_inquiry_uses_read_only_direct_tool(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(
            success=True,
            summary="environment ready",
            verified=True,
            data={"installed_apps": {
                "count": 2,
                "apps": [{"name": "Google Chrome"}, {"name": "Microsoft Excel"}],
            }},
        )

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("我的電腦目前有哪些可用軟體？", "env-task")

    assert env is not None
    assert env["meta"]["reason"] == "direct_environment_snapshot"
    assert env["meta"]["app_count"] == 2
    assert "Google Chrome" in env["friendly_message"]
    assert "沒有讀取檔案內容" in env["friendly_message"]
    assert calls == [("computer_environment_snapshot", {
        "include_apps": True,
        "include_browser": False,
        "include_tabs": False,
        "app_limit": 120,
        "force_refresh": False,
    })]


def test_open_windows_inquiry_uses_read_only_direct_tool(monkeypatch):
    monkeypatch.setattr(
        direct_local_tasks.registry,
        "dispatch",
        lambda name, args: ToolResult(
            success=True,
            summary="目前開啟的視窗：Chrome、記事本",
            verified=True,
            data={"count": 2, "windows": [
                {"title": "YouTube", "process_name": "chrome.exe", "window_handle": "h1"},
                {"title": "記事本", "process_name": "notepad.exe", "window_handle": "h2"},
            ]},
        ),
    )

    env = direct_local_tasks.maybe_handle("現在開著哪些程式？", "windows-task")

    assert env is not None
    assert env["meta"]["reason"] == "direct_visible_windows"
    assert env["meta"]["window_count"] == 2
    assert env["meta"]["returned_windows"] == 2
    assert env["context_update"]["visible_windows"][0]["title"] == "YouTube"
    assert "chrome.exe" in env["friendly_message"]
    assert env["steps"][0]["tool"] == "desktop_list_windows"
    assert env["steps"][0]["verified"] is True


def test_active_window_inquiry_uses_read_only_direct_tool(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="目前在前景的視窗是「記事本」。",
                          verified=True, data={
                              "title": "記事本",
                              "process_name": "notepad.exe",
                              "window_handle": "h-note",
                              "observed_at": "2026-07-17T00:00:00+00:00",
                          })

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("我現在在哪個視窗？", "active-task")

    assert env is not None
    assert env["meta"]["reason"] == "direct_active_window"
    assert env["context_update"]["active_window_title"] == "記事本"
    assert env["context_update"]["active_window_process"] == "notepad.exe"
    assert env["context_update"]["active_window_handle"] == "h-note"
    assert "notepad.exe" in env["friendly_message"]
    assert calls == [("desktop_get_active_window", {})]


def test_read_screen_inquiry_uses_read_only_desktop_snapshot(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(
            success=True,
            summary="snapshot ready",
            verified=True,
            data={
                "window": {"title": "YouTube", "process_name": "chrome.exe"},
                "revision": 9,
                "source": "uia_tree",
                "element_count": 4,
                "elements": [
                    {"name": "搜尋"},
                    {"name": "登入"},
                    {"name": ""},
                    {"name": "播放清單"},
                ],
            },
        )

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("你現在看到什麼？", "screen-task")

    assert env is not None
    assert env["meta"]["reason"] == "direct_read_screen"
    assert env["meta"]["tool_loop"] is False
    assert env["context_update"]["active_window_title"] == "YouTube"
    assert env["context_update"]["active_window_process"] == "chrome.exe"
    assert env["context_update"]["visible_screen_text"] == ["搜尋", "登入", "播放清單"]
    assert env["context_update"]["snapshot_source"] == "uia_tree"
    assert env["context_update"]["screen_snapshot_sparse"] is False
    assert "UIA/視窗控制項摘要" in env["friendly_message"]
    assert "沒有讀取檔案內容" in env["friendly_message"]
    assert calls == [("desktop_snapshot", {"max_controls": 80})]


def test_read_screen_reports_sparse_snapshot_honestly(monkeypatch):
    monkeypatch.setattr(
        direct_local_tasks.registry,
        "dispatch",
        lambda name, args: ToolResult(
            success=True,
            summary="snapshot ready",
            verified=True,
            data={"window": {"title": "圖片檢視器"}, "source": "win32_child_controls",
                  "elements": [], "element_count": 0},
        ),
    )

    env = direct_local_tasks.maybe_handle("幫我描述目前畫面", "screen-task")

    assert env is not None
    assert env["meta"]["reason"] == "direct_read_screen"
    assert env["context_update"]["screen_snapshot_sparse"] is True
    assert env["context_update"]["snapshot_source"] == "win32_child_controls"
    assert "沒有讀到足夠的可見文字" in env["friendly_message"]
    assert "截圖/視覺辨識" in env["friendly_message"]


def test_browser_tabs_inquiry_uses_safe_read_only_snapshot(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(
            success=True,
            summary="browser snapshot ready",
            verified=True,
            data={"browser": {
                "tabs_available": True,
                "tab_count": 2,
                "domains": ["example.com", "youtube.com"],
                "tabs": [
                    {"title": "Example", "domain": "example.com", "active": False},
                    {"title": "YouTube", "domain": "youtube.com", "active": True},
                ],
            }},
        )

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("Chrome 現在有哪些分頁？", "tabs-task")

    assert env is not None
    assert env["meta"]["reason"] == "direct_browser_tabs"
    assert env["meta"]["tab_count"] == 2
    assert "目前頁面是「YouTube（youtube.com）」" in env["friendly_message"]
    assert "沒有讀取頁面內容" in env["friendly_message"]
    assert env["context_update"]["active_browser_title"] == "YouTube"
    assert calls == [("computer_environment_snapshot", {
        "include_apps": False,
        "include_browser": True,
        "include_tabs": True,
        "app_limit": 1,
        "force_refresh": False,
    })]


def test_active_browser_page_inquiry_uses_same_direct_route(monkeypatch):
    monkeypatch.setattr(
        direct_local_tasks.registry,
        "dispatch",
        lambda _name, _args: ToolResult(
            success=True,
            verified=True,
            data={"browser": {
                "tabs_available": True,
                "tab_count": 1,
                "domains": ["example.com"],
                "tabs": [{"title": "Example", "domain": "example.com", "active": True}],
            }},
        ),
    )

    env = direct_local_tasks.maybe_handle("我現在瀏覽器在哪一頁？", "active-tab-task")

    assert env is not None
    assert env["meta"]["reason"] == "direct_browser_tabs"
    assert env["context_update"]["visible_browser_domains"] == ["example.com"]


def test_direct_open_app_calls_desktop_tool(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="ok", verified=True)

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("打開記事本", "c")

    assert env is not None
    assert env["meta"]["reason"] == "direct_open_app"
    assert "開好了" in env["friendly_message"]
    assert calls == [("desktop_open_app", {"app_name": "記事本"})]


def test_direct_open_line_prefers_desktop_app(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="ok", verified=True)

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("幫我開啟 LINE", "c")

    assert env is not None
    assert env["meta"]["reason"] == "direct_open_app"
    assert calls == [("desktop_open_app", {"app_name": "LINE"})]


def test_direct_open_app_accepts_common_user_suffixes(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="ok", verified=True)

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("打開 LINE 軟體", "c")
    env2 = direct_local_tasks.maybe_handle("打開 Chrome 瀏覽器", "c")
    env3 = direct_local_tasks.maybe_handle("開啟 Excel 程式", "c")

    assert env["meta"]["reason"] == "direct_open_app"
    # P0f F9: a browser is not opened by desktop_open_app (the browser tools choose its
    # window); this sentence is no fixed desktop route any more.
    assert env2 is None or env2["meta"]["reason"] != "direct_open_app"
    assert env3["meta"]["reason"] == "direct_open_app"
    assert calls == [
        ("desktop_open_app", {"app_name": "LINE"}),
        ("desktop_open_app", {"app_name": "Excel"}),
    ]


def test_direct_open_file_explorer_aliases(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="ok", verified=True)

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("打開我的電腦", "c")
    env2 = direct_local_tasks.maybe_handle("打開資料夾", "c")
    env3 = direct_local_tasks.maybe_handle("打開本機", "c")

    assert env["meta"]["reason"] == "direct_open_app"
    assert env2["meta"]["reason"] == "direct_open_app"
    assert env3["meta"]["reason"] == "direct_open_app"
    assert calls == [
        ("desktop_open_app", {"app_name": "檔案總管"}),
        ("desktop_open_app", {"app_name": "檔案總管"}),
        ("desktop_open_app", {"app_name": "檔案總管"}),
    ]


def test_direct_open_app_accepts_meeting_and_chat_aliases(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="ok", verified=True)

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    prompts = [
        "打開 Teams",
        "打開 Zoom",
        "打開 Discord",
        "打開 Telegram",
        "打開 WhatsApp",
        "打開賴",
    ]
    envs = [direct_local_tasks.maybe_handle(p, "c") for p in prompts]

    assert all(env and env["meta"]["reason"] == "direct_open_app" for env in envs)
    assert calls == [
        ("desktop_open_app", {"app_name": "Microsoft Teams"}),
        ("desktop_open_app", {"app_name": "Zoom"}),
        ("desktop_open_app", {"app_name": "Discord"}),
        ("desktop_open_app", {"app_name": "Telegram"}),
        ("desktop_open_app", {"app_name": "WhatsApp"}),
        ("desktop_open_app", {"app_name": "LINE"}),
    ]


def test_direct_open_app_accepts_office_and_system_aliases(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="ok", verified=True)

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    prompts = [
        "打開文書軟體",
        "打開表格軟體",
        "打開 PPT",
        "打開筆記軟體",
        "打開程式編輯器",
    ]
    envs = [direct_local_tasks.maybe_handle(p, "c") for p in prompts]

    assert all(env and env["meta"]["reason"] == "direct_open_app" for env in envs)
    assert calls == [
        ("desktop_open_app", {"app_name": "Word"}),
        ("desktop_open_app", {"app_name": "Excel"}),
        ("desktop_open_app", {"app_name": "PowerPoint"}),
        ("desktop_open_app", {"app_name": "OneNote"}),
        ("desktop_open_app", {"app_name": "Visual Studio Code"}),
    ]
    # P0f F9: 「打開微軟 Edge」 is a browser - not a fixed desktop route any more.
    edge = direct_local_tasks.maybe_handle("打開微軟 Edge", "c")
    assert (edge is None or edge["meta"]["reason"] != "direct_open_app") and len(calls) == 5


def test_direct_line_read_uses_visible_snapshot(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        if name == "desktop_open_app":
            return ToolResult(success=True, summary="LINE opened", verified=True)
        assert name == "desktop_snapshot"
        return ToolResult(
            success=True,
            summary="snapshot ready",
            verified=True,
            data={
                "window": {"title": "LINE", "process_name": "LINE.exe"},
                "revision": 9,
                "elements": [{"name": "小明"}, {"name": "明天十點見"}, {"name": "訊息輸入"}],
                "element_count": 3,
            },
        )

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("幫我讀 LINE 訊息", "line-read")

    assert env is not None
    assert env["meta"]["reason"] == "direct_line_read"
    assert env["context_update"]["line_visible_text"] == ["小明", "明天十點見"]
    assert env["context_update"]["line_visible_recent_messages"] == ["小明", "明天十點見"]
    assert env["context_update"]["line_raw_visible_text_count"] == 3
    assert "目前只能讀取 LINE 視窗上看得到的內容" in env["friendly_message"]
    assert calls == [
        ("desktop_get_active_window", {}),
        ("desktop_open_app", {"app_name": "LINE"}),
        ("desktop_snapshot", {"max_controls": 120}),
    ]


def test_direct_line_read_filters_ui_and_keeps_recent_visible_messages(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        if name == "desktop_open_app":
            return ToolResult(success=True, summary="LINE opened", verified=True)
        return ToolResult(
            success=True,
            summary="snapshot ready",
            verified=True,
            data={
                "window": {"title": "LINE", "process_name": "LINE.exe"},
                "revision": 12,
                "elements": [
                    {"name": "搜尋"},
                    {"name": "小明"},
                    {"name": "傳送"},
                    {"name": "明天十點見"},
                    {"name": "明天十點見"},
                    {"name": "OK，我到了"},
                    {"name": "訊息輸入"},
                ],
                "element_count": 7,
            },
        )

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("摘要 LINE 訊息", "line-read-summary")

    assert env is not None
    assert env["meta"]["reason"] == "direct_line_read"
    assert env["context_update"]["line_visible_text"] == ["小明", "明天十點見", "OK，我到了"]
    assert env["context_update"]["line_visible_recent_messages"] == ["小明", "明天十點見", "OK，我到了"]
    assert "傳送" not in env["friendly_message"]
    assert "訊息輸入" not in env["friendly_message"]
    assert calls == [
        ("desktop_get_active_window", {}),
        ("desktop_open_app", {"app_name": "LINE"}),
        ("desktop_snapshot", {"max_controls": 120}),
    ]


def test_direct_line_read_stops_when_snapshot_is_not_line(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        if name == "desktop_open_app":
            return ToolResult(success=True, summary="LINE opened", verified=True)
        return ToolResult(
            success=True,
            summary="snapshot ready",
            verified=True,
            data={
                "window": {"title": "Google Chrome", "process_name": "chrome.exe"},
                "revision": 10,
                "elements": [{"name": "not line"}],
                "element_count": 1,
            },
        )

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("幫我讀 LINE 訊息", "line-read-not-line")

    assert env is not None
    assert env["meta"]["reason"] == "direct_line_read_window_not_line"
    assert env["status"] == router.progress.NEEDS_USER_ATTENTION
    assert calls == [
        ("desktop_get_active_window", {}),
        ("desktop_open_app", {"app_name": "LINE"}),
        ("desktop_snapshot", {"max_controls": 120}),
    ]


def test_direct_line_reply_drafts_but_does_not_send(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary=name, verified=True,
                          data={"window": {"title": "LINE", "process_name": "LINE.exe"}})

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)
    direct_local_tasks._LINE_PENDING.clear()

    env = direct_local_tasks.maybe_handle("在目前 LINE 聊天室回覆：收到，我晚點看", "line-reply")

    assert env is not None
    assert env["meta"]["reason"] == "direct_line_reply_drafted"
    assert env["status"] == router.progress.NEEDS_USER_ATTENTION
    assert env["confirmation"]["risk"] == "high"
    assert env["context_update"]["pending_line_reply"] is True
    assert env["context_update"]["line_reply_preview"] == "收到，我晚點看"
    assert ("desktop_press_key", {"key": "Enter"}) not in calls
    assert calls == [
        ("desktop_get_active_window", {}),
        ("desktop_open_app", {"app_name": "LINE"}),
        ("desktop_snapshot", {"max_controls": 120}),
        ("desktop_type_text", {"text": "收到，我晚點看", "use_clipboard_paste": True}),
    ]


def test_direct_line_reply_skips_open_when_line_is_foreground(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        if name == "desktop_get_active_window":
            return ToolResult(
                success=True,
                summary="active",
                verified=True,
                data={"title": "LINE", "process_name": "LINE.exe"},
            )
        if name == "desktop_open_app":
            raise AssertionError("LINE is already foreground; do not reopen it")
        if name == "desktop_snapshot":
            raise AssertionError("current LINE chat reply should not snapshot when LINE is already foreground")
        return ToolResult(
            success=True,
            summary=name,
            verified=True,
            data={"window": {"title": "LINE", "process_name": "LINE.exe"}, "elements": []},
        )

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)
    direct_local_tasks._LINE_PENDING.clear()

    env = direct_local_tasks.maybe_handle("在目前 LINE 聊天室回覆：收到，我晚點看", "line-fast-reply")

    assert env is not None
    assert env["meta"]["reason"] == "direct_line_reply_drafted"
    assert calls == [
        ("desktop_get_active_window", {}),
        ("desktop_type_text", {"text": "收到，我晚點看", "use_clipboard_paste": True}),
    ]


def test_direct_line_reply_current_chat_shorthand_drafts_but_does_not_send(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary=name, verified=True,
                          data={"window": {"title": "LINE", "process_name": "LINE.exe"}})

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)
    direct_local_tasks._LINE_PENDING.clear()

    env = direct_local_tasks.maybe_handle("回他：收到，我晚點看", "line-reply-short")

    assert env is not None
    assert env["meta"]["reason"] == "direct_line_reply_drafted"
    assert env["status"] == router.progress.NEEDS_USER_ATTENTION
    assert env["confirmation"]["risk"] == "high"
    assert ("desktop_press_key", {"key": "Enter"}) not in calls
    assert calls == [
        ("desktop_get_active_window", {}),
        ("desktop_open_app", {"app_name": "LINE"}),
        ("desktop_snapshot", {"max_controls": 120}),
        ("desktop_type_text", {"text": "收到，我晚點看", "use_clipboard_paste": True}),
    ]


def test_direct_line_reply_to_line_shorthand_uses_current_chat(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary=name, verified=True,
                          data={"window": {"title": "LINE", "process_name": "LINE.exe"}})

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)
    direct_local_tasks._LINE_PENDING.clear()

    env = direct_local_tasks.maybe_handle("回 LINE 說：收到，我晚點看", "line-reply-to-line")

    assert env is not None
    assert env["meta"]["reason"] == "direct_line_reply_drafted"
    assert env["status"] == router.progress.NEEDS_USER_ATTENTION
    assert env["context_update"]["pending_line_reply"] is True
    assert ("desktop_press_key", {"key": "Enter"}) not in calls
    assert calls == [
        ("desktop_get_active_window", {}),
        ("desktop_open_app", {"app_name": "LINE"}),
        ("desktop_snapshot", {"max_controls": 120}),
        ("desktop_type_text", {"text": "收到，我晚點看", "use_clipboard_paste": True}),
    ]


def _line_app_stub(monkeypatch, found, put=True):
    from app.desktop import line_app

    calls = []
    monkeypatch.setattr(line_app, "open_chat", lambda name: calls.append(("open_chat", name)) or found)
    monkeypatch.setattr(line_app, "put_message",
                        lambda handle, text: calls.append(("put_message", handle, text)) or put)
    monkeypatch.setattr(direct_local_tasks.registry, "dispatch",
                        lambda name, args: calls.append((name, args)) or ToolResult(
                            success=True, summary=name, verified=True))
    direct_local_tasks._LINE_PENDING.clear()
    return calls


def test_direct_line_reply_to_contact_opens_chat_and_drafts(monkeypatch):
    calls = _line_app_stub(monkeypatch, {"ok": True, "handle": "42"})

    env = direct_local_tasks.maybe_handle("回覆小明 LINE：收到，我晚點看", "line-contact-reply")

    assert env["meta"]["reason"] == "direct_line_reply_drafted"
    assert env["status"] == router.progress.NEEDS_USER_ATTENTION
    assert env["context_update"]["line_target_contact"] == "小明"
    assert "要送出嗎" in env["friendly_message"]
    assert env["confirmation"]["summary"] == "在「LINE」傳給「小明」：「收到，我晚點看」"
    assert ("desktop_press_key", {"key": "Enter"}) not in calls
    assert calls == [("desktop_open_app", {"app_name": "LINE"}), ("open_chat", "小明"),
                     ("put_message", "42", "收到，我晚點看")]


def test_direct_line_reply_to_contact_does_not_guess_when_not_unique(monkeypatch):
    calls = _line_app_stub(monkeypatch, {"ok": False, "reason": "ambiguous", "count": 2})

    env = direct_local_tasks.maybe_handle("回覆小明 LINE：收到，我晚點看", "line-contact-ambiguous")

    assert env["meta"]["reason"] == "direct_line_reply_contact_ambiguous"
    assert env["status"] == router.progress.NEEDS_USER_ATTENTION
    assert env["context_update"]["pending_line_reply"] is False
    assert not any(c[0] == "put_message" for c in calls)


def test_a_yes_sends_the_prepared_message_and_checks_the_chat(monkeypatch):
    from app.desktop import line_app

    _line_app_stub(monkeypatch, {"ok": True, "handle": "42"})
    direct_local_tasks.maybe_handle("幫我用LINE傳訊息給測試聯絡人，內容是：晚點到", "line-yes")
    sent = []
    monkeypatch.setattr(line_app, "send", lambda h, t: sent.append((h, t)) or {"sent": True})
    env = direct_local_tasks.maybe_handle("好", "line-yes")
    assert sent == [("42", "晚點到")]
    assert env["meta"]["reason"] == "direct_line_reply_sent" and env["status"] == router.progress.DONE
    assert "已經傳給「測試聯絡人」了" in env["friendly_message"]


def test_a_no_leaves_it_unsent(monkeypatch):
    from app.desktop import line_app

    _line_app_stub(monkeypatch, {"ok": True, "handle": "42"})
    direct_local_tasks.maybe_handle("幫我用LINE傳訊息給測試聯絡人，內容是：晚點到", "line-no")
    monkeypatch.setattr(line_app, "send", lambda h, t: (_ for _ in ()).throw(AssertionError("sent")))
    env = direct_local_tasks.maybe_handle("不要", "line-no")
    assert env["meta"]["reason"] == "direct_line_reply_cancelled"
def test_direct_line_reply_does_not_type_when_snapshot_is_not_line(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        if name == "desktop_open_app":
            return ToolResult(success=True, summary="LINE opened", verified=True)
        if name == "desktop_snapshot":
            return ToolResult(
                success=True,
                summary="snapshot ready",
                verified=True,
                data={"window": {"title": "記事本", "process_name": "notepad.exe"}},
            )
        raise AssertionError("should not type into a non-LINE foreground window")

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)
    direct_local_tasks._LINE_PENDING.clear()

    env = direct_local_tasks.maybe_handle("在目前 LINE 聊天室回覆：收到，我晚點看", "line-reply-not-line")

    assert env is not None
    assert env["meta"]["reason"] == "direct_line_reply_window_not_line"
    assert env["status"] == router.progress.NEEDS_USER_ATTENTION
    assert calls == [
        ("desktop_get_active_window", {}),
        ("desktop_open_app", {"app_name": "LINE"}),
        ("desktop_snapshot", {"max_controls": 120}),
    ]


def test_direct_line_send_requires_confirmation_and_line_foreground(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        if name == "desktop_get_active_window":
            return ToolResult(success=True, summary="active", verified=True,
                              data={"title": "LINE", "process_name": "LINE.exe"})
        return ToolResult(success=True, summary=name, verified=True)

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)
    direct_local_tasks._LINE_PENDING.clear()
    direct_local_tasks._LINE_PENDING["line-send"] = {"content_preview": "ok",
                                                     "created_at": time.time()}

    env = direct_local_tasks.maybe_handle("確定送出", "line-send")

    assert env is not None
    # Enter was pressed; the key alone is not proof LINE delivered anything.
    assert env["meta"]["reason"] == "direct_line_reply_enter_unverified"
    assert "已送出" not in env["friendly_message"]
    assert calls == [
        ("desktop_get_active_window", {}),
        ("desktop_press_key", {"key": "Enter"}),
    ]
    assert "line-send" not in direct_local_tasks._LINE_PENDING


def test_direct_open_common_ai_and_work_sites(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="ok", verified=True,
                          data={"url": args["url"]})

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("幫我打開 ChatGPT", "c")
    env2 = direct_local_tasks.maybe_handle("開啟雲端硬碟", "c")
    env3 = direct_local_tasks.maybe_handle("打開小言官網", "c")

    assert env["meta"]["reason"] == "direct_open_site"
    assert calls[0] == ("browser_navigate", {"url": "https://chatgpt.com/"})
    assert env2["meta"]["reason"] == "direct_open_site"
    assert calls[1] == ("browser_navigate", {"url": "https://drive.google.com/"})
    assert env3["meta"]["reason"] == "direct_open_site"
    assert calls[2] == ("browser_navigate", {"url": "https://twfzai.com/"})


def test_direct_open_common_office_apps(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="ok", verified=True)

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("打開 Excel", "c")
    env2 = direct_local_tasks.maybe_handle("打開程式碼", "c")

    assert env["meta"]["reason"] == "direct_open_app"
    assert env2["meta"]["reason"] == "direct_open_app"
    assert calls == [
        ("desktop_open_app", {"app_name": "Excel"}),
        ("desktop_open_app", {"app_name": "Visual Studio Code"}),
    ]


def test_direct_open_common_windows_settings(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="ok", verified=True)

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("打開工作管理員", "c")
    env2 = direct_local_tasks.maybe_handle("打開麥克風設定", "c")

    assert env["meta"]["reason"] == "direct_open_app"
    assert env2["meta"]["reason"] == "direct_open_app"
    assert calls == [
        ("desktop_open_app", {"app_name": "工作管理員"}),
        ("desktop_open_app", {"app_name": "麥克風設定"}),
    ]


def test_direct_open_common_user_folders(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="ok", verified=True)

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("打開下載資料夾", "c")
    env2 = direct_local_tasks.maybe_handle("打開桌面資料夾", "c")

    assert env["meta"]["reason"] == "direct_open_common_folder"
    assert env2["meta"]["reason"] == "direct_open_common_folder"
    home = Path.home()
    assert calls == [
        ("desktop_open_path", {"path": str(home / "Downloads")}),
        ("desktop_open_path", {"path": str(home / "Desktop")}),
    ]


def test_direct_open_named_file_in_known_folder_when_unique(monkeypatch, tmp_path):
    from app.files import browse

    calls = []
    target = tmp_path / "成交報表.pdf"

    monkeypatch.setattr(browse, "resolve_location", lambda text: str(tmp_path))
    monkeypatch.setattr(
        browse,
        "search_folder",
        lambda root, query, max_results=25, **bounds: {
            "ok": True,
            "items": [{"name": target.name, "path": str(target), "is_dir": False}],
        },
    )

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="已開啟成交報表.pdf", verified=True)

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("打開下載資料夾裡的成交報表", "named-open")

    assert env is not None
    assert env["meta"]["reason"] == "direct_open_named_local_item"
    assert calls == [("desktop_open_path", {"path": str(target)})]


def test_direct_open_named_file_lists_ambiguous_matches(monkeypatch, tmp_path):
    from app.files import browse
    from app.db import database

    first = tmp_path / "報表一.pdf"
    second = tmp_path / "報表二.pdf"
    monkeypatch.setattr(browse, "resolve_location", lambda text: str(tmp_path))
    monkeypatch.setattr(
        browse,
        "search_folder",
        lambda root, query, max_results=25, **bounds: {
            "ok": True,
            "items": [
                {"name": first.name, "path": str(first), "is_dir": False},
                {"name": second.name, "path": str(second), "is_dir": False},
            ],
        },
    )
    monkeypatch.setattr(
        direct_local_tasks.registry,
        "dispatch",
        lambda name, args: (_ for _ in ()).throw(AssertionError("ambiguous item must not open")),
    )

    env = direct_local_tasks.maybe_handle("打開桌面的報表", "named-ambiguous")

    assert env is not None
    assert env["meta"]["reason"] == "direct_open_named_local_item_needs_selection"
    assert env["status"] == router.progress.NEEDS_USER_ATTENTION
    state = database.get_task_state("named-ambiguous")
    assert len(state["browse_candidates"]) == 2


def test_direct_open_named_file_reports_not_found(monkeypatch, tmp_path):
    from app.files import browse

    monkeypatch.setattr(browse, "resolve_location", lambda text: str(tmp_path))
    monkeypatch.setattr(
        browse,
        "search_folder",
        lambda root, query, max_results=25, **bounds: {"ok": True, "items": []},
    )

    env = direct_local_tasks.maybe_handle("打開文件資料夾的合約", "named-missing")

    assert env is not None
    assert env["meta"]["reason"] == "direct_open_named_local_item_not_found"
    assert "沒有找到" in env["friendly_message"]


def test_direct_open_any_local_file_searches_common_folders(monkeypatch, tmp_path):
    desktop = tmp_path / "Desktop"
    downloads = tmp_path / "Downloads"
    desktop.mkdir()
    downloads.mkdir()
    target = downloads / "成交報表.pdf"
    target.write_text("dummy", encoding="utf-8")
    calls = []

    monkeypatch.setattr(direct_local_tasks.Path, "home", lambda: tmp_path)

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="已開啟成交報表.pdf", verified=True)

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("打開電腦裡的成交報表", "any-open")

    assert env is not None
    assert env["meta"]["reason"] == "direct_open_any_local_item"
    assert calls == [("desktop_open_path", {"path": str(target)})]


def test_direct_open_any_local_file_lists_ambiguous_matches(monkeypatch, tmp_path):
    from app.db import database

    desktop = tmp_path / "Desktop"
    downloads = tmp_path / "Downloads"
    desktop.mkdir()
    downloads.mkdir()
    (desktop / "成交報表.pdf").write_text("dummy", encoding="utf-8")
    (downloads / "成交報表.xlsx").write_text("dummy", encoding="utf-8")

    monkeypatch.setattr(direct_local_tasks.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(
        direct_local_tasks.registry,
        "dispatch",
        lambda name, args: (_ for _ in ()).throw(AssertionError("ambiguous item must not open")),
    )

    env = direct_local_tasks.maybe_handle("打開電腦裡的成交報表", "any-ambiguous")

    assert env is not None
    assert env["meta"]["reason"] == "direct_open_named_local_item_needs_selection"
    assert env["status"] == router.progress.NEEDS_USER_ATTENTION
    state = database.get_task_state("any-ambiguous")
    assert len(state["browse_candidates"]) == 2


def test_direct_open_any_local_file_does_not_steal_list_reference(monkeypatch, tmp_path):
    monkeypatch.setattr(direct_local_tasks.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(
        direct_local_tasks.registry,
        "dispatch",
        lambda name, args: (_ for _ in ()).throw(
            AssertionError("list references must not trigger local file search/open")
        ),
    )

    assert direct_local_tasks.maybe_handle("幫我開第一篇", "list-ref") is None
    assert direct_local_tasks.maybe_handle("打開最新那則", "list-ref") is None
    assert direct_local_tasks.maybe_handle("點第一個連結", "list-ref") is None


def test_direct_local_search_does_not_steal_social_style_learning(monkeypatch):
    monkeypatch.setattr(
        direct_local_tasks,
        "_search_common_local_items",
        lambda query: (_ for _ in ()).throw(
            AssertionError("social style learning must never scan local folders")
        ),
    )

    assert direct_local_tasks.maybe_handle(
        "打開我的FB 去學習我的發文風格10篇", "style-learning"
    ) is None


def test_direct_open_my_fb_is_a_website_not_a_local_filename(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="已開啟 Facebook", verified=True)

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)
    env = direct_local_tasks.maybe_handle("打開我的FB", "my-fb")

    assert env is not None
    assert env["meta"]["reason"] == "direct_open_site"
    assert calls == [("browser_navigate", {"url": "https://www.facebook.com/"})]


def test_direct_open_fb_collapses_overlapping_voice_chunks(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="已開啟 Facebook", verified=True)

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)
    env = direct_local_tasks.maybe_handle("然後打開FB，打開FB", "voice-fb")

    assert env is not None
    assert env["meta"]["reason"] == "direct_open_site"
    assert env["meta"]["tool_loop"] is False
    assert env["meta"]["route_class"] == "deterministic"
    assert env["metrics"]["llm_rounds"] == 0
    assert calls == [("browser_navigate", {"url": "https://www.facebook.com/"})]

    env = direct_local_tasks.maybe_handle("打開FB打開FB", "voice-fb-inline")

    assert env is not None
    assert env["meta"]["reason"] == "direct_open_site"
    assert env["meta"]["tool_loop"] is False
    assert calls == [
        ("browser_navigate", {"url": "https://www.facebook.com/"}),
        ("browser_navigate", {"url": "https://www.facebook.com/"}),
    ]


def test_router_keeps_repeated_open_fb_out_of_model_loop(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="已開啟 Facebook", verified=True,
                          data={"url": "https://www.facebook.com/"})

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)
    env = router.handle_chat("然後打開FB，打開FB", "voice-fb-router")

    assert env["meta"]["reason"] == "direct_open_site"
    assert env["meta"]["route_class"] == "deterministic"
    assert env["meta"]["tool_loop"] is False
    assert env["metrics"]["llm_rounds"] == 0
    assert calls == [("browser_navigate", {"url": "https://www.facebook.com/"})]


def test_router_direct_action_keeps_current_generation_running(monkeypatch):
    from app.agent import cancellation

    observed = []

    def fake_dispatch(name, args):
        observed.append({
            "name": name,
            "active_cancelled": cancellation.active_cancelled(),
        })
        return ToolResult(success=True, summary="已開啟 Google", verified=True,
                          data={"url": "https://www.google.com/"})

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)
    env = router.handle_chat("打開 Google", "direct-generation-router")

    assert env["status"] == "已完成"
    assert observed == [{"name": "browser_navigate", "active_cancelled": False}]
    assert env["metrics"]["time_to_first_action_ms"] >= 0
    assert env["metrics"]["milestones_ms"]["tool_started"] >= 0


def test_direct_open_explicit_local_path(monkeypatch, tmp_path):
    target = tmp_path / "report.pdf"
    target.write_text("dummy", encoding="utf-8")
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="已要求 Windows 開啟檔案「report.pdf」。",
                          verified=False, data={"name": "report.pdf"})

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle(f"打開 {target}", "c")

    assert env is not None
    assert env["meta"]["reason"] == "direct_open_path"
    assert calls == [("desktop_open_path", {"path": str(target)})]


def test_direct_web_search_calls_browser_navigate(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="ok", verified=True,
                          data={"url": args["url"]})

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("用 Chrome 搜尋 台灣 AI 新聞", "c")

    assert env is not None
    assert env["meta"]["reason"] == "direct_web_search"
    assert calls[0][0] == "browser_navigate"
    assert calls[0][1]["url"].startswith("https://www.google.com/search?q=")
    assert "台灣" in env["friendly_message"]


def test_direct_web_search_does_not_steal_external_action():
    assert direct_local_tasks.maybe_handle("搜尋 登入銀行轉帳", "c") is None


def test_direct_web_find_calls_browser_navigate(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="ok", verified=True,
                          data={"url": args["url"]})

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("幫我找楊梅美食", "c")

    assert env is not None
    assert env["meta"]["reason"] == "direct_web_find"
    assert calls[0][0] == "browser_navigate"
    assert "q=%E6%A5%8A%E6%A2%85%E7%BE%8E%E9%A3%9F" in calls[0][1]["url"]


def test_direct_web_find_does_not_steal_research_answer_requests():
    assert direct_local_tasks.maybe_handle("幫我找今天房地產新聞，列出10則", "c") is None


def test_open_site_does_not_steal_media_playback():
    assert direct_local_tasks.maybe_handle("幫我開啟YouTube播放熱血音樂", "c") is None


def test_open_app_does_not_steal_web_url():
    assert direct_local_tasks._open_app("打開 example.com") is None


def test_stream_screenshot_routes_before_brain(monkeypatch):
    monkeypatch.setattr(router, "select_provider", lambda: (None, "no_api_key"))
    monkeypatch.setattr(direct_local_tasks.registry, "dispatch",
                        lambda name, args: ToolResult(success=True, summary="ok", verified=True,
                                                      data={"artifact_id": "shot_2"}))

    res = _final(list(router.handle_chat_stream("幫我截圖", "direct-shot")))

    assert res["meta"]["reason"] == "direct_screenshot"
    assert res["context_update"]["artifacts"] == ["shot_2"]


def test_stream_read_screen_routes_before_brain(monkeypatch):
    monkeypatch.setattr(router, "select_provider", lambda: (None, "no_api_key"))
    monkeypatch.setattr(
        direct_local_tasks.registry,
        "dispatch",
        lambda name, args: ToolResult(
            success=True,
            summary="snapshot ready",
            verified=True,
            data={"window": {"title": "記事本", "process_name": "notepad.exe"},
                  "revision": 3,
                  "elements": [{"name": "未命名"}, {"name": "文字編輯"}],
                  "element_count": 2},
        ),
    )

    res = _final(list(router.handle_chat_stream("幫我看目前畫面", "direct-screen")))

    assert res["meta"]["reason"] == "direct_read_screen"
    assert res["context_update"]["visible_screen_text"] == ["未命名", "文字編輯"]


def test_direct_open_computer_files_routes_to_file_manager(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="opened", verified=True)

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("打開電腦裡的資料夾", "c")
    env2 = direct_local_tasks.maybe_handle("幫我打開本機內的檔案", "c")

    assert env["meta"]["reason"] == "direct_open_file_manager"
    assert env2["meta"]["reason"] == "direct_open_file_manager"
    assert calls == [
        ("desktop_open_app", {"app_name": "檔案總管"}),
        ("desktop_open_app", {"app_name": "檔案總管"}),
    ]


def test_direct_line_read_accepts_short_read_line(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        if name == "desktop_open_app":
            return ToolResult(success=True, summary="LINE opened", verified=True)
        return ToolResult(
            success=True,
            summary="snapshot ready",
            verified=True,
            data={
                "window": {"title": "LINE", "process_name": "LINE.exe"},
                "revision": 21,
                "elements": [{"name": "小美"}, {"name": "等等開會"}, {"name": "傳送"}],
                "element_count": 3,
            },
        )

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("讀LINE", "line-short-read")

    assert env is not None
    assert env["meta"]["reason"] == "direct_line_read"
    assert env["context_update"]["line_visible_recent_messages"] == ["小美", "等等開會"]
    assert calls == [
        ("desktop_get_active_window", {}),
        ("desktop_open_app", {"app_name": "LINE"}),
        ("desktop_snapshot", {"max_controls": 120}),
    ]


def test_direct_line_reply_intent_without_content_opens_line_and_prompts(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="LINE opened", verified=True)

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)

    env = direct_local_tasks.maybe_handle("幫我回覆LINE訊息", "line-reply-intent")

    assert env is not None
    assert env["meta"]["reason"] == "direct_line_reply_needs_content"
    assert env["status"] == router.progress.NEEDS_USER_ATTENTION
    assert "我不會自動猜聯絡人" in env["friendly_message"]
    assert calls == [("desktop_open_app", {"app_name": "LINE"})]


def test_the_line_route_owns_the_answer_to_its_own_question(monkeypatch):
    _line_app_stub(monkeypatch, {"ok": True, "handle": "42"})
    direct_local_tasks.maybe_handle("幫我用LINE傳訊息給測試聯絡人，內容是：晚點到", "line-owns")
    assert direct_local_tasks.awaits_line_answer("line-owns")
    assert not direct_local_tasks.awaits_line_answer("another-conversation")
