"""Step 3 (2026-12-13): fill, press 「繼續」 once, read the next page, press nothing more.
Offline: the stand-in owner's tab of the fill tests; no browser, no page, no AI."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from social_fixtures import PAGE  # noqa: E402
from test_page_composer_identity_and_fill import DRAFT, Screen, _grant, _run, composer  # noqa: E402

from app.browser import runtime_router as rr  # noqa: E402
from app.social import draft_continue, identity, observation, page_composer as pc  # noqa: E402
from app.tools import results  # noqa: E402


@pytest.fixture(autouse=True)
def _own_data(tmp_path, monkeypatch):
    monkeypatch.setattr(observation, "_dir", lambda: tmp_path)
    monkeypatch.setenv(observation.REAL_ENV, "1")
    monkeypatch.setattr(rr, "_window_we_work_in", lambda: {"window_handle": "77"})
    monkeypatch.setattr(identity, "remember_pages", lambda *a, **k: None)


def _composer_with(last="繼續", extra=()):
    comp = composer()
    for e in comp:
        if e.get("name") == "下一頁":
            e["name"] = last
    comp += [dict(e) for e in extra]
    for e in comp:
        e.setdefault("dialogs", ["D1"])
    return comp


def _second_page():
    """A next page of the composer: no text field, a button that sends, options, a way back."""
    return [{"role": "window", "name": "貼文設定", "bounds": [400, 100, 901, 529], "runtime_id": "D1", "dialogs": []},
            {"role": "button", "name": "返回", "bounds": [410, 110, 450, 150], "enabled": True, "dialogs": ["D1"]},
            {"role": "button", "name": "排程貼文", "bounds": [420, 300, 880, 340], "enabled": True, "dialogs": ["D1"]},
            {"role": "button", "name": "發佈", "bounds": [416, 470, 885, 510], "enabled": True, "dialogs": ["D1"]},
            {"role": "text", "name": PAGE, "bounds": [470, 180, 700, 205], "dialogs": ["D1"]}]


class ContinueScreen(Screen):
    """The press on the entry opens the composer; a second press (on 「繼續」) does `on_continue`."""

    def __init__(self, on_continue="second_page", last="繼續", extra=(), refuse=False, **kw):
        def enable(sc):
            for e in sc.comp:
                if e.get("name") == last:
                    e["enabled"] = True
        super().__init__(comp=_composer_with(last, extra), after_typing=enable, **kw)
        self.on_continue, self.refuse = on_continue, refuse

    def dispatch(self, tool, args):
        if tool == "browser_click" and self.open:
            self.calls.append((tool, dict(args)))
            if self.refuse:
                return results.fail("blocked_by_dialog", "擋住了", data={"reason": "blocked_by_dialog"})
            if self.on_continue == "second_page":
                self.comp = _second_page()
            elif self.on_continue == "posted":
                self.open = False
                self.page = list(self.page) + [{"role": "text", "name": DRAFT, "bounds": [300, 700, 900, 720]}]
            elif self.on_continue == "wall":
                self.comp = _second_page() + [{"role": "edit", "name": "密碼", "bounds": [420, 600, 880, 630]},
                                              {"role": "button", "name": "登入", "bounds": [420, 640, 880, 670]}]
            return results.ok("", {})
        return super().dispatch(tool, args)


def _grant_continue(**kw):
    return _grant(level="fill_and_continue", acks=observation.PERSONAL_PAGE_CONTINUE_ACKS, **kw)


def _clicks(screen):
    return [t for t, _ in screen.acted()]


# ── the press itself ─────────────────────────────────────────────────────────
def test_continue_is_pressed_once_and_the_next_page_is_read_and_nothing_more():
    screen = ContinueScreen()
    out = _run(screen, _grant_continue())
    assert out["state"] == "finished", out["hold_reasons"]
    assert out["done"] == observation.OWNER_TAB_CONTINUE_STEPS
    assert _clicks(screen) == ["browser_click", "browser_type", "browser_click"]   # entry, fill, 繼續 - no key, no 發佈
    found = [f for f in out["findings"] if f["step"] == "look_after_continue"][0]
    after = found["after_continue"]
    assert after["verdict"] == "second_page" and after["a_button_that_sends_is_shown"]
    labels = {b["label"]: b["kind"] for b in after["dialogs"][0]["buttons"]}
    assert labels["發佈"] == "submit" and after["dialogs"][0]["options"] == ["排程貼文"]
    assert out["left_on_screen"] == "the_next_page_is_open_not_published_nothing_more_was_pressed"
    assert out["continue"]["pressed_label"] == "繼續"


@pytest.mark.parametrize("last,extra,status", [
    ("發佈", (), "none"),                                                       # the composer sends at once: never pressed
    ("繼續", ({"role": "button", "name": "繼續", "bounds": [416, 420, 885, 460], "enabled": True},), "several"),
    ("立即發佈", (), "none"),
])
def test_continue_is_not_pressed_when_it_is_not_the_one_continue(last, extra, status):
    screen = ContinueScreen(last=last, extra=extra)
    out = _run(screen, _grant_continue())
    assert out["state"] == "held" and out["hold_reasons"] == ["continue_" + status]
    assert _clicks(screen) == ["browser_click", "browser_type"]
    assert out["left_on_screen"] == "the_draft_is_in_the_composer_continue_was_not_pressed"


def test_a_disabled_continue_is_not_pressed():
    screen = ContinueScreen()
    screen.after_typing = None                     # 繼續 stays greyed
    out = _run(screen, _grant_continue())
    assert out["hold_reasons"] == ["continue_disabled"] and _clicks(screen) == ["browser_click", "browser_type"]


def test_a_press_the_runtime_refuses_is_never_tried_again():
    screen = ContinueScreen(refuse=True)
    out = _run(screen, _grant_continue())
    assert out["state"] == "held" and out["hold_reasons"] == ["continue_refused"]
    assert _clicks(screen) == ["browser_click", "browser_type", "browser_click"]
    assert out["continue"]["refused_because"] == "blocked_by_dialog"


# ── what the press led to ────────────────────────────────────────────────────
@pytest.mark.parametrize("what,reason", [("posted", "after_continue_posted"), ("unchanged", "after_continue_unchanged")])
def test_a_post_that_went_out_or_a_press_with_no_effect_is_said_and_nothing_more_is_done(what, reason):
    screen = ContinueScreen(on_continue=what)
    out = _run(screen, _grant_continue())
    assert out["state"] == "held" and out["hold_reasons"] == [reason]
    assert _clicks(screen) == ["browser_click", "browser_type", "browser_click"]


def test_a_wall_after_continue_stops_there():
    screen = ContinueScreen(on_continue="wall")
    out = _run(screen, _grant_continue())
    assert out["state"] == "held" and any(r.startswith("needs_owner") for r in out["hold_reasons"])
    assert _clicks(screen) == ["browser_click", "browser_type", "browser_click"]


def test_a_fill_that_did_not_read_back_exactly_never_reaches_continue():
    screen = ContinueScreen(lands="search")
    out = _run(screen, _grant_continue())
    assert out["state"] == "held" and "continue" not in out["done"]
    assert _clicks(screen) == ["browser_click", "browser_type"]


def test_the_plain_fill_level_never_presses_continue():
    screen = ContinueScreen()
    out = _run(screen, _grant())
    assert out["state"] == "finished" and "continue" not in out["done"]
    assert _clicks(screen) == ["browser_click", "browser_type"]


# ── the guard ────────────────────────────────────────────────────────────────
def _guard(level="fill_and_continue"):
    calls = []
    g = draft_continue.ContinueGuard(lambda t, a: calls.append((t, a)) or results.ok("", {}), host="facebook.com",
                                 level=level, exact_url="", may_open=False)
    return g, calls


def test_the_guard_allows_continue_only_after_typing_once_and_by_its_exact_name():
    g, calls = _guard()
    with pytest.raises(observation.ActionRefused):
        g.allow_continue("r9", "繼續")                                   # nothing typed yet
    g.allow_fill("r5", DRAFT)
    g("browser_type", {"target_ref": "r5", "text": DRAFT})
    for bad in ("發佈", "立即發佈", "分享", "排程", "Post"):
        with pytest.raises(observation.ActionRefused):
            g.allow_continue("r9", bad)
    with pytest.raises(observation.ActionRefused):
        g("browser_click", {"target_ref": "r9"})                          # not allowed yet
    g.allow_continue("r9", "繼續")
    with pytest.raises(observation.ActionRefused):
        g("browser_click", {"target_ref": "r8"})                          # another button
    g("browser_click", {"target_ref": "r9"})
    for tool, args in (("browser_click", {"target_ref": "r9"}), ("browser_press_key", {"key": "Escape"}),
                       ("browser_press_key", {"key": "Enter"})):
        with pytest.raises(observation.ActionRefused):
            g(tool, args)                                                  # after the press: reading only
    with pytest.raises(observation.ActionRefused):
        g.allow_continue("r9", "繼續")                                    # once
    assert [t for t, _ in calls] == ["browser_type", "browser_click"]


def test_the_fill_level_guard_cannot_press_continue():
    g, _ = _guard(level="fill_draft")
    g.allow_fill("r5", DRAFT)
    g("browser_type", {"target_ref": "r5", "text": DRAFT})
    with pytest.raises(observation.ActionRefused):
        g.allow_continue("r9", "繼續")


# ── the consent ──────────────────────────────────────────────────────────────
def test_the_continue_level_needs_its_own_acknowledgement():
    with pytest.raises(ValueError, match="還沒勾選"):
        _grant(level="fill_and_continue", acks=observation.PERSONAL_PAGE_FILL_ACKS)
    c = _grant_continue()
    assert observation.consent_problem(c) == "" and c["draft_text"] == DRAFT
    assert observation._steps_for(c) == observation.OWNER_TAB_CONTINUE_STEPS
    assert observation.consent_problem({**c, "acknowledged": list(observation.PERSONAL_PAGE_FILL_ACKS)})


# ── the button finder ────────────────────────────────────────────────────────
def test_the_continue_button_must_be_inside_the_composer_by_the_tree():
    els = [{**e, "ref": f"r{i}"} for i, e in enumerate(_composer_with())]
    for e in els:
        if e.get("name") == "繼續":
            e["enabled"] = True
    assert pc.continue_target(els, "ancestry")["status"] == "found"
    assert pc.continue_target(els, "position")["status"] == "containment_not_read"
    outside = [e for e in els if e.get("name") != "繼續"] + [{"role": "button", "name": "繼續", "ref": "z",
                                                              "bounds": [0, 900, 50, 930], "dialogs": [], "enabled": True}]
    assert pc.continue_target(outside, "ancestry")["status"] == "none"


def test_the_continue_module_presses_nothing_but_the_one_continue():
    code = Path(draft_continue.__file__).read_text(encoding="utf-8").split(chr(34) * 3, 2)[2]
    for forbidden in ("browser_commit_action", "browser_upload_file", "browser_press_key", "browser_type", "Enter"):
        assert forbidden not in code, forbidden
    assert code.count('ctx.guard("browser_click"') == 1                   # the one press


def test_a_local_test_page_is_the_same_page_without_the_scheme_chrome_hides():
    from app.social import recognize

    want = {"address": "http://127.0.0.1:13553/d/fb-page"}
    assert recognize._on_own_address("127.0.0.1:13553/d/fb-page", want)
    assert recognize._on_own_address("http://127.0.0.1:13553/d/fb-page/", want)
    assert not recognize._on_own_address("127.0.0.1:13553/d/fb-profile", want)
    assert not recognize._on_own_address("127.0.0.1:9999/d/fb-page", want)
