"""Two browser window modes + one-sentence switch (step 1).

Locks: the switch detector (用前台 -> foreground / 切背景 -> background, no false fire),
default = background, set/get round-trip, foreground_guard follows the mode, and the
router acks a one-sentence switch on both chat paths.
"""

from __future__ import annotations

import json

import pytest

from app.agent import router
from app.browser import foreground_guard as fg
from app.browser import window_mode as wm
from app.db import database


@pytest.fixture(autouse=True)
def _db():
    database.init_db()
    wm.set_mode(wm.BACKGROUND)
    yield
    wm.set_mode(wm.BACKGROUND)


@pytest.mark.parametrize("msg,expected", [
    ("用前台", wm.FOREGROUND), ("切到前台", wm.FOREGROUND), ("我要看著", wm.FOREGROUND),
    ("用前端操作", wm.FOREGROUND), ("開到前面", wm.FOREGROUND),
    ("切背景", wm.BACKGROUND), ("背景就好", wm.BACKGROUND), ("回背景", wm.BACKGROUND),
    ("不要搶焦點", wm.BACKGROUND),
    # habitual front-end / back-end phrasings the user actually uses (A1)
    ("換前端", wm.FOREGROUND), ("換到前端", wm.FOREGROUND), ("用前端", wm.FOREGROUND),
    ("切到前端", wm.FOREGROUND), ("前端頁面", wm.FOREGROUND), ("換前台", wm.FOREGROUND),
    ("幫我換到前端頁面", wm.FOREGROUND),
    ("換後端", wm.BACKGROUND), ("用後端", wm.BACKGROUND), ("回後端", wm.BACKGROUND),
    ("切到後端", wm.BACKGROUND), ("換後台", wm.BACKGROUND), ("後台模式", wm.BACKGROUND),
    ("回背景就好", wm.BACKGROUND),
])
def test_detect_command(msg, expected):
    assert wm.detect_command(msg) == expected


@pytest.mark.parametrize("msg", [
    "播周杰倫的稻香", "幫我讀這個網址", "列出桌面的檔案", "前台這個詞出現在句子裡但不是指令嗎",
])
def test_detect_command_none_for_non_switches(msg):
    # a bare task / incidental text must NOT flip the mode
    assert wm.detect_command(msg) is None


def test_default_mode_is_background():
    database.set_setting("browser_window_mode", None)   # unset
    assert wm.get_mode() == wm.BACKGROUND
    assert wm.is_background() is True


def test_set_get_roundtrip_and_normalisation():
    assert wm.set_mode(wm.FOREGROUND) == wm.FOREGROUND
    assert wm.get_mode() == wm.FOREGROUND and wm.is_background() is False
    assert wm.set_mode("garbage") == wm.BACKGROUND        # invalid -> safe default
    assert wm.is_background() is True


def test_foreground_guard_follows_mode(monkeypatch):
    monkeypatch.delenv("XIAOYAN_BROWSER_BACKGROUND", raising=False)
    wm.set_mode(wm.BACKGROUND)
    assert fg.background_enabled() is True                # background -> restore focus
    wm.set_mode(wm.FOREGROUND)
    assert fg.background_enabled() is False               # foreground -> keep window in front


def test_env_killswitch_overrides_mode(monkeypatch):
    monkeypatch.setenv("XIAOYAN_BROWSER_BACKGROUND", "0")
    wm.set_mode(wm.BACKGROUND)
    assert fg.background_enabled() is False               # env hard-off wins


# ── router: one-sentence switch is acked, mode persisted, both paths ─────────
def test_handle_chat_switches_to_foreground():
    res = router.handle_chat("用前台", "c_fg")
    assert res["meta"]["reason"] == "browser_window_mode" and res["meta"]["mode"] == "foreground"
    assert wm.get_mode() == wm.FOREGROUND
    assert "前端" in res["friendly_message"]
    # 前端 = 用使用者的正常瀏覽器 → runtime 切到 existing_uia（不只前景）
    from app.db import database
    assert database.get_setting("browser_runtime", "") == "existing_uia"


def test_handle_chat_switches_back_to_background():
    wm.set_mode(wm.FOREGROUND)
    res = router.handle_chat("切背景", "c_bg")
    assert res["meta"]["mode"] == "background"
    assert wm.get_mode() == wm.BACKGROUND


# ── 1b: apply a switch to an already-open browser immediately ───────────────
def test_apply_now_foreground_fronts_open_browser():
    calls = {"bring": 0}
    out = wm.apply_now(wm.FOREGROUND, browser_open=lambda: True,
                       bring_to_front=lambda: calls.__setitem__("bring", calls["bring"] + 1) or True)
    assert out is True and calls["bring"] == 1


def test_apply_now_foreground_does_not_launch_when_closed():
    calls = {"bring": 0}
    out = wm.apply_now(wm.FOREGROUND, browser_open=lambda: False,
                       bring_to_front=lambda: calls.__setitem__("bring", calls["bring"] + 1) or True)
    assert out is False and calls["bring"] == 0          # never launches on a bare 用前台


def test_apply_now_background_is_noop():
    calls = {"bring": 0}
    out = wm.apply_now(wm.BACKGROUND, browser_open=lambda: True,
                       bring_to_front=lambda: calls.__setitem__("bring", calls["bring"] + 1) or True)
    assert out is False and calls["bring"] == 0


def test_apply_now_swallows_errors():
    def _boom():
        raise RuntimeError("bring boom")
    assert wm.apply_now(wm.FOREGROUND, browser_open=lambda: True, bring_to_front=_boom) is False


def test_router_switch_calls_apply_now(monkeypatch):
    seen = {}
    monkeypatch.setattr(wm, "apply_now", lambda mode, **k: seen.update(mode=mode) or True)
    res = router.handle_chat("用前台", "c_apply")
    assert seen["mode"] == wm.FOREGROUND and res["meta"]["applied_now"] is True


def test_stream_path_switches_mode():
    wm.set_mode(wm.BACKGROUND)
    frames = list(router.handle_chat_stream("用前台", "c_s"))
    evs = [json.loads(f[6:].strip()) for f in frames if f.startswith("data: ")]
    res = next(e["result"] for e in evs if e.get("event") == "result")
    assert res["meta"]["reason"] == "browser_window_mode" and res["meta"]["mode"] == "foreground"
    assert wm.get_mode() == wm.FOREGROUND


def test_has_task_after_switch_distinguishes_bare_vs_task():
    # bare switches — including polite/filler-padded ones — have NO task signal
    for bare in ("用前台", "用前端，謝謝", "前台模式", "用前台一下", "麻煩用前台一下",
                 "可以用前台嗎", "能不能用前端", "請切到前端頁面"):
        assert wm.has_task_after_switch(bare) is False, bare
    # switch + a real task → True. Includes action verbs NOT in the explicit signal list
    # (按/截圖/填/上傳/複製/送出) — caught by the residue-after-filler check, never swallowed.
    for task in ("用前端幫我播放YouTube熱門音樂", "用前台播放音樂", "用前端幫我打開YouTube",
                 "用前端查天氣", "切背景下載檔案", "用前台按下一步", "用前端截圖", "用前台填表單",
                 "用前端上傳檔案", "用前台複製網址", "用前台送出表單"):
        assert wm.has_task_after_switch(task) is True, task


def test_switch_plus_task_sets_mode_but_does_not_swallow_task(monkeypatch):
    """「用前端幫我播放YouTube」 must SET foreground mode but NOT be intercepted as a bare
    switch — the resolver returns None so the loop runs the play task (使用者回報)."""
    seen = {}
    monkeypatch.setattr(wm, "apply_now", lambda mode, **k: seen.update(mode=mode) or True)
    res = router._resolve_window_mode_command("用前端幫我播放YouTube熱門音樂")
    assert res is None                        # not swallowed → the task proceeds to the loop
    assert seen["mode"] == wm.FOREGROUND       # but the mode WAS set
    assert wm.get_mode() == wm.FOREGROUND

    res2 = router._resolve_window_mode_command("用前台")   # bare switch still acked
    assert res2 is not None and res2["meta"]["reason"] == "browser_window_mode"
