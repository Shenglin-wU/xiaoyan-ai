"""Stay on the current user's OWN profile while learning style.

A scroll (PageDown) can't navigate away, so the reader just filters to the owner's
posts (an all-reshares screen there is the user's own reshare view, not drift). Only
a CLICK can leave the page, so the drift guard lives in the expander: a click that
lands on someone else's page is detected, navigated back, and its text discarded —
others' content is never learned. Generic (uses authored_by_user; no selectors)."""

from __future__ import annotations

from app.browser import profile_guard as pg
from app.tools import style


def _own(t):
    return {"text": t, "authored_by_user": True, "truncated": False, "expand": None}


def _other(t):
    return {"text": t, "authored_by_user": False, "truncated": False, "expand": None}


# ── drift signal (pure) ──────────────────────────────────────────────────────
def test_is_off_profile_signal():
    assert pg.is_off_profile([]) is False                                  # blank != drift
    assert pg.is_off_profile([_own("我的貼文"), _other("朋友的")]) is False  # own present
    assert pg.is_off_profile([_other("朋友A"), _other("朋友B")]) is True     # all others -> drifted
    assert pg.is_off_profile([{"text": "無旗標"}]) is False                  # missing flag = own
    assert [p["text"] for p in pg.own_posts([_own("A"), _other("B")])] == ["A"]


# ── reader: filters to the owner's posts; never recovers on a scroll-read ────
def test_reader_returns_only_owner_posts(monkeypatch):
    monkeypatch.setattr(style, "_capture_screen", lambda: "s.png")
    monkeypatch.setattr("app.browser.vision_text_reader.read_posts",
                        lambda *a, **k: {"available": True,
                                         "posts": [_own("我的原創 #房市"), _other("被tag朋友的貼文")]})
    items = style._screen_post_reader(10)()
    assert [i["text"] for i in items] == ["我的原創 #房市"]   # friend's excluded (d)


def test_reader_reshare_only_screen_is_not_drift(monkeypatch):
    # all-reshares reached by scrolling = the user's own reshare view -> just 0 own,
    # NOT a recover (that would wrongly re-navigate). Returns [] without side effects.
    monkeypatch.setattr(style, "_capture_screen", lambda: "s.png")
    monkeypatch.setattr("app.browser.vision_text_reader.read_posts",
                        lambda *a, **k: {"available": True, "posts": [_other("轉貼1"), _other("轉貼2")]})
    assert style._screen_post_reader(10)() == []


# ── expander: inline expand OK; a navigating click is recovered + discarded ──
def test_inline_expand_returns_full_text(monkeypatch):
    monkeypatch.setattr(style, "_capture_screen", lambda: "s.png")
    monkeypatch.setattr("app.browser.existing_browser_executor.click_at", lambda x, y: None)
    monkeypatch.setattr("app.browser.vision_text_reader.read_posts",
                        lambda *a, **k: {"available": True,
                                         "posts": [_own("我的長文，展開後的完整內容！")]})
    recovers = []
    expand = style._post_expander(on_drift=lambda: recovers.append(1))
    assert expand([800, 600]) == "我的長文，展開後的完整內容！"   # full text (b)
    assert recovers == []                                       # no drift, no recover


def test_expand_that_navigates_away_is_discarded_and_recovered(monkeypatch):
    monkeypatch.setattr(style, "_capture_screen", lambda: "s.png")
    monkeypatch.setattr("app.browser.existing_browser_executor.click_at", lambda x, y: None)
    monkeypatch.setattr("app.browser.vision_text_reader.read_posts",
                        lambda *a, **k: {"available": True, "posts": [_other("跳到別人頁的內容")]})
    recovers = []
    expand = style._post_expander(on_drift=lambda: recovers.append(1))
    assert expand([800, 600]) is None        # discarded — never returns others' text (c, d)
    assert recovers == [1]                   # navigated back to own profile


# ── recover closure marks drift + is bounded ────────────────────────────────
def test_recover_marks_drift_and_is_bounded(monkeypatch):
    calls = []
    monkeypatch.setattr("app.agent.executor.run_tool",
                        lambda name, args, **k: calls.append(name) or
                        type("R", (), {"success": True, "verified": True})())
    drift = {"detected": False, "recovers": 0}
    recover = style._recover_to_profile("facebook", drift, budget=2)
    assert recover() is True and recover() is True            # two recoveries allowed
    assert recover() is False                                 # third is over budget -> stop
    assert drift["detected"] is True and calls.count("browser_open_my_profile") == 2
