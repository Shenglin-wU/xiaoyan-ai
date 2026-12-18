"""M9-D (2026-11-16): complex and changing social interfaces, offline. The stand-in screen
answers the same tool calls a real page would, with what the live mock site also does:
a page busier than a capped read keeps, an identity named inside a feed post, an account
known only by its avatar, a promo dialog over the composer, a create menu before the
composer, a control re-rendered between reading and pressing, the working window taken
away. Unknown states must stop; nothing is pressed blindly."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_visible_publisher as base  # noqa: E402

from app.browser import runtime_router  # noqa: E402
from app.social import recognize, visible_publisher as vp  # noqa: E402
from app.tools import results  # noqa: E402

DEST, POST, PAGE, PROFILE = base.DEST, base.POST, base.PAGE, base.PROFILE
IG = "haozhai.daily（虛構）"
IG_DEST = {"platform": "instagram", "kind": "account", "name": IG, "entry_url": base.URL}


class Complex(base.Screen):
    def __init__(self, *, busy=False, conflict=False, avatar=None, promo=False, create_menu=False,
                 stale_once=False, cap=None, **kw):
        super().__init__(**kw)
        self.busy, self.conflict, self.avatar, self.promo = busy, conflict, avatar, promo
        self.create_menu, self.cmenu, self.stale_once, self.cap = create_menu, False, stale_once, cap
        self.gen = 0                                    # bumps when the page re-renders

    def full(self):
        els = []
        if self.busy:
            els += [{"ref": f"k{i}", "role": "button", "name": f"捷徑 {i}", "bounds": [0, 0, 5, 5]} for i in range(40)]
        if self.avatar:
            els.append({"ref": "av", "role": "link", "name": f"{self.avatar}的大頭貼照", "bounds": [0, 0, 5, 5]})
        if self.cmenu:
            els += [{"ref": "cm0", "role": "menuitem", "name": "貼文", "bounds": [0, 0, 5, 5]},
                    {"ref": "cm1", "role": "menuitem", "name": "限時動態", "bounds": [0, 0, 5, 5]}]
        own = super()._elements()
        if self.gen:
            own = [{**e, "ref": f"{e['ref']}_{self.gen}"} for e in own]
        els += own
        if self.promo and self.stage >= 1:
            els += [{"ref": "pr", "role": "dialog", "name": "試用新的專業模式", "bounds": [120, 120, 680, 400]},
                    {"ref": "pr1", "role": "button", "name": "開始使用", "bounds": [130, 300, 200, 330]},
                    {"ref": "pr2", "role": "button", "name": "稍後再說", "bounds": [210, 300, 290, 330]}]
        return els

    def _elements(self):
        els = self.full()
        return els[: self.cap] if self.cap else els     # what a capped read keeps

    def _page(self):
        text = super()._page()
        if self.avatar:                                 # an account shown only by its avatar
            text = "\n".join(line for line in text.splitlines() if "身分" not in line)
        if self.conflict:
            text += "\n陳大華（虛構）\n分享一則教學：怎麼以「另一個粉專（虛構）」身分發佈貼文"
        if self.promo and self.stage >= 1:
            text += "\n試用新的專業模式\n解鎖更多工具。"
        return text

    def dispatch(self, name, args=None):
        args = dict(args or {})
        if name == "browser_find_primary_commit_action" and self.cap:
            # the real finder reads the whole page too (uia_commit._elements, M9-D)
            cap, self.cap = self.cap, None
            try:
                return self.dispatch(name, args)
            finally:
                self.cap = cap
        ref = str(args.get("target_ref") or "")
        if self.gen and ref.endswith(f"_{self.gen}"):
            args["target_ref"] = ref.rsplit("_", 1)[0]
        elif self.gen and name in ("browser_click", "browser_type") and ref and not ref.startswith(("k", "cm", "pr", "av")):
            self.calls.append(name)
            return results.fail("stale_element_ref", "這個元素已經不在畫面上了")
        if name == "browser_click" and ref == "n1" and self.create_menu:
            self.calls.append(name)
            self.cmenu = True
            return results.ok("clicked", {}, verified=True)
        if name == "browser_click" and ref == "cm0":
            self.calls.append(name)
            self.cmenu, self.stage = False, 1
            return results.ok("clicked", {}, verified=True)
        if name in ("browser_click", "browser_type") and self.stale_once and not self.gen and self.stage >= 1 and ref != "n1":
            # the page re-rendered between the read and the press: every ref moved on
            self.calls.append(name)
            self.gen = 1
            return results.fail("stale_element_ref", "這個元素已經不在畫面上了")
        return super().dispatch(name, args)


@pytest.fixture()
def screen(monkeypatch):
    holder = {}
    from app.tools import registry

    monkeypatch.setattr(registry, "dispatch", lambda name, args=None: holder["s"].dispatch(name, args))
    monkeypatch.setattr(runtime_router, "page_controls", lambda: holder["s"].full())
    monkeypatch.setattr(vp, "_wait_for_file_dialog", lambda timeout_s=6.0: {"title": "開啟", "class_name": "#32770"}
                        if holder["s"].file_dialog else None)
    monkeypatch.setattr(vp, "_close_leftover_file_dialog", lambda: None)
    monkeypatch.setattr(vp.time, "sleep", lambda s_: None)
    monkeypatch.setattr(vp, "_read_screen_pixels", lambda picture, words: {"ran": False})

    def use(s):
        holder["s"] = s
        return s

    return use


def _media(tmp_path):
    p = tmp_path / "光線.jpg"
    p.write_bytes(b"\xff\xd8\xff" + b"0" * 64)
    return str(p)


# ── 1. the whole page, not the capped read ───────────────────────────────────────
def test_a_busy_page_is_read_whole_and_the_composer_is_found(screen):
    s = screen(Complex(busy=True, cap=20))
    assert not any(e["name"] == "在想些什麼？" for e in s._elements())     # cut off by the cap
    out = vp.publish(destination=DEST, text=POST)
    assert out["status"] == vp.PUBLISHED and s.posts == [POST], out["message"]


# ── 2. identity: never guess ─────────────────────────────────────────────────────
def test_an_identity_named_in_a_feed_post_stops_without_switching(screen):
    s = screen(Complex(conflict=True, identity=PAGE))
    out = vp.publish(destination=DEST, text=POST)
    assert out["status"] == vp.BLOCKED and out["stage"] == "identity" and "兩個" in out["message"]
    assert "browser_click" not in s.calls and s.posts == []


def test_an_account_shown_only_by_its_avatar(screen, tmp_path):
    # Since the M9-D follow-up (owner 2026-11-17) an avatar alone is not enough for a post
    # nobody watches: it waits for the owner (test_m9d_identity_and_obstructions.py); with
    # the owner's recent confirmation it goes.
    s = screen(Complex(flow="instagram", identity=IG, avatar=IG))
    out = vp.publish(destination=IG_DEST, text=POST, media=[_media(tmp_path)], identity_confirmed=True)
    assert out["status"] == vp.PUBLISHED and s.posts == [POST]
    other = screen(Complex(flow="instagram", identity="someone.else（虛構）", avatar="someone.else（虛構）"))
    out = vp.publish(destination=IG_DEST, text=POST, media=[_media(tmp_path)])
    # Another account's avatar alone: nothing says who is signed in, so it stops (avatars only
    # confirm, owner 2026-11-18) - never a guess, nothing typed or attached.
    assert out["status"] == vp.BLOCKED and out["stage"] == "identity"
    assert "browser_upload_file" not in other.calls and "browser_type" not in other.calls


def test_aliases_the_owner_gave_count_as_the_same_account(screen):
    s = screen(Complex(identity="小明"))
    out = vp.publish(destination={**DEST, "kind": "profile", "name": PROFILE, "identity_aliases": ["小明"]}, text=POST)
    assert out["status"] == vp.PUBLISHED and s.posts == [POST]


# ── 3. multi-step: menus, dialogs ────────────────────────────────────────────────
def test_a_create_menu_before_the_composer_is_walked_through(screen, tmp_path):
    s = screen(Complex(flow="instagram", identity=IG, create_menu=True))
    out = vp.publish(destination=IG_DEST, text=POST, media=[_media(tmp_path)])
    assert out["status"] == vp.PUBLISHED, out["message"]
    decided = [x["action"] for x in out["steps"] if x.get("step") == "decide"]
    assert decided[:2] == ["open_entry", "choose_menu"]


def test_an_unexpected_dialog_over_the_composer_stops_everything(screen):
    s = screen(Complex(promo=True, identity=PAGE))
    out = vp.publish(destination=DEST, text=POST)
    assert out["status"] == vp.BLOCKED and out["stage"] == "dialog" and "試用新的專業模式" in out["message"]
    assert "browser_commit_action" not in s.calls and s.posts == []
    assert not any(c == "browser_click" for c in s.calls[s.calls.index("browser_click") + 1:])  # only the entry


# ── 4. controls that move ────────────────────────────────────────────────────────
def test_a_control_re_rendered_between_reading_and_pressing_is_found_again_by_name(screen):
    s = screen(Complex(stale_once=True, identity=PAGE))
    out = vp.publish(destination=DEST, text=POST)
    assert out["status"] == vp.PUBLISHED, out["message"]
    assert any(x.get("step") == "found_again" for x in out["steps"])
    assert s.calls.count("browser_commit_action") == 1


def test_a_control_that_cannot_be_found_again_uniquely_stops(screen, monkeypatch):
    s = screen(Complex(stale_once=True, identity=PAGE))
    real_full = s.full
    monkeypatch.setattr(s, "full", lambda: real_full() + [{"ref": "dup", "role": "edit", "name": "在想些什麼？",
                                                             "bounds": [0, 0, 5, 5]}])
    out = vp.publish(destination=DEST, text=POST)
    assert out["status"] == vp.BLOCKED and s.posts == []


# ── 5. the window must stay ours ─────────────────────────────────────────────────
def test_the_working_window_taken_away_mid_way_stops_before_the_press(screen, monkeypatch):
    s = screen(Complex(identity=PAGE))
    monkeypatch.setattr(vp._Run, "_alive", lambda self: True)
    taken = {"after": False}
    monkeypatch.setattr(runtime_router, "_window_we_work_in",
                        lambda: {"window_handle": "999" if taken["after"] else "7"})
    out = vp.publish(destination=DEST, text=POST, window="7",
                     after_typed=lambda: taken.update(after=True))
    assert out["status"] == vp.WINDOW_LOST and "browser_commit_action" not in s.calls
    assert s.calls[-1] == "browser_type"                 # nothing at all after it was taken


# ── the recognizer's identity rule, shared ───────────────────────────────────────
def test_the_publisher_and_the_recognizer_share_one_identity_rule():
    els = [{"role": "button", "name": "在想些什麼，小明？"}]
    assert recognize.identity_status(els, "", "王小明", ["小明"])["status"] == "ok"
    assert recognize.identity_status(els, "以「別人」身分發佈", "王小明", ["小明"])["status"] == "conflict"
    assert recognize.identity_status([], "目前身分：別人", "王小明", ["小明"])["status"] == "mismatch"
    # Other people's avatars only fail to confirm; they never say another account is signed in.
    assert recognize.identity_status([{"role": "link", "name": "x的大頭貼照"}], "", "y", [])["status"] == "unknown"
    assert recognize.identity_status([], "", "y", [])["status"] == "unknown"


def test_the_shared_publish_button_finder_reads_past_the_cap(monkeypatch):
    from app.browser import uia_commit

    capped = {"source": "uia", "groups": {"primary_actions": [{"ref": f"k{i}", "role": "button", "name": f"捷徑 {i}"}
                                                              for i in range(20)]}}
    monkeypatch.setattr(runtime_router, "page_controls",
                        lambda: [{"ref": "p9", "role": "button", "name": "發佈", "bounds": [1, 1, 9, 9]}])
    assert any(e["ref"] == "p9" for e in uia_commit._elements(capped))
