"""What the first Jarvis benchmark found on the real computer (2026-11-15): 「把記事本關掉」
was answered 「關掉了。」 with Notepad still open (no tool closed windows), 「打開我的下載資料夾」
looked for a folder named 「我的下載」, and fixed replies read 「完成，已幫您開啟 記事本。」."""
from __future__ import annotations

import pytest

from app.agent import completion_claim, direct_local_tasks, safety
from app.desktop import worker


@pytest.mark.parametrize("said", ["關掉了。", "已經幫你把記事本關掉了。", "兩個視窗都關閉了", "記事本關好了"])
def test_a_close_claim_is_seen(said):
    assert completion_claim.claims_closed(said)


@pytest.mark.parametrize("said", ["要不要我幫你關掉？", "記事本還沒關，跳出要不要存檔。", "我關不掉它", "已經開好了。"])
def test_an_offer_or_an_honest_account_is_not_a_close_claim(said):
    assert not completion_claim.claims_closed(said)


def test_only_a_close_that_worked_backs_the_claim():
    assert completion_claim.step_closed_something({"tool": "desktop_close_window", "success": True})
    assert not completion_claim.step_closed_something({"tool": "desktop_press_key", "success": False})
    assert not completion_claim.step_closed_something({"tool": "desktop_focus_window", "success": True})


class _Windows:
    def __init__(self, windows):
        self.windows, self.closed = list(windows), []

    def list_windows(self, max_windows=200):
        return [w for w in self.windows if w["window_handle"] not in self.closed]


@pytest.fixture
def desktop(monkeypatch):
    wins = _Windows([
        {"window_handle": "11", "title": "無標題 - 記事本", "process_name": "notepad.exe", "process_id": 1},
        {"window_handle": "22", "title": "下載", "process_name": "explorer.exe", "process_id": 2},
        {"window_handle": "33", "title": "Gmail - Google Chrome", "process_name": "chrome.exe", "process_id": 3},
        {"window_handle": "44", "title": "小言 AI", "process_name": "pythonw.exe", "process_id": 4},
    ])
    monkeypatch.setattr(worker, "win", wins)

    class _User32:
        @staticmethod
        def PostMessageW(handle, msg, w, lparam):
            wins.closed.append(str(handle))

    class _Windll:
        user32 = _User32()

    import ctypes

    monkeypatch.setattr(ctypes, "windll", _Windll(), raising=False)
    return wins


def test_a_window_is_closed_and_checked_gone(desktop):
    got = worker._close_window({"title": "記事本"})
    assert got["success"] and got["verified"] and got["closed"] == ["無標題 - 記事本"]


@pytest.mark.parametrize("title,why", [("Chrome", "browser_window"), ("小言", "own_window")])
def test_a_browser_window_and_xiaoyans_own_are_never_closed_this_way(desktop, title, why):
    got = worker._close_window({"title": title})
    assert not got["success"] and got["error_type"] == why and not desktop.closed


def test_closing_a_window_is_not_asked():
    assert not safety.evaluate("desktop_close_window", {"title": "記事本"}).get("requires_confirmation")


@pytest.mark.parametrize("said", ["打開我的下載資料夾", "幫我打開電腦的桌面", "開啟我的文件資料夾"])
def test_my_everyday_folder_is_that_folder(said):
    m = direct_local_tasks._OPEN_COMMON_FOLDER_RE.search(said)
    assert m and m.group("folder") in direct_local_tasks._COMMON_FOLDER_PATHS


def test_fixed_replies_say_it_like_a_person():
    import inspect

    import re

    source = inspect.getsource(direct_local_tasks)
    code = "\n".join(re.sub(r"#.*$", "", line) for line in source.splitlines()
                     if not line.strip().startswith(("#", '"""')))
    assert not re.search(r"_done\([^)]*完成，已幫您", code) and 'f"我卡在' not in code
    assert direct_local_tasks._failed("開啟 記事本", "找不到這個程式") == \
        direct_local_tasks._prefix() + "開啟 記事本沒有成功：找不到這個程式。"


def test_a_slow_social_step_says_why_and_a_stop_ends_the_wait(monkeypatch):
    """Facebook jobs were stopped by the owner while only waiting on purpose (installed
    records, 2026-11-14): nothing said why, and 「停」 could not end the wait."""
    import time as _time

    from app.agent import cancellation, progress_bus
    from app.social import pacing

    said = []
    monkeypatch.setattr(progress_bus, "report", lambda text, *a, **k: said.append(text))
    pacing._say_why(12.0)
    # Since M9-B (2026-11-16) the reason is the site's rate limit, never 「not to look like a bot」.
    assert said and "頻率上限" in said[0] and "12 秒" in said[0] and "機器人" not in said[0]
    monkeypatch.setattr(cancellation, "active_cancelled", lambda: True)
    started = _time.monotonic()
    assert pacing._wait_unless_stopped(30.0) is True and _time.monotonic() - started < 1
    monkeypatch.setattr(cancellation, "active_cancelled", lambda: False)
    assert pacing._wait_unless_stopped(0.3) is False