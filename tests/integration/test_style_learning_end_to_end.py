"""End-to-end 'learn my posting style' flow over a CONTROLLABLE fake-screen sequence.

Unit tests prove each layer alone; this drives the WHOLE live path in one run —
capture → read → filter(own vs others) → scroll → see-more expand → drift-onto-
someone-else's-page → recover → produce — so a change in one layer that breaks
another (the recurring real-machine failure mode) is caught immediately.

The fake "world" is a tiny screen state machine; all real I/O (screenshot, vision
read, scroll, click, profile recover) is injected, so it's deterministic + offline.
"""

from __future__ import annotations

import pytest

from app.agent import style_profile
from app.tools import style


def _post(text, own=True, trunc=False, ref=None):
    return {"text": text, "authored_by_user": own, "truncated": trunc, "expand": ref}


EXPAND_POINT = [10, 20]   # a real see-more control
DRIFT_POINT = [99, 99]    # clicking this "navigates" onto someone else's page


class World:
    """Scroll advances through frames; an expand click opens either the full post or
    (for DRIFT_POINT) someone else's page; recover clears the drifted sub-view."""

    def __init__(self):
        self.frame = 0
        self.recovered = 0
        self.clicks = []
        self._sub = None  # one-shot view set by an expand click (expanded / drifted)
        self.frames = [
            [],                                                        # 0: loading skeleton (nothing readable yet)
            [_post("我熱愛投資理財，常常分享心得", trunc=True, ref=EXPAND_POINT),  # 1: own + reshare + image
             _post("朋友轉貼的貼文", own=False),
             _post("", own=True)],                                     #    image-only (no text)
            [_post("假日去爬山，紀錄一下", trunc=True, ref=DRIFT_POINT),  # 2: own truncated whose expand drifts
             _post("被tag的朋友貼文", own=False)],
            [_post("試做甜點成功！很開心")],                            # 3: own bottom
        ]

    def capture(self):
        return f"frame_{self.frame}.png"

    def read(self, path, **k):
        if self._sub is not None:
            posts, self._sub = self._sub, None
            return {"available": True, "posts": posts, "reason": "ok"}
        f = self.frames[min(self.frame, len(self.frames) - 1)]
        return {"available": True, "posts": f, "reason": "ok" if f else "no_posts_found"}

    def scroll(self, action="scroll", payload=None, **k):
        if self.frame < len(self.frames) - 1:
            self.frame += 1
            return {"success": True}
        return {"success": False}

    def click(self, x, y):
        self.clicks.append((x, y))
        if [x, y] == DRIFT_POINT:
            self._sub = [_post("陌生人甲的貼文", own=False), _post("陌生人乙的貼文", own=False)]
        else:
            self._sub = [_post("我熱愛投資理財，常常分享心得：長期持有、分散風險、紀律最重要。")]

    def recover(self, name, args, **k):
        # browser_open_my_profile: back to the user's own page; clear the bad sub-view
        self.recovered += 1
        self._sub = None
        return type("R", (), {"success": True, "verified": True})()


@pytest.fixture()
def world(monkeypatch):
    style_profile.clear_profile()
    w = World()
    monkeypatch.setattr(style, "_capture_screen", w.capture)
    monkeypatch.setattr("app.browser.vision_text_reader.read_posts", w.read)
    monkeypatch.setattr("app.browser.runtime_router.execute", w.scroll)
    monkeypatch.setattr("app.browser.existing_browser_executor.click_at", w.click)
    monkeypatch.setattr("app.agent.executor.run_tool", w.recover)
    # capture the EXACT post corpus that reaches style extraction
    learned = {}
    real = style_profile.extract_style
    monkeypatch.setattr(style.style_profile, "extract_style",
                        lambda posts: learned.__setitem__("posts", list(posts)) or real(posts))
    yield w, learned
    style_profile.clear_profile()


def test_full_flow_learns_only_own_posts_and_recovers_from_drift(world):
    w, learned = world
    r = style._learn_from_screen({"max_posts": 3, "platform": "facebook"})

    assert r.success, f"flow should produce a profile, got: {getattr(r, 'error_type', '')}"
    corpus = learned["posts"]

    # filter layer: NO one else's content, no empty/image item ever entered
    assert all("朋友" not in p and "陌生" not in p for p in corpus), corpus
    assert all(p.strip() for p in corpus)
    # see-more layer: the truncated own post was EXPANDED to its full text
    assert any("長期持有" in p for p in corpus), corpus
    # drift layer: the drift-expand was detected and recovered (back to own page)
    assert w.recovered >= 1
    assert tuple(DRIFT_POINT) in w.clicks            # we did click the drift point
    # produce layer: a real style profile from exactly the own posts
    assert r.data["profile"]["sample_count"] == len(corpus) >= 3


def _own(text, point=None):
    return {"text": text, "authored_by_user": True, "truncated": bool(point), "expand": point}


def _other(text):
    return {"text": text, "authored_by_user": False, "truncated": False, "expand": None}


class GeoWorld:
    """Drives _capture_screen geometry + read_posts results by call order, recording
    every absolute click. Lets a test pin the exact screen coords each expand clicks."""

    def __init__(self, geos, reads):
        self.geos, self.reads = geos, reads
        self.cap_i = self.read_i = 0
        self.clicks = []
        self.recovered = 0

    def capture(self):
        g = self.geos[min(self.cap_i, len(self.geos) - 1)]
        self.cap_i += 1
        style._LAST_CAPTURE.clear()
        style._LAST_CAPTURE.update(g)
        return f"cap{self.cap_i}.png"

    def read(self, path, **k):
        r = self.reads[min(self.read_i, len(self.reads) - 1)]
        self.read_i += 1
        return r

    def click(self, x, y):
        self.clicks.append((x, y))

    def recover(self, name, args, **k):
        self.recovered += 1
        return type("R", (), {"success": True, "verified": True})()


def _wire(monkeypatch, w, *, scroll_ok=True):
    style_profile.clear_profile()
    monkeypatch.setattr(style, "_capture_screen", w.capture)
    monkeypatch.setattr("app.browser.vision_text_reader.read_posts", w.read)
    monkeypatch.setattr("app.browser.existing_browser_executor.click_at", w.click)
    monkeypatch.setattr("app.browser.runtime_router.execute",
                        lambda *a, **k: {"success": scroll_ok})
    monkeypatch.setattr("app.agent.executor.run_tool", w.recover)


# ── IP-1: same-round multi-expand under a window-geometry change ─────────────
def test_ip1_each_expand_maps_with_its_own_frame_geometry(monkeypatch):
    A = {"origin": (1000, 500), "size": (800, 600), "image_size": (800, 600)}
    B = {"origin": (0, 0), "size": (800, 600), "image_size": (800, 600)}
    w = GeoWorld(
        geos=[A, A, B, B, B],          # probe=A, reader=A, then re-reads at B (window moved)
        reads=[
            {"available": True, "posts": [_own("摘要1", [10, 20]), _own("摘要2", [30, 40])]},  # probe
            {"available": True, "posts": [_own("摘要1", [10, 20]), _own("摘要2", [30, 40])]},  # reader (frame A)
            {"available": True, "posts": [_own("第一篇的完整內容寫得很長很長")]},              # item1 re-read
            {"available": True, "posts": [_own("第二篇的完整內容寫得很長很長")]},              # item2 re-read
        ])
    _wire(monkeypatch, w)
    style._learn_from_screen({"max_posts": 2, "platform": "facebook"})
    # both items were read in frame A (origin 1000,500); each must map with A even though
    # item1's re-read moved _LAST_CAPTURE to B before item2 is mapped.
    assert w.clicks == [(1010, 520), (1030, 540)], w.clicks


# ── IP-2: a drift+recover mid-round must void the round's remaining stale items ─
def test_ip2_after_drift_recover_no_stale_click(monkeypatch):
    O = {"origin": (0, 0), "size": (800, 600), "image_size": (800, 600)}
    w = GeoWorld(
        geos=[O, O, O, O, O],
        reads=[
            {"available": True, "posts": [_own("摘要A", [99, 99]), _own("摘要B", [30, 40])]},  # probe
            {"available": True, "posts": [_own("摘要A", [99, 99]), _own("摘要B", [30, 40])]},  # reader
            {"available": True, "posts": [_other("陌生人甲"), _other("陌生人乙")]},            # item1 click -> drifted page
            {"available": True, "posts": [_own("不該被讀到的後續")]},                          # item2 re-read (should NOT happen)
        ])
    _wire(monkeypatch, w, scroll_ok=False)  # single round
    style._learn_from_screen({"max_posts": 2, "platform": "facebook"})
    assert (99, 99) in w.clicks                 # item1 (the drift click) did happen
    assert (30, 40) not in w.clicks             # item2 must NOT be clicked on the recovered page
    assert w.recovered >= 1                      # drift was recovered


def test_change_that_lets_others_through_would_fail_this_test(world):
    # Guard-rail: if profile_guard/own-filter regressed, others' text would appear in
    # the corpus and the assertions above would fire. Here we assert the corpus is a
    # strict subset of the user's OWN scripted posts.
    w, learned = world
    style._learn_from_screen({"max_posts": 3, "platform": "facebook"})
    own_texts = {"我熱愛投資理財，常常分享心得：長期持有、分散風險、紀律最重要。",
                 "假日去爬山，紀錄一下", "試做甜點成功！很開心"}
    assert set(learned["posts"]).issubset(own_texts), learned["posts"]
