"""Opening the composer of the owner's OWN Page once, to look (2026-12-09, owner: 「允許開發文框看」).

In the owner's own tab: one press of the composer entry, a read of what opens, Esc. Nothing
typed, no file chosen, nothing inside the composer pressed, and never while the screen says
the owner is looking as a person. Offline: stand-in screens with the real Page's structure
and fictional names; no real browser, no AI."""

from __future__ import annotations

import contextlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from social_fixtures import ME, PAGE, REAL_PAGE_AS_PAGE, REAL_PAGE_AS_PERSON, REAL_PAGE_URL, b, obs  # noqa: E402

from app.browser import runtime_router as rr  # noqa: E402
from app.social import identity, observation, observation_record  # noqa: E402
from app.tools import results  # noqa: E402

COMPOSER = [{"role": "window", "name": "建立貼文", "bounds": [400, 100, 1100, 800]},
            {"role": "edit", "name": "在想些什麼？", "bounds": [420, 300, 1080, 500]},
            {"role": "text", "name": PAGE, "bounds": [480, 180, 700, 210]},
            {"role": "button", "name": "相片／影片", "bounds": [420, 600, 600, 640]},
            {"role": "button", "name": "發佈", "bounds": [420, 720, 1080, 770]},
            {"role": "button", "name": "關閉", "bounds": [1040, 110, 1090, 150]}]


def _grant(level="look_and_open_composer", acks=None, **kw):
    args = dict(platform="facebook", kind="page", destination_name=PAGE, url=REAL_PAGE_URL, identity=PAGE,
                minutes=10, level=level, account_kind=observation.PERSONAL, where=observation.OWNER_TAB,
                manager_account=ME,
                acknowledged=list(acks if acks is not None else observation.PERSONAL_PAGE_COMPOSER_ACKS))
    args.update(kw)
    return observation.grant(**args)


@pytest.fixture(autouse=True)
def _own_data(tmp_path, monkeypatch):
    monkeypatch.setattr(observation, "_dir", lambda: tmp_path)
    monkeypatch.setenv(observation.REAL_ENV, "1")
    monkeypatch.setattr(rr, "_window_we_work_in", lambda: {"window_handle": "77"})
    monkeypatch.setattr(identity, "remember_pages", lambda *a, **k: None)


# ── the consent ───────────────────────────────────────────────────────────────
def test_opening_the_composer_needs_its_own_acknowledgement():
    c = _grant()
    assert c["level"] == "look_and_open_composer" and "open_composer_once" in c["acknowledged"]
    assert observation.consent_problem(c) == ""
    assert "點擊任何按鈕" not in c["may_not"] and "按發文框裡的任何按鈕" in c["may_not"] and "打字" in c["may_not"]
    with pytest.raises(ValueError, match="還沒勾選"):
        _grant(acks=observation.PERSONAL_PAGE_ACKS)                 # the look-only boxes do not cover a click
    assert observation.consent_problem({**c, "acknowledged": list(observation.PERSONAL_PAGE_ACKS)})
    assert observation._steps_for(c) == observation.OWNER_TAB_COMPOSER_STEPS
    assert observation._steps_for(_grant(level="look", acks=observation.PERSONAL_PAGE_ACKS)) == ["check_tab", "look"]


def test_the_two_fixed_personal_pages_can_still_only_be_looked_at():
    with pytest.raises(ValueError, match="只看畫面"):
        observation.grant(platform="facebook", kind="profile", destination_name="x",
                          url="https://www.facebook.com/pages/creation/", identity=ME, level="look_and_open_composer",
                          acknowledged=list(observation.PERSONAL_PAGE_COMPOSER_ACKS), account_kind=observation.PERSONAL)
    fixed = observation.grant(platform="facebook", kind="profile", destination_name="x",
                              url="https://www.facebook.com/pages/creation/", identity=ME,
                              acknowledged=list(observation.PERSONAL_ACKS), account_kind=observation.PERSONAL)
    assert observation.consent_problem({**fixed, "level": "look_and_open_composer"})


# ── a run ────────────────────────────────────────────────────────────────────
class Screen:
    """The owner's tab: the Page; after the press of the composer entry, its composer; after Esc, the Page."""

    def __init__(self, page, composer=COMPOSER, opens=True, closes=True):
        self.page, self.composer, self.opens, self.closes = page, composer, opens, closes
        self.open = False
        self.tab_url = REAL_PAGE_URL
        self.calls: list[tuple[str, dict]] = []

    def elements(self):
        els = list(self.page) + (list(self.composer) if self.open else [])
        return [{**e, "ref": f"r{i}", "bounds": e.get("bounds") or [10, 10 + 30 * i, 300, 35 + 30 * i]}
                for i, e in enumerate(els)]

    def dispatch(self, tool, args):
        self.calls.append((tool, dict(args)))
        if tool == "browser_click" and self.opens:
            self.open = True
        if tool == "browser_press_key" and self.closes:
            self.open = False
        return results.ok("", {})


def _run(screen, consent=None, after_look=None):
    consent = consent or _grant()
    s = observation.start(consent["id"])
    looks = [0]

    @contextlib.contextmanager
    def window():
        yield {"ok": True, "handle": "77", "tab_id": "1.1"}

    def observe(guard, handle, c, evidence, step):
        guard("browser_snapshot", {})
        guard("browser_read_page", {})
        looks[0] += 1
        out = obs(REAL_PAGE_URL, screen.elements(), "x")
        if after_look:
            after_look(looks[0], screen)
        return out

    out = observation.run(s["id"], dispatch=screen.dispatch, window=window, observe=observe,
                          tab_now=lambda h: {"tab_id": "1.1", "url": screen.tab_url, "reason": ""})
    return out


def _acted(screen):
    return [(t, a) for t, a in screen.calls if t not in ("browser_snapshot", "browser_read_page")]


def test_one_press_of_the_composer_entry_a_read_and_escape():
    screen = Screen(REAL_PAGE_AS_PAGE)
    out = _run(screen)
    assert out["state"] == "finished", out["hold_reasons"]
    assert out["done"] == observation.OWNER_TAB_COMPOSER_STEPS
    acted = _acted(screen)
    assert [t for t, _ in acted] == ["browser_click", "browser_press_key"]
    entry = next(e for e in Screen(REAL_PAGE_AS_PAGE).elements() if e["name"] == "在想些什麼？")
    assert acted[0][1] == {"target_ref": entry["ref"]} and acted[1][1] == {"key": "Escape"}
    assert out["refused"] == [] and screen.open is False
    steps = [f["step"] for f in out["findings"]]
    assert steps == ["look", "look_composer", "look_after_close"]


def test_the_record_says_whether_the_opened_composer_names_who_posts():
    out = _run(Screen(REAL_PAGE_AS_PAGE))
    look = next(f for f in out["findings"] if f["step"] == "look_composer")
    win = look["evidence"]["windows_on_the_page"]
    assert len(win) == 1 and win[0]["role"] == "window" and win[0]["size"] == [700, 700]
    assert win[0]["names_inside"]["destination_whole"] == 1 and win[0]["names_inside"]["manager_whole"] == 0
    assert win[0]["controls_inside"]["button"] == 3 and win[0]["controls_inside"]["edit"] == 1
    assert look["publish_controls"] == ["發佈"]                      # identified - and never pressed
    parts = {c["part"]: c for c in look["evidence"]["controls"]}
    assert parts["publish_control"]["inside_a_dialog"] is True
    text = json.dumps(out["findings"], ensure_ascii=False)       # what was SEEN; the session's own title is the owner's entry
    assert PAGE not in text and ME not in text


def test_a_composer_that_names_the_person_is_closed_and_held():
    composer = [e for e in COMPOSER if e["name"] != PAGE] + [
        {"role": "button", "name": f"在想些什麼，{ME}？", "bounds": [430, 250, 900, 290]}]
    screen = Screen(REAL_PAGE_AS_PAGE, composer=composer)
    out = _run(screen)
    assert out["state"] == "held" and out["hold_reasons"] == ["wrong_account"]
    assert [t for t, _ in _acted(screen)] == ["browser_click", "browser_press_key"]     # opened by the look: closed by it
    assert out["composer_closed_on_hold"] is True and screen.open is False
    win = next(f for f in out["findings"] if f["step"] == "look_composer")["evidence"]["windows_on_the_page"][0]
    assert win["names_inside"]["manager_among_words"] == 1 and win["identity_phrases_inside"] == 1


def test_nothing_is_pressed_when_the_screen_is_the_person_view():
    screen = Screen(REAL_PAGE_AS_PERSON)
    out = _run(screen)
    assert out["state"] == "held" and out["hold_reasons"] == ["acting_as_person"]
    assert _acted(screen) == []


def test_a_press_that_opened_nothing_is_said_and_escape_is_pressed():
    screen = Screen(REAL_PAGE_AS_PAGE, opens=False)
    out = _run(screen)
    assert out["state"] == "held" and out["hold_reasons"] == ["composer_not_seen"]
    assert [t for t, _ in _acted(screen)] == ["browser_click", "browser_press_key"]


def test_a_composer_that_did_not_close_is_said():
    screen = Screen(REAL_PAGE_AS_PAGE, closes=False)
    out = _run(screen)
    assert out["state"] == "held" and out["hold_reasons"] == ["composer_did_not_close"]
    assert [t for t, _ in _acted(screen)].count("browser_press_key") == 1           # Esc once, never a second key


def test_a_wall_in_the_opened_window_is_left_alone():
    composer = [{"role": "window", "name": "", "bounds": [400, 100, 1100, 800]},
                {"role": "edit", "name": "密碼", "bounds": [420, 300, 1080, 340]},
                {"role": "button", "name": "登入", "bounds": [420, 400, 1080, 440]}]
    screen = Screen(REAL_PAGE_AS_PAGE, composer=composer)
    out = _run(screen)
    assert out["state"] == "held" and any(r.startswith("needs_owner") for r in out["hold_reasons"])
    assert [t for t, _ in _acted(screen)] == ["browser_click"]       # no key is pressed on a sign-in window
    assert "composer_closed_on_hold" not in out


def test_the_tab_changing_before_the_press_stops_it():
    screen = Screen(REAL_PAGE_AS_PAGE)

    def away(n, sc):
        if n == 1:
            sc.tab_url = "https://www.facebook.com/"                 # the owner moved on after the first look

    out = _run(screen, after_look=away)
    assert out["state"] == "held" and out["hold_reasons"] == ["not_the_approved_page"]
    assert _acted(screen) == []


def test_the_tab_changing_after_the_press_means_no_key_goes_anywhere():
    screen = Screen(REAL_PAGE_AS_PAGE)

    def away(n, sc):
        if n == 2:
            sc.tab_url = "https://mail.example/"                     # another tab in front while the composer is open

    out = _run(screen, after_look=away)
    assert out["state"] == "held" and out["hold_reasons"] == ["not_the_approved_page"]
    assert [t for t, _ in _acted(screen)] == ["browser_click"]       # Esc is never pressed into another tab


def test_only_the_entry_and_escape_are_allowed_by_the_guard():
    refused = []
    guard = observation.ReadOnlyGuard(lambda t, a: results.ok("", {}), host="facebook.com",
                                      level="look_and_open_composer", exact_url=REAL_PAGE_URL, may_open=False,
                                      before_read=lambda: "")
    guard.allow_probe("r5")
    guard("browser_click", {"target_ref": "r5"})
    for tool, args in (("browser_click", {"target_ref": "r5"}),        # the allowance is used up
                       ("browser_click", {"target_ref": "r9"}), ("browser_type", {"text": "x"}),
                       ("browser_press_key", {"key": "Enter"}), ("browser_upload_file", {"path": "x"}),
                       ("browser_commit_action", {}), ("browser_scroll", {}), ("browser_open_new_tab", {"url": REAL_PAGE_URL})):
        with pytest.raises(observation.ActionRefused):
            guard(tool, args)
        refused.append(tool)
    guard("browser_press_key", {"key": "Escape"})
    assert len(guard.refused) == len(refused)


def test_no_second_press_through_a_menu_for_a_personal_account():
    menu = [{"role": "menuitem", "name": "貼文", "bounds": [300, 300, 400, 330]},
            {"role": "menuitem", "name": "直播視訊", "bounds": [300, 340, 400, 370]}]
    screen = Screen(REAL_PAGE_AS_PAGE, composer=menu)
    out = _run(screen)
    assert out["state"] == "held" and out["hold_reasons"] == ["composer_menu_needs_second_click"]
    assert [t for t, _ in _acted(screen)] == ["browser_click", "browser_press_key"]     # one press only, then Esc


# ── the diagnostic look before a second fill (2026-12-10) ─────────────────────
HEADER = {"role": "window", "name": "建立貼文", "bounds": [400, 100, 1100, 160], "runtime_id": "D2"}


def _by_tree():
    """A stand-in for the read the accessibility tree gives: the composer window D1 holds its
    controls and a small header window D2 of the same title; the page behind it is in neither."""
    def observe(guard, handle, c, evidence, step, screen):
        guard("browser_snapshot", {})
        guard("browser_read_page", {})
        els = screen.elements()
        if screen.open:
            marked = els[:len(screen.page)]                    # the page behind: in no dialog
            for e in els[len(screen.page):]:
                if e.get("runtime_id") == "D2":
                    e = {**e, "dialogs": ["D1"]}
                elif e["name"] == "建立貼文" and e["role"] == "window":
                    e = {**e, "runtime_id": "D1"}
                else:
                    e = {**e, "dialogs": ["D1"]}
                marked.append(e)
            els = marked
        out = obs(REAL_PAGE_URL, els, "x")
        out["containment"] = "ancestry"
        return out
    return observe


def _run_by_tree(screen):
    consent = _grant()
    s = observation.start(consent["id"])

    @contextlib.contextmanager
    def window():
        yield {"ok": True, "handle": "77", "tab_id": "1.1"}

    look = _by_tree()
    return observation.run(s["id"], dispatch=screen.dispatch, window=window,
                           observe=lambda g, h, c, e, st: look(g, h, c, e, st, screen),
                           tab_now=lambda h: {"tab_id": "1.1", "url": screen.tab_url, "reason": ""})


def test_the_composer_look_runs_the_formal_page_check_and_still_only_reads_then_escapes():
    screen = Screen(REAL_PAGE_AS_PAGE, composer=[*COMPOSER, HEADER])
    out = _run_by_tree(screen)
    assert out["state"] == "finished", out["hold_reasons"]
    assert [t for t, _ in _acted(screen)] == ["browser_click", "browser_press_key"]
    look = next(f for f in out["findings"] if f["step"] == "look_composer")
    assert look["page_identity"]["status"] == "verified"
    assert look["page_identity"]["checks"]["author_line"] == "page"
    assert look["page_identity"]["checks"]["inside_the_composer_known_by"] == "ancestry"
    rows = look["evidence"]["windows_on_the_page"]
    assert {r["title_kind"] for r in rows} == {"composer_title"}
    outer = next(r for r in rows if r["size"] == [700, 700])
    header = next(r for r in rows if r["size"] == [700, 60])
    assert outer["inside_windows"] == [] and header["inside_windows"] == [outer["index"]]
    assert outer["names_inside"]["destination_whole"] == 1                 # the author line, counted - not named
    assert PAGE not in json.dumps(out["findings"], ensure_ascii=False)


def test_a_composer_whose_author_line_is_someone_else_is_closed_and_the_look_stops():
    composer = [e for e in COMPOSER if e["name"] != PAGE] + [
        {"role": "text", "name": "別人的名字", "bounds": [480, 180, 700, 210]}]
    screen = Screen(REAL_PAGE_AS_PAGE, composer=composer)
    out = _run_by_tree(screen)
    assert out["state"] == "held" and out["hold_reasons"][0] == "page_identity_mismatch"
    assert "composer_names_another" in out["hold_reasons"]
    assert [t for t, _ in _acted(screen)] == ["browser_click", "browser_press_key"]
    assert out["composer_closed_on_hold"] is True and screen.open is False
    assert "別人的名字" not in json.dumps(out["findings"], ensure_ascii=False)
