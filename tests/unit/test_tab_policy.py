"""Tab policy + registry + executor open_url protection tests (分頁保護與新分頁策略)."""

from app.browser import existing_browser_executor as ex
from app.browser import tab_policy as tp
from app.browser import tab_registry as tr


# --- pure policy ---
def test_classify_control_by_url_and_title():
    assert tp.classify_url("http://127.0.0.1:8800/") == tp.CONTROL
    assert tp.classify_url("https://www.youtube.com") == tp.USER
    assert tp.classify_title("小言 AI · 你的電腦工作助理 - Google Chrome") == tp.CONTROL
    assert tp.classify_title("YouTube - Google Chrome") == tp.UNKNOWN


def test_decide_strategy_protects_control_and_reuses_task():
    assert tp.decide_open_strategy(tp.CONTROL)["strategy"] == "new_tab"          # never overwrite
    assert tp.decide_open_strategy(tp.TASK)["strategy"] == "navigate_current"    # reuse task tab
    assert tp.decide_open_strategy(tp.USER)["strategy"] == "new_tab"             # default protect
    assert tp.decide_open_strategy(tp.USER, explicit_same_tab=True)["strategy"] == "navigate_current"
    assert tp.decide_open_strategy(tp.UNKNOWN)["strategy"] == "new_tab"


def test_new_tab_title_detection():
    assert tp.is_new_tab_title("新分頁 - Google Chrome") is True
    assert tp.is_new_tab_title("New Tab") is True
    assert tp.is_new_tab_title("YouTube - Google Chrome") is False


# --- registry / task context ---
def test_task_context_binds_and_reuses_tab():
    tr.reset_task("taskX")
    tab = tr.add_task_tab("taskX", url="https://youtube.com", title="YouTube - Google Chrome",
                          window_handle="9")
    ctx = tr.task_context("taskX")
    assert tab["tab_id"] in ctx["task_tab_ids"] and ctx["active_task_tab_id"] == tab["tab_id"]
    # foreground title matching the task tab => role task (reuse, not new tab)
    assert tr.current_role_for_task("taskX", current_title="YouTube - Google Chrome") == tp.TASK
    # a different (control) foreground => not the task tab
    assert tr.current_role_for_task("taskX",
                                    current_title="小言 AI · 你的電腦工作助理") == tp.CONTROL


# --- executor open_url protection (mocked keyboard/foreground) ---
def _mock_exec(monkeypatch, fg_title, after_ctrl_t_titles):
    calls = []
    monkeypatch.setattr(ex, "available", lambda: True)
    monkeypatch.setattr(ex, "focus", lambda h, **k: {"foreground": True, "window_title": fg_title})
    seq = iter(after_ctrl_t_titles)
    monkeypatch.setattr(ex, "verify_foreground",
                        lambda h: {"window_title": next(seq, after_ctrl_t_titles[-1]),
                                   "foreground": True, "process": "chrome.exe",
                                   "normal_installed_browser": True})
    monkeypatch.setattr(ex.keyboard, "press_key", lambda k: calls.append(k) or True)
    monkeypatch.setattr(ex.keyboard, "send_text", lambda t, window=None, interval=0.0: calls.append("TYPE:" + t) or len(t))
    return calls


def test_control_tab_opens_new_tab_and_never_overwrites(monkeypatch):
    tr.reset_task("t1")
    calls = _mock_exec(monkeypatch, "小言 AI · 你的電腦工作助理 - Google Chrome",
                       ["新分頁 - Google Chrome", "YouTube - Google Chrome"])
    r = ex.open_url("132314", "https://www.youtube.com", task_id="t1")
    assert r["success"] and r["opened_in"] == "new_tab" and r["control_tab_preserved"] is True
    # Ctrl+T (new tab) MUST come before Ctrl+L (omnibox) — control page never Ctrl+L'd first
    assert "Ctrl+T" in calls and "Ctrl+L" in calls
    assert calls.index("Ctrl+T") < calls.index("Ctrl+L")
    assert any(c.startswith("TYPE:https://www.youtube.com") for c in calls)


def test_new_tab_unverified_does_not_type_url(monkeypatch):
    # Ctrl+T never changes the title (failed) -> must NOT type the URL (protect control)
    tr.reset_task("t2")
    calls = _mock_exec(monkeypatch, "小言 AI · 你的電腦工作助理 - Google Chrome",
                       ["小言 AI · 你的電腦工作助理 - Google Chrome"] * 4)
    r = ex.open_url("1", "https://www.youtube.com", task_id="t2")
    assert r["success"] is False and r["error"] == "could_not_open_new_tab"
    assert r["control_tab_preserved"] is True
    assert "Ctrl+L" not in calls and not any(c.startswith("TYPE:") for c in calls)


def test_blank_navigation_failure_does_not_ctrl_w_close_page(monkeypatch):
    tr.reset_task("t2b")
    calls = _mock_exec(monkeypatch, "小言 AI · 你的電腦工作助理 - Google Chrome",
                       ["新分頁 - Google Chrome"] * 8)
    r = ex.open_url("1", "https://www.facebook.com/", task_id="t2b")
    assert r["success"] is False
    assert r["error"] == "navigation_failed_blank_tab_left_open"
    assert "Ctrl+W" not in calls
    assert "Ctrl+L" in calls


def test_existing_browser_press_blocks_close_shortcut(monkeypatch):
    calls = []
    monkeypatch.setattr(ex.keyboard, "press_key", lambda k: calls.append(k) or True)
    r = ex.press("Ctrl+W")
    assert r["success"] is False
    assert r["error_type"] == "close_page_shortcut_forbidden"
    assert calls == []


def test_task_tab_is_reused_not_new(monkeypatch):
    tr.reset_task("t3")
    tr.add_task_tab("t3", url="https://youtube.com", title="YouTube - Google Chrome",
                    window_handle="5")
    calls = _mock_exec(monkeypatch, "YouTube - Google Chrome", ["YouTube - Google Chrome"])
    r = ex.open_url("5", "https://www.youtube.com/results?q=music", task_id="t3")
    assert r["success"] and r["opened_in"] == "current_tab"     # reused task tab
    assert "Ctrl+T" not in calls                                 # no new tab spawned
