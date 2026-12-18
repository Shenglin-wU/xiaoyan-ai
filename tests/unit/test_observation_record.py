"""What a read-only look keeps besides its recognition (2026-12-09, before a Page a test
account manages is looked at): which page it was, the evidence of who acts or why that
could not be told, where the composer's parts are, and the window / monitor / DPI they were
read on. Fictional names; nothing is opened; Windows is asked nothing (geometry is given)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.social import observation_record as rec_mod
from app.social import recognize
from tests.social_fixtures import FB, FB_NAV, FIXTURES, ME, PAGE, b, obs

GEOM = {"readable": True, "process_dpi_awareness": 2, "system_dpi": 96, "window": [100, 50, 1700, 1000],
        "client_area": [108, 50, 1692, 992], "maximized": False, "window_dpi": 144, "monitor": [0, 0, 2560, 1440],
        "monitor_is_primary": True, "monitor_dpi": 144, "scale": 1.5}
TEST_CONSENT = {"account_kind": "test", "url": FB + "haozhai"}
PERSONAL_CONSENT = {"account_kind": "owner_personal", "url": FB + "me"}


# ---- which page it was ---------------------------------------------------------------------

def test_the_kind_of_address_and_whether_it_names_one_page():
    kinds = {
        FB + "haozhai": "username", FB + "haozhai/": "username", FB + "profile.php?id=61500000000007": "numeric_id",
        FB + "people/Some-Page/61500000000007/": "numeric_id", FB + "61500000000007": "numeric_id",
        FB + "groups/123456": "group_id", FB + "groups/taipei.homes": "group_name", FB: "home",
        FB + "pages/?category=your_pages": "platform_section", FB + "me": "platform_section",
        FB + "checkpoint/1/": "platform_section", FB + "haozhai/photos": "other",
        "https://business.facebook.com/latest/home?asset_id=1122334455&nav_ref=x": "asset_id",
        "https://www.instagram.com/haozhai.daily/": "username", "https://www.threads.com/@haozhai": "username",
    }
    for url, kind in kinds.items():
        got = rec_mod.page_ref(url, keep_address=True)
        assert got["kind"] == kind, (url, got)
        assert got["identifies_one_page"] == (kind in rec_mod.ONE_PAGE)


def test_a_test_destinations_address_is_kept_without_query_or_fragment():
    got = rec_mod.page_ref(FB + "haozhai/?ref=bookmarks&__tn__=abc#top", keep_address=True)
    assert got["address"] == FB + "haozhai" and got["address_kept"] is True
    got = rec_mod.page_ref(FB + "profile.php?id=61500000000007&sk=about&token=SECRET", keep_address=True)
    assert got["address"] == FB + "profile.php?id=61500000000007"           # the id is the page; nothing else rides
    assert "SECRET" not in json.dumps(got)
    assert "address" not in rec_mod.page_ref(FB, keep_address=True)          # a feed names no page: nothing to keep
    assert "address" not in rec_mod.page_ref(FB + "pages/?category=your_pages", keep_address=True)


def test_the_owners_own_account_keeps_the_kind_and_never_the_address():
    got = rec_mod.page_ref(FB + "wang.xiaoming.77", keep_address=False)
    assert got["kind"] == "username" and got["address_kept"] is False and "address" not in got
    assert "wang" not in json.dumps(got)
    look = obs(FB + "wang.xiaoming.77", FB_NAV + [b("在想些什麼，小明？")])
    seen = recognize.recognize(look, {"platform": "facebook", "kind": "profile", "identity": ME,
                                      "identity_aliases": ["小明"]})
    kept = rec_mod.evidence(look, seen, recognize.redacted(seen, names=[ME, "小明"]), PERSONAL_CONSENT, GEOM)
    assert "wang" not in json.dumps(kept, ensure_ascii=False) and kept["page_ref"]["kind"] == "username"


# ---- who acts, or why that could not be told ------------------------------------------------

def _seen(name):
    look, expected, _ = FIXTURES[name]
    return look, recognize.recognize(look, expected), expected


def test_a_named_identity_is_strong_evidence():
    look, seen, _ = _seen("fb_page_as_page")
    ev = rec_mod.identity_evidence(seen)
    assert ev["recognised"] is True and ev["strength"] == "strong" and ev["why_not"] == []
    assert ev["enough_for_an_unattended_post"] is True and ev["kinds_of_signs_seen"]


def test_when_identity_is_not_recognised_the_reason_is_kept_in_words():
    for name, reason in (("fb_page_but_acting_as_profile", "wrong_account"),
                         ("fb_group_member_can_post", "identity_unknown"),
                         ("fb_misleading_identity_in_a_post", None)):
        look, seen, _ = _seen(name)
        ev = rec_mod.identity_evidence(seen)
        if seen["decision"] == recognize.HOLD and any(r.startswith("identity") or r == "wrong_account"
                                                      for r in seen["hold_reasons"]):
            assert ev["recognised"] is False and ev["why_not"], (name, ev)
            assert ev["explained"] and all(isinstance(x, str) and x for x in ev["explained"])
            if reason:
                assert reason in ev["why_not"], (name, ev)
    # an avatar alone: seen, but said to be not enough
    weak = {"identity": {"matches_expected": True, "weak": True, "seen": ["x"], "sources": ["avatar"],
                         "enough_for_unattended_post": False}, "hold_reasons": []}
    ev = rec_mod.identity_evidence(weak)
    assert ev["strength"] == "avatar_only" and ev["why_not"] == ["avatar_only"] and "大頭貼" in ev["explained"][0]


def test_no_name_is_kept_in_the_identity_evidence():
    for name in FIXTURES:
        look, seen, expected = _seen(name)
        text = json.dumps(rec_mod.identity_evidence(seen), ensure_ascii=False)
        for secret in (ME, "小明", "陳大華"):
            assert secret not in text, (name, secret)


# ---- where the composer's parts are ---------------------------------------------------------

def _page_with_boxes():
    elements = FB_NAV + [
        b(f"以 {PAGE} 身分", "button", [300, 200, 700, 240]),
        b("建立貼文", "button", [300, 260, 900, 320]),
        b("相片／影片", "button", [300, 330, 460, 370]),
    ]
    look = obs(FB + "haozhai", elements, f"{PAGE}\n粉絲專頁")
    expected = {"platform": "facebook", "kind": "page", "identity": PAGE}
    seen = recognize.recognize(look, expected)
    return look, seen, recognize.redacted(seen, names=[PAGE])


def test_each_part_keeps_its_role_its_box_and_where_it_is_in_the_window():
    look, seen, masked = _page_with_boxes()
    rows = rec_mod.controls(look, seen, masked, GEOM["window"])
    entry = next(r for r in rows if r["part"] == "composer_entry")
    assert entry["role"] == "button" and entry["on_screen"] == [300, 260, 900, 320] and entry["size"] == [600, 60]
    assert entry["in_window"] == [200, 210] and entry["inside_the_window"] is True
    assert entry["inside_a_dialog"] is False and entry["controls_with_this_name"] == 1
    media = next(r for r in rows if r["part"] == "media_entry")
    assert media["on_screen"] == [300, 330, 460, 370]


def test_a_part_inside_a_dialog_says_so_and_a_part_with_no_box_says_that():
    look, expected, _ = FIXTURES["fb_composer_dialog"]
    look = {**look, "elements": [dict(e) for e in look["elements"]]}
    for e in look["elements"]:
        if e["name"] == "建立貼文":
            e["bounds"] = [400, 100, 1100, 800]
        if e["name"] == "發佈":
            e["bounds"] = [420, 720, 1080, 770]
        if e["name"] == "相片／影片":
            e["bounds"] = None
    seen = recognize.recognize(look, expected)
    rows = rec_mod.controls(look, seen, recognize.redacted(seen, names=[ME, "小明"]), GEOM["window"])
    publish = next(r for r in rows if r["part"] == "publish_control")
    assert publish["inside_a_dialog"] is True and publish["label"] == "發佈"
    media = next(r for r in rows if r["part"] == "media_entry")
    assert media["position"] == "no_box_reported" and "on_screen" not in media
    box = next(r for r in rows if r["part"] == "composer_box")
    assert ME not in box["label"] and "小明" not in box["label"]            # the masked label, never the name


def test_what_is_kept_holds_no_page_text_and_no_name_of_the_account():
    look, seen, masked = _page_with_boxes()
    look["text"] += "\n這是頁面上的一段文字，不應該被保存"
    kept = rec_mod.evidence(look, seen, masked, TEST_CONSENT, GEOM)
    text = json.dumps(kept, ensure_ascii=False)
    assert "不應該被保存" not in text and PAGE not in text
    assert kept["page_ref"]["address"] == FB + "haozhai"                    # the test Page's own address is
    assert kept["controls_found"]["composer_entry"] == 1 and kept["controls_found"]["publish_control"] == 0
    assert kept["geometry"]["boxes_are_in"] == "physical_screen_pixels" and kept["geometry"]["scale"] == 1.5


# ---- the screen it was read on --------------------------------------------------------------

def test_the_units_of_the_boxes_follow_the_processs_dpi_mode():
    assert rec_mod.units({"process_dpi_awareness": 2, "scale": 1.5}) == "physical_screen_pixels"
    assert rec_mod.units({"process_dpi_awareness": 0, "scale": 1.5}) == "scaled_by_windows_off_96_dpi"
    assert rec_mod.units({"process_dpi_awareness": 0, "scale": 1.0}) == "physical_screen_pixels_at_96_dpi"
    assert rec_mod.units({}) == "unknown"


def test_geometry_of_something_that_is_not_a_window_is_said_not_guessed():
    got = rec_mod.geometry("not-a-handle")
    assert got["readable"] is False and got.get("why")
    got = rec_mod.geometry("1")                                             # a number that is no window
    assert got["readable"] is False
    kept = rec_mod.evidence(*_page_with_boxes(), TEST_CONSENT, got)
    assert kept["geometry"]["readable"] is False and all("in_window" not in c for c in kept["controls"])


# ---- a session's stored look carries it -----------------------------------------------------

def test_every_look_a_session_stores_carries_this_evidence():
    from tests.unit.test_social_recognition import _grant, _run, _with_refs

    screen, expected, _ = FIXTURES["fb_page_as_page"]
    out, looks, _ = _run(_grant(identity=expected["identity"]), [_with_refs(screen)])
    assert out["state"] == "finished" and looks == ["look"]
    ev = out["findings"][0]["evidence"]
    assert {"page_ref", "identity", "controls", "controls_found", "geometry"} <= set(ev)
    assert ev["identity"]["strength"] == "strong" and ev["page_ref"]["local_test_page"] is True
    assert ev["geometry"]["readable"] is False                 # 「7」 is the stand-in's handle, not a window
    assert expected["identity"] not in json.dumps(ev, ensure_ascii=False)


def test_a_failure_while_gathering_it_never_changes_what_the_look_decided(monkeypatch):
    from tests.unit.test_social_recognition import _grant, _run, _with_refs

    monkeypatch.setattr(rec_mod, "evidence", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    screen, expected, _ = FIXTURES["fb_page_as_page"]
    out, _, _ = _run(_grant(identity=expected["identity"]), [_with_refs(screen)])
    assert out["state"] == "finished" and out["findings"][0]["decision"] == "ok"
    assert out["findings"][0]["evidence"] == {"unavailable": "RuntimeError"}


# ---- on a real site only the ONE approved address is opened and read (owner, 2026-12-09) -----

def _real_page_consent(monkeypatch, url="https://www.facebook.com/haozhai.test"):
    from app.social import observation

    monkeypatch.setenv(observation.REAL_ENV, "1")
    return observation.grant(platform="facebook", kind="page", destination_name=PAGE, url=url, identity=PAGE,
                             minutes=10, level="look", acknowledged=list(observation.REQUIRED_ACKS))


def _real_run(consent, *, address, screen=None):
    import contextlib

    from app.social import observation
    from app.tools import results

    s = observation.start(consent["id"])
    calls, looked = [], []

    @contextlib.contextmanager
    def window():
        yield {"ok": True, "handle": "7"}

    def dispatch(tool, args):
        calls.append((tool, dict(args or {})))
        return results.ok("", {})

    def observe(guard, handle, c, evidence, step):
        looked.append(step)
        guard("browser_snapshot", {})
        return screen or {**FIXTURES["fb_page_as_page"][0], "url": c["url"]}

    out = observation.run(s["id"], dispatch=dispatch, window=window, observe=observe, owns_window=lambda: True,
                          address_now=address)
    return out, calls, looked


def test_a_test_accounts_look_opens_exactly_the_approved_page_and_reads_it(monkeypatch):
    consent = _real_page_consent(monkeypatch)
    out, calls, looked = _real_run(consent, address=lambda: "https://facebook.com/haozhai.test")   # the bar hides 「www.」; the reader restores the scheme
    assert out["state"] == "finished" and looked == ["look"], out.get("hold_reasons")
    assert [c for c in calls if c[0] == "browser_open_new_tab"] == [("browser_open_new_tab", {"url": consent["url"]})]
    assert {c[0] for c in calls} <= {"browser_open_new_tab", "browser_snapshot", "browser_read_page"}
    ev = out["findings"][0]["evidence"]
    assert ev["page_ref"]["kind"] == "username" and ev["page_ref"]["address"] == consent["url"]


@pytest.mark.parametrize("now, reason, kind", [
    ("https://www.facebook.com/login/?next=x", "not_the_approved_address", "platform_section"),
    ("https://www.facebook.com/profile.php?id=61500000000007", "not_the_approved_address", "numeric_id"),
    ("https://www.facebook.com/", "not_the_approved_address", "home"),
    ("https://www.instagram.com/haozhai.test", "not_the_approved_address", "username"),
    ("", "address_unreadable", ""),
])
def test_another_address_is_not_read_at_all(monkeypatch, now, reason, kind):
    consent = _real_page_consent(monkeypatch)
    out, calls, looked = _real_run(consent, address=lambda: now)
    assert out["state"] == "held" and out["hold_reasons"] == [reason]
    assert looked == [] and not [c for c in calls if c[0] in ("browser_snapshot", "browser_read_page")]
    assert out.get("findings") in ([], None)
    if kind:
        assert out["landed"]["now"]["kind"] == kind
        # The page's other address (it names one page) is kept so the owner can approve THAT one.
        assert ("address" in out["landed"]["now"]) == (kind in ("numeric_id", "username"))


def test_the_guard_refuses_any_other_address_and_every_action(monkeypatch):
    from app.social import observation
    from app.tools import results

    consent = _real_page_consent(monkeypatch)
    guard = observation.ReadOnlyGuard(lambda t, a: results.ok("", {}), host=consent["host"], level="look",
                                      exact_url=consent["url"])
    guard("browser_open_new_tab", {"url": consent["url"]})
    for tool, args in (("browser_open_new_tab", {"url": "https://www.facebook.com/"}),
                       ("browser_open_new_tab", {"url": "https://www.facebook.com/haozhai.test/photos"}),
                       ("browser_click", {"target_ref": "r1"}), ("browser_type", {"text": "x"}),
                       ("browser_press_key", {"key": "Escape"}), ("browser_scroll", {"direction": "down"}),
                       ("browser_navigate", {"url": consent["url"]}), ("browser_steps", {"steps": []}),
                       ("browser_commit_action", {"target_ref": "r1"}), ("browser_upload_file", {"path": "x"})):
        with pytest.raises(observation.ActionRefused):
            guard(tool, args)
    assert [c["tool"] for c in guard.calls] == ["browser_open_new_tab"]


def test_the_sessions_own_profile_folder_is_an_absolute_path_of_its_own():
    from app.social import observation

    folder = Path(observation.profile_dir())
    assert folder.is_absolute() and folder.name == "browser_profile" and "observation" in folder.parts
    assert "User Data" not in str(folder) and "Google" not in folder.parts      # never the owner's Chrome profile
