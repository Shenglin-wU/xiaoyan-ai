"""M9-C: recognising real social platforms' screens, read-only, behind the owner's
checkpoint. Offline: the screens are fixtures (tests/social_fixtures.py) - no real page
is opened, no AI is called. Unknown states must HOLD, never guess or click."""

from __future__ import annotations

import contextlib
import inspect
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from social_fixtures import FIXTURES  # noqa: E402

from app.social import observation, recognize  # noqa: E402
from app.tools import results  # noqa: E402

ACKS = list(observation.REQUIRED_ACKS)


# ── recognition ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name", list(FIXTURES))
def test_each_screen_is_recognised_or_held_as_it_should_be(name):
    screen, expected, want = FIXTURES[name]
    r = recognize.recognize(screen, expected)
    assert r["decision"] == want["decision"], (name, r["hold_reasons"])
    if "reason" in want:
        assert any(h.startswith(want["reason"]) for h in r["hold_reasons"]), (name, r["hold_reasons"])
    if "platform" in want:
        assert r["platform"] == want["platform"]
    if "page_kind" in want:
        assert r["page_kind"] == want["page_kind"]
    if want.get("composer"):
        assert r["composer_entries"] or r["composer_box"]
    if want.get("media"):
        assert r["media_entries"]
    if "publish" in want:
        assert r["publish_controls"] == want["publish"]
    if "stage" in want:
        assert r["composer_stage"] == want["stage"]
    if "group" in want:
        assert r["group_posting"] == want["group"]
    if r["decision"] == "hold":
        assert r["next_safe_step"] == "hold_for_owner"


def test_the_feeds_share_and_like_buttons_are_never_composer_entries_or_publish_buttons():
    screen, expected, _ = FIXTURES["fb_misleading_ad_button"]
    r = recognize.recognize(screen, expected)
    assert "立即分享你的優惠" not in r["composer_entries"] and r["publish_controls"] == []
    assert not any(recognize._NEVER_PROBE_RE.search(n) for n in r["composer_entries"])


def test_a_mock_page_stands_in_only_for_the_platform_it_is_set_up_as():
    local = {"url": "http://127.0.0.1:5000/d/fb-page", "elements": [{"role": "button", "name": "在想些什麼？"}],
             "text": "目前身分：好宅日常（虛構粉專）"}
    r = recognize.recognize(local, {"platform": "facebook", "identity": "好宅日常（虛構粉專）"})
    assert r["decision"] == "ok" and r["platform_evidence"]["assumed_for_local_page"]
    # a real address is never taken for what it is expected to be
    real = {**local, "url": "https://www.instagram.com/"}
    assert recognize.recognize(real, {"platform": "facebook", "identity": "好宅日常（虛構粉專）"})["decision"] == "hold"


def test_the_recognizer_cannot_act():
    source = inspect.getsource(recognize)
    for forbidden in ("dispatch", "registry", "browser_click", "send_text", "mouse", "keyboard", "urllib.request",
                      "httpx"):
        assert forbidden not in source, forbidden


def test_what_is_stored_has_names_masked_and_no_page_text():
    screen, expected, _ = FIXTURES["fb_composer_dialog"]
    stored = recognize.redacted(recognize.recognize(screen, expected))
    flat = repr(stored)
    assert "小明" not in flat and "text" not in stored and "elements" not in stored
    assert stored["identity"]["seen"] == ["小＊"]


# ── the owner's checkpoint ───────────────────────────────────────────────────────
LOCAL = "http://127.0.0.1:9/d/fb-page"


def _grant(**kw):
    args = dict(platform="facebook", kind="page", destination_name="好宅日常（虛構粉專）", url=LOCAL,
                identity="好宅日常（虛構粉專）", minutes=10, level="look", acknowledged=ACKS)
    args.update(kw)
    return observation.grant(**args)


def test_only_the_owner_with_every_acknowledgement_can_allow_an_observation():
    with pytest.raises(ValueError):
        _grant(by="model")
    with pytest.raises(ValueError, match="還沒勾選"):
        _grant(acknowledged=ACKS[:-1])
    with pytest.raises(ValueError):
        _grant(url="https://www.instagram.com/")             # not this platform's address
    with pytest.raises(ValueError):
        _grant(level="post")
    assert _grant()["expires_at"] - _grant()["granted_at"] <= 10 * 60 + 1


def test_real_sites_are_refused_until_the_owner_switches_them_on(monkeypatch):
    c = _grant(url="https://www.facebook.com/haozhai")
    assert "還沒開放" in observation.consent_problem(c)
    with pytest.raises(PermissionError):
        observation.start(c["id"])
    monkeypatch.setenv(observation.REAL_ENV, "1")
    assert observation.consent_problem(c) == ""


def test_one_consent_is_one_session_and_expires():
    c = _grant()
    observation.start(c["id"])
    with pytest.raises(PermissionError, match="只能用一次"):
        observation.start(c["id"])
    late = observation.consent_problem(observation.get_consent(c["id"]), session_id="x",
                                       now=c["expires_at"] + 1)
    assert "過期" in late


# ── the read-only guard ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("tool,args", [
    ("browser_type", {"target_ref": "e1", "text": "x"}), ("browser_commit_action", {"target_ref": "p1"}),
    ("browser_upload_file", {"local_path": "a.jpg"}), ("browser_select_option", {"target_ref": "c1"}),
    ("browser_click", {"target_ref": "n1"}), ("browser_press_key", {"key": "Enter"}),
    ("browser_open_new_tab", {"url": "https://www.instagram.com/"}), ("browser_steps", {"steps": []}),
    ("desktop_type_text", {"text": "x"}), ("browser_navigate", {"url": LOCAL})])
def test_nothing_that_changes_anything_passes_the_guard(tool, args):
    g = observation.ReadOnlyGuard(lambda t, a: results.ok(""), host="127.0.0.1", level="look_and_open_composer")
    with pytest.raises(observation.ActionRefused):
        g(tool, args)
    assert g.calls == [] and g.refused


def test_the_guard_lets_through_reading_the_approved_page_and_one_composer_probe():
    g = observation.ReadOnlyGuard(lambda t, a: results.ok(""), host="127.0.0.1", level="look_and_open_composer")
    g("browser_open_new_tab", {"url": LOCAL})
    g("browser_snapshot", {})
    g("browser_read_page", {})
    g.allow_probe("n1")
    g("browser_click", {"target_ref": "n1"})
    with pytest.raises(observation.ActionRefused):
        g("browser_click", {"target_ref": "n1"})            # one click per allowance
    g("browser_press_key", {"key": "Escape"})
    look_only = observation.ReadOnlyGuard(lambda t, a: results.ok(""), host="127.0.0.1", level="look")
    with pytest.raises(observation.ActionRefused):
        look_only.allow_probe("n1")


# ── sessions on stand-in screens ─────────────────────────────────────────────────
def _with_refs(screen):
    return {**screen, "url": LOCAL,
            "elements": [{**e, "ref": f"r{i}"} for i, e in enumerate(screen["elements"])]}


def _run(consent, screens, *, owns=lambda: True, stop_after=None):
    s = observation.start(consent["id"])
    seen = iter(screens)
    looks = []

    @contextlib.contextmanager
    def window():
        yield {"ok": True, "handle": "7"}

    def observe(guard, handle, c, evidence, step):
        guard("browser_snapshot", {})
        guard("browser_read_page", {})
        looks.append(step)
        if stop_after == step:
            observation.stop(s["id"])
        return next(seen)

    out = observation.run(s["id"], dispatch=lambda t, a: results.ok("", {}), window=window, observe=observe,
                          owns_window=owns)
    return out, looks, (s, window, observe)


def test_a_look_session_reads_and_finishes_without_acting():
    screen, expected, _ = FIXTURES["fb_page_as_page"]
    out, looks, _ = _run(_grant(identity=expected["identity"]), [_with_refs(screen)])
    assert out["state"] == "finished" and looks == ["look"]
    assert set(out["calls"]) <= {"browser_open_new_tab", "browser_snapshot", "browser_read_page"}
    assert out["findings"][0]["decision"] == "ok"


def test_a_composer_probe_opens_the_entry_closes_it_and_checks_it_closed():
    feed, expected, _ = FIXTURES["fb_profile_feed"]
    composer, _, _ = FIXTURES["fb_composer_dialog"]
    c = _grant(kind="profile", identity="王小明", identity_aliases=["小明"], level="look_and_open_composer")
    out, looks, _ = _run(c, [_with_refs(feed), _with_refs(composer), _with_refs(feed)])
    assert out["state"] == "finished", out["hold_reasons"]
    assert looks == ["look", "look_composer", "look_after_close"]
    assert out["calls"].count("browser_click") == 1 and out["calls"].count("browser_press_key") == 1
    assert out["findings"][1]["page_kind"] == "composer"


def test_a_click_that_shows_no_composer_is_not_finished():
    """Instagram (2026-11-18): the click on 「新貼文」 showed no composer anything could read,
    and the session had been reported finished."""
    feed, _, _ = FIXTURES["fb_profile_feed"]
    c = _grant(kind="profile", identity="王小明", identity_aliases=["小明"], level="look_and_open_composer")
    out, looks, _ = _run(c, [_with_refs(feed), _with_refs(feed)])
    assert out["state"] == "held" and out["hold_reasons"] == ["composer_not_seen"]
    assert out["calls"].count("browser_click") == 1 and out["calls"].count("browser_press_key") == 1
    menu = {**feed, "elements": feed["elements"] + [{"role": "menuitem", "name": "貼文"},
                                                    {"role": "menuitem", "name": "直播"}]}
    # the menu's 「貼文」 is pressed once; when that still shows no composer, it holds
    out, _, _ = _run(_grant(kind="profile", identity="王小明", identity_aliases=["小明"],
                            level="look_and_open_composer"), [_with_refs(feed), _with_refs(menu), _with_refs(feed)])
    assert out["hold_reasons"] == ["composer_not_seen"]
    assert out["findings"][1]["menu_items"] == ["貼文", "直播"]
    assert out["calls"].count("browser_click") == 2


def test_a_create_menu_leads_to_the_composer_through_its_post_item_only():
    """Owner, 2026-11-18: 「可以多按『貼文』」 - Instagram's 「建立」 opens 貼文／直播視訊／廣告
    (links named twice), and the composer comes after 貼文."""
    url = LOCAL                                    # a local page stands in for Instagram
    feed = {"url": url, "title": "Instagram", "text": "首頁",
            "elements": [{"role": "link", "name": "首頁"}, {"role": "link", "name": "新貼文"},
                         {"role": "link", "name": "s.project的大頭貼照"}], "ocr_lines": [], "source": "uia"}
    menu = {**feed, "elements": feed["elements"] + [{"role": "link", "name": "貼文 貼文"},
                                                    {"role": "link", "name": "直播視訊 直播視訊"},
                                                    {"role": "link", "name": "廣告 廣告"}]}
    composer = {**feed, "text": "建立新貼文\n將相片和影片拖曳到這裡",
                "elements": feed["elements"] + [{"role": "button", "name": "從電腦選擇"}]}
    c = _grant(platform="instagram", kind="account", url=url, identity="s.project", level="look_and_open_composer")
    s = observation.start(c["id"])
    screens = iter([feed, menu, composer, feed])
    clicked = []

    @contextlib.contextmanager
    def window():
        yield {"ok": True, "handle": "7"}

    def observe(guard, handle, c_, evidence, step):
        guard("browser_snapshot", {})
        sc = next(screens)
        return {**sc, "elements": [{**e, "ref": f"r{i}"} for i, e in enumerate(sc["elements"])]}

    def dispatch(tool, args):
        if tool == "browser_click":
            clicked.append(args["target_ref"])
        return results.ok("", {})

    out = observation.run(s["id"], dispatch=dispatch, window=window, observe=observe, owns_window=lambda: True)
    assert out["state"] == "finished", out["hold_reasons"]
    assert clicked == ["r1", "r3"]                      # 新貼文, then the menu's 貼文 - never 直播 / 廣告
    after = [f for f in out["findings"] if f["step"] == "look_composer_after_menu"][0]
    assert after["composer_stage"] == "select_media" and after["page_kind"] == "composer"


def test_a_composer_that_covers_the_page_keeps_the_account_seen_before_the_click():
    """Instagram, 2026-11-18: 「建立新貼文」 covers the page and its avatar, and the look held
    on identity_unknown although the look before the click had confirmed the account."""
    before = {"identity": {"seen": ["s"], "matches_expected": True, "sources": ["avatar"]}}
    covered = {"identity": {"seen": [], "matches_expected": False}, "hold_reasons": ["identity_unknown"],
               "decision": "hold"}
    out = observation._carry_identity(covered, before)
    assert out["decision"] == "ok" and out["identity"]["carried_from_look_before_click"] is True
    # not when the account was not confirmed before, nor when anything else holds
    assert observation._carry_identity(covered, {"identity": {"matches_expected": False}})["decision"] == "hold"
    other = {**covered, "hold_reasons": ["identity_unknown", "unexpected_dialog"]}
    assert observation._carry_identity(other, before)["decision"] == "hold"


def test_the_guard_presses_only_the_menus_post_item_and_only_once():
    g = observation.ReadOnlyGuard(lambda t, a: results.ok(""), host="instagram.com", level="look_and_open_composer")
    for name in ("直播視訊 直播視訊", "廣告", "下一步", "分享"):
        with pytest.raises(observation.ActionRefused):
            g.allow_menu_choice("r9", name)
    g.allow_menu_choice("r3", "貼文 貼文")
    g("browser_click", {"target_ref": "r3"})
    with pytest.raises(observation.ActionRefused):
        g.allow_menu_choice("r3", "貼文")
    look = observation.ReadOnlyGuard(lambda t, a: results.ok(""), host="instagram.com", level="look")
    with pytest.raises(observation.ActionRefused):
        look.allow_menu_choice("r3", "貼文")


def test_a_composer_that_does_not_close_is_held_for_the_owner():
    feed, _, _ = FIXTURES["fb_profile_feed"]
    composer, _, _ = FIXTURES["fb_composer_dialog"]
    c = _grant(kind="profile", identity="王小明", identity_aliases=["小明"], level="look_and_open_composer")
    out, _, _ = _run(c, [_with_refs(feed), _with_refs(composer), _with_refs(composer)])
    assert out["state"] == "held" and out["hold_reasons"] == ["composer_did_not_close"]


@pytest.mark.parametrize("fixture,reason", [("fb_misleading_identity_in_a_post", "identity_conflict"),
                                            ("fb_login", "needs_owner"), ("fb_unknown_dialog", "unexpected_dialog"),
                                            ("fb_changed_interface", "interface_unrecognized")])
def test_an_unsure_screen_holds_before_any_click(fixture, reason):
    screen, expected, _ = FIXTURES[fixture]
    c = _grant(kind=expected.get("kind", "page"), identity=expected["identity"],
               identity_aliases=expected.get("identity_aliases"), level="look_and_open_composer")
    out, looks, _ = _run(c, [_with_refs(screen)])
    assert out["state"] == "held" and any(h.startswith(reason) for h in out["hold_reasons"])
    assert "browser_click" not in out["calls"] and looks == ["look"]


def test_a_window_that_is_not_ours_holds():
    screen, expected, _ = FIXTURES["fb_page_as_page"]
    out, looks, _ = _run(_grant(identity=expected["identity"]), [_with_refs(screen)], owns=lambda: False)
    assert out["state"] == "held" and out["hold_reasons"] == ["window_not_ours"] and looks == []


def test_stop_then_resume_goes_on_where_it_stopped_and_keeps_what_it_found():
    feed, _, _ = FIXTURES["fb_profile_feed"]
    composer, _, _ = FIXTURES["fb_composer_dialog"]
    c = _grant(kind="profile", identity="王小明", identity_aliases=["小明"], level="look_and_open_composer")
    out, looks, (s, window, _) = _run(c, [_with_refs(feed)], stop_after="look")
    assert out["state"] == "stopped" and out["done"] == ["open", "look"] and "browser_click" not in out["calls"]
    screens = iter([_with_refs(feed), _with_refs(composer), _with_refs(feed)])

    def observe(guard, handle, c_, evidence, step):
        guard("browser_snapshot", {})
        return next(screens)

    again = observation.resume(s["id"], dispatch=lambda t, a: results.ok("", {}), window=window, observe=observe,
                               owns_window=lambda: True)
    assert again["state"] == "finished" and again["calls"].count("browser_click") == 1
    assert len(again["findings"]) == 4                    # the first look is kept


def test_a_screenshot_with_no_ocr_holds(monkeypatch, tmp_path):
    from app.media import ocr

    pic = tmp_path / "s.png"
    pic.write_bytes(b"\x89PNG")
    monkeypatch.setattr(ocr, "read_lines", lambda p, timeout=90: None)
    assert observation.recognize_screenshot(str(pic))["hold_reasons"] == ["ocr_unavailable"]
