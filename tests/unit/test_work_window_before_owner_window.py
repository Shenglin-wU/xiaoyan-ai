"""Owner's choice A (2026-12-04), after the live run f6e7440e: when the owner asks 小言 to
open a site itself, the task's own work window is opened BEFORE any of the owner's browser
windows is chosen, read or maximized - even with one of them in front.

The live run stopped safely, but only because the test fence stopped it: the router's web
preflight (web_task_entry._RealOps) called the ordinary window choice first, chose the owner's
front Chrome window and read its page by accessibility before anything asked for the work
window. These tests go through the real router entry (router.handle_chat), the real web
preflight and the real runtime router; only Windows itself (window choice, the page read,
maximizing, the browser's command line) and the model are stand-ins. Nothing is opened.
"""

from __future__ import annotations

import uuid

import pytest

from app.agent import preflight_gate, progress, router, turn_context
from app.browser import job_window, perception_hub, runtime_router as rr, task_binding, web_task_entry
from app.browser import window_choice, window_identity, work_window
from app.browser import windows_uia_bridge as bridge

TASK = "小言，自己打開我已經登入的 Facebook，看看我目前管理哪些粉絲專頁。"
EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
OWNER = "8000001"           # an owner Chrome window, in front (a made-up handle)
OURS = "500"                # the work window the task opens


class _Brain:
    name, model = "gemini", "x"

    def build_initial_messages(self, system, user, history=None):
        return [{"role": "user", "content": user}]


class Desk:
    """The Windows side, as the runtime sees it. Records every touch of the owner's window."""

    def __init__(self, monkeypatch, *, opens=True, new_count=1):
        self.events: list[tuple[str, str]] = []
        self.loop_calls = 0
        owner_win = {"window_handle": OWNER, "browser": "chrome", "title": "Gmail - Google Chrome"}

        def decide(*a, **k):
            self.events.append(("window_choice", OWNER))
            return {"window": owner_win, "how": "foreground", "count": 4, "on_desktop": 2, "set_aside": {}}

        def choose(me):
            self.events.append(("choose_owner_window", OWNER))
            return {"window": owner_win}

        def maximize(h):
            self.events.append(("maximize", str(h)))
            return {"maximized": True, "bounds": {}}

        def observe(handle, **k):
            self.events.append(("read_page", str(handle)))
            if str(handle) == OURS:
                return {"available": True, "url": "https://www.facebook.com/pages/?category=your_pages",
                        "title": "Facebook", "active_probable_domain": "facebook.com", "elements": []}
            return {"available": True, "url": "https://mail.google.com/", "title": "Gmail", "elements": []}

        def open_window(**kw):
            self.events.append(("open_work_window", kw.get("url", "")))
            if not opens:
                return {"ok": False, "reason": "window_did_not_open"}
            return {"ok": True, "handle": OURS, "new_count": new_count, "exe": EXE}

        monkeypatch.setattr(window_choice, "decide", decide)
        monkeypatch.setattr(rr, "_choose_window_for_new_task", choose)
        monkeypatch.setattr(rr, "_maximize_normal_window", maximize)
        monkeypatch.setattr(perception_hub, "observe", observe)
        monkeypatch.setattr(job_window, "open_window", open_window)
        monkeypatch.setattr(job_window, "close_window", lambda h, **k: self.events.append(("close", str(h))) or True)
        monkeypatch.setattr(window_identity, "read",
                            lambda h: window_identity.WindowIdentity(str(h), 11, 1000, EXE.lower()))
        monkeypatch.setattr(bridge, "tab_items_for_window",
                            lambda h: {"elements": [{"name": "Facebook", "selected": True, "tab_id": "t1"}]})
        monkeypatch.setattr(bridge, "address_bar_url",
                            lambda h: {"url": "https://www.facebook.com/pages/?category=your_pages"})
        monkeypatch.setattr(rr, "_bound_window_lost", lambda me, bound: (None, {"browser": "chrome"}))
        monkeypatch.setattr(work_window, "_LOAD_WAIT_S", 0.3)
        monkeypatch.setattr(work_window.time, "sleep", lambda s: None)
        monkeypatch.setattr(web_task_entry, "SETTLE_ATTEMPTS", 1)

        monkeypatch.setattr(router, "select_provider", lambda: (_Brain(), ""))
        monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)

        def fake_loop(provider, message, **k):
            self.loop_calls += 1
            preflight_gate.wait(k.get("conversation_id") or "", timeout=5)
            self.events.append(("model_loop", ""))
            return {"status": progress.DONE, "friendly_message": "好。", "steps": [],
                    "confirmation": None, "context_update": {}, "meta": {}}

        monkeypatch.setattr("app.agent.loop.run_tool_loop", fake_loop)

    def touched_owner(self) -> list:
        return [e for e in self.events if e[1] == OWNER or e[0] in ("window_choice", "choose_owner_window")]


@pytest.fixture(autouse=True)
def _clean():
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    turn_context.set_owner_text("")
    yield
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    turn_context.set_owner_text("")


def _turn(text: str = TASK) -> tuple[dict, str]:
    conv = f"work-window-first-{uuid.uuid4().hex[:8]}"
    env = router.handle_chat(text, conv) or {}
    preflight_gate.wait(conv, timeout=5)
    return env, conv


def test_with_the_owners_chrome_in_front_the_work_window_comes_first_and_the_owners_is_never_touched(monkeypatch):
    desk = Desk(monkeypatch)
    env, conv = _turn()
    kinds = [e[0] for e in desk.events]
    assert "open_work_window" in kinds, desk.events
    assert desk.touched_owner() == [], desk.events          # never chosen, read or maximized
    first_read = next(i for i, e in enumerate(desk.events) if e[0] == "read_page")
    assert kinds.index("open_work_window") < first_read
    assert all(e[1] == OURS for e in desk.events if e[0] in ("read_page", "maximize"))
    assert desk.loop_calls == 1
    bound = task_binding.get(conv)
    assert bound is not None and bound.identity.hwnd == OURS
    assert work_window.of(conv)["how"] == work_window.OPENED_BY_TASK


def test_when_the_work_window_cannot_be_opened_the_turn_stops_without_any_owner_window(monkeypatch):
    desk = Desk(monkeypatch, opens=False)
    env, conv = _turn()
    assert desk.touched_owner() == [], desk.events
    assert desk.loop_calls == 0                              # stopped before the model
    assert env.get("status") == progress.PARTIAL
    assert "web_preflight_open_failed:window_did_not_open" in str((env.get("meta") or {}).get("reason"))
    assert "新視窗" in env.get("friendly_message", "")
    assert task_binding.get(conv) is None


def test_a_window_that_cannot_be_shown_to_be_its_own_also_stops_safely(monkeypatch):
    desk = Desk(monkeypatch, new_count=2)                    # the browser restored windows of its own
    env, conv = _turn()
    assert desk.touched_owner() == [], desk.events
    assert ("close", OURS) not in desk.events                 # none of those windows is closed
    assert desk.loop_calls == 0 and env.get("status") == progress.PARTIAL
    assert "work_window_not_provable" in str((env.get("meta") or {}).get("reason"))


def test_after_the_preflight_the_task_works_only_in_its_own_window(monkeypatch):
    desk = Desk(monkeypatch)
    _env, conv = _turn()
    from app.agent import cancellation

    with cancellation.task_scope(conv):
        out = rr._ensure_normal_window()
    assert out["ok"] and out["handle"] == OURS
    assert desk.touched_owner() == []


# ── the rule itself, at the runtime ─────────────────────────────────────────────
def test_the_model_opening_the_site_gets_the_work_window_even_with_a_front_window(monkeypatch):
    desk = Desk(monkeypatch)
    turn_context.set_owner_text(TASK)
    out = rr._uia_direct("open_url", {"url": "https://www.facebook.com/pages/?category=your_pages"})
    assert out["success"] and out["opened_in"] == "work_window"
    assert desk.touched_owner() == []


def test_without_the_owners_words_the_ordinary_choice_stands(monkeypatch):
    desk = Desk(monkeypatch)
    turn_context.set_owner_text("我目前管理哪些粉絲專頁？")          # asks nothing to be opened
    assert rr.open_in_own_work_window("https://www.facebook.com/") is None
    assert ("open_work_window", "https://www.facebook.com/") not in desk.events


def test_a_media_route_keeps_its_own_tab_rule(monkeypatch):
    """A song goes into the YouTube tab already playing (owner, 2026-11-20); with a window
    to choose, that route is left as it was."""
    desk = Desk(monkeypatch)
    turn_context.set_owner_text("幫我打開 YouTube 播放音樂")
    assert rr.open_in_own_work_window("https://www.youtube.com/results?search_query=x",
                                      payload={"reuse_playing_on": "youtube"}) is None
    assert not any(e[0] == "open_work_window" for e in desk.events)


def test_looking_at_the_owners_own_tab_never_opens_one(monkeypatch):
    desk = Desk(monkeypatch)
    turn_context.set_owner_text(TASK)
    with rr.keep_window_as_is():
        assert rr.open_in_own_work_window("https://www.facebook.com/") is None
    assert not any(e[0] == "open_work_window" for e in desk.events)


def test_a_post_whose_page_opens_beside_the_turn_also_gets_the_work_window(monkeypatch):
    """A post's page opens on its own thread while the model thinks (preflight_gate); the
    owner's words live on the turn's thread and are handed over."""
    desk = Desk(monkeypatch)
    monkeypatch.setattr(router, "_opens_while_thinking", lambda message, u: True)
    _env, conv = _turn("幫我打開 Facebook，在我的粉專發一篇端午節快樂的貼文")
    assert ("open_work_window" in [e[0] for e in desk.events]), desk.events
    assert desk.touched_owner() == [], desk.events


def test_an_open_that_breaks_stops_the_turn_and_never_falls_back(monkeypatch):
    desk = Desk(monkeypatch)

    def broken(**kw):
        raise OSError("launch refused")

    monkeypatch.setattr(job_window, "open_window", broken)
    env, conv = _turn()
    assert desk.touched_owner() == [], desk.events
    assert desk.loop_calls == 0 and env.get("status") == progress.PARTIAL
    assert "web_preflight_open_failed:work_window_failed" in str((env.get("meta") or {}).get("reason"))
