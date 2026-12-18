"""What a read-only look of a Page keeps about the PERSON account and the PAGE (2026-12-09):
which of the two the screen names as who acts, what only a manager would be shown, and where
the composer entry sits in the page (UI Automation kinds upwards, covered or not).

Fictional names; nothing is opened; the hit test is a stand-in (no real window is asked).
None of this has been seen on a real managed Page: the signs are candidates."""

from __future__ import annotations

import json

import pytest

from app.social import observation, observation_record as rec_mod
from app.social import recognize
from tests.social_fixtures import FB, FB_FEED_POST, FB_NAV, ME, PAGE, b, obs

GEOM = {"readable": True, "process_dpi_awareness": 2, "system_dpi": 96, "window": [100, 50, 1700, 1000],
        "client_area": [108, 50, 1692, 992], "maximized": False, "window_dpi": 96, "monitor": [0, 0, 1920, 1080],
        "monitor_is_primary": True, "monitor_dpi": 96, "scale": 1.0}
CONSENT = {"account_kind": "test", "platform": "facebook", "kind": "page", "url": FB + "haozhai",
           "destination_name": PAGE, "identity": PAGE, "identity_aliases": [], "manager_account": ME}
EXPECTED = {"platform": "facebook", "kind": "page", "identity": PAGE}


def _look(elements, text=""):
    return obs(FB + "haozhai", FB_NAV + elements, text or f"{PAGE}\n粉絲專頁")


# ---- the person account and the Page are told apart -----------------------------------------

def test_the_page_named_as_who_posts():
    look = _look([b(f"以 {PAGE} 身分"), b(f"在想些什麼，{PAGE}？"), b("相片／影片")])
    acts = rec_mod.who_acts(look, CONSENT)
    assert acts["acting_as"] == "the_page" and acts["by_use"]["post"] == ["the_page"]
    assert acts["person_account_given"] is True and acts["destination_kind"] == "page"


def test_the_person_account_named_on_the_page_is_not_the_page():
    look = _look([b(f"在想些什麼，{ME}？"), b(f"切換為 {PAGE}")])
    acts = rec_mod.who_acts(look, CONSENT)
    assert acts["acting_as"] == "the_person_account"
    assert acts["switch_controls"] == 1
    assert "個人" in acts["explained"][0]


def test_post_as_the_page_and_comment_as_the_person_are_kept_per_use():
    look = _look([b(f"在想些什麼，{PAGE}？"), b(f"以{ME}的身分留言", "edit")])
    acts = rec_mod.who_acts(look, CONSENT)
    assert acts["acting_as"] == "both_named"
    assert acts["by_use"] == {"comment": ["the_person_account"], "post": ["the_page"]}


def test_a_name_that_is_neither_is_another_name_and_nothing_said_is_said():
    acts = rec_mod.who_acts(_look([b("在想些什麼，陳大華？")]), CONSENT)
    assert acts["acting_as"] == "another_name"
    acts = rec_mod.who_acts(_look([b("在想些什麼？")] + FB_FEED_POST), CONSENT)
    assert acts["acting_as"] == "not_said" and acts["composer_entries_naming_nobody"] == 1
    assert acts["avatars"] == {"another_name": 1}                  # a feed author's picture: counted, never an identity
    assert any("大頭貼" in line for line in acts["explained"])


def test_without_the_manager_account_a_person_cannot_be_told_from_a_stranger():
    consent = {**CONSENT, "manager_account": ""}
    acts = rec_mod.who_acts(_look([b(f"在想些什麼，{ME}？")]), consent)
    assert acts["acting_as"] == "another_name" and acts["person_account_given"] is False
    assert any("管理" in line for line in acts["explained"])


def test_a_switch_offer_is_not_who_acts_now():
    # 「切換為…身分」 offers the Page; it does not say the Page acts now.
    look = _look([b(f"切換並以 {PAGE} 身分發佈")])
    acts = rec_mod.who_acts(look, CONSENT)
    assert acts["signs"] and all(s["offers_switch"] for s in acts["signs"])
    assert acts["acting_as"] == "not_said"


def test_a_personal_profile_is_the_person():
    consent = {"account_kind": "test", "kind": "profile", "identity": ME, "identity_aliases": ["小明"],
               "destination_name": "", "manager_account": ""}
    acts = rec_mod.who_acts(obs(FB, FB_NAV + [b("在想些什麼，小明？")]), consent)
    assert acts["acting_as"] == "the_person_account" and len(acts["explained"]) == 1


# ---- what a manager is shown, and what a visitor is ------------------------------------------

def test_manager_signs_and_the_strongest_evidence():
    look = _look([b(f"在想些什麼，{PAGE}？"), b("專業主控板", "link"), b("洞察報告", "link"), b("推廣"),
                  b("管理粉絲專頁", "link")])
    seen = recognize.recognize(look, EXPECTED)
    m = rec_mod.management(look, seen, rec_mod.who_acts(look, CONSENT))
    assert m["view"] == "manager_signs_only" and m["strongest"] == "composer_names_the_page"
    assert m["manager_signs"] == {"insights": 1, "manage_page": 1, "professional_dashboard": 1, "promote": 1}
    assert m["is_proof_of_management"] is False and "not yet seen" in m["basis"]


def test_a_visitor_sees_follow_and_message_and_no_composer():
    look = _look([b("追蹤"), b("發送訊息"), b("讚")] + FB_FEED_POST)
    seen = recognize.recognize(look, EXPECTED)
    m = rec_mod.management(look, seen, rec_mod.who_acts(look, CONSENT))
    assert m["view"] == "visitor_signs_only" and m["strongest"] == "none"
    assert m["visitor_signs"]["follow"] == 1 and m["visitor_signs"]["message_the_page"] == 1
    assert m["composer_entry_on_the_page"] is False


def test_long_names_and_text_are_not_signs():
    look = _look([b("管理粉絲專頁的十個技巧，看完這篇你就懂了，立刻分享給朋友", "link"), b("洞察報告", "text")])
    m = rec_mod.management(look, recognize.recognize(look, EXPECTED), None)
    assert m["manager_signs"] == {} and m["view"] == "no_signs"


# ---- where a control sits in the page --------------------------------------------------------

ENTRY_BOX = [300, 260, 900, 320]


def _page():
    look = _look([b(f"以 {PAGE} 身分", "button", [300, 200, 700, 240]), b("建立貼文", "button", ENTRY_BOX),
                  b("相片／影片", "button", [300, 330, 460, 370])])
    look["elements"][-2]["runtime_id"] = "42.7.1"
    seen = recognize.recognize(look, EXPECTED)
    return look, seen, recognize.redacted(seen, names=[PAGE, ME])


def _clear(handle, bounds, name="", **kw):
    return {"state": "clear", "identity": "runtime_id" if kw.get("runtime_id") else "box_and_name", "point": [1, 1],
            "path": [{"role": "text", "bounds": [320, 270, 500, 310], "is_target": False},
                     {"role": "button", "bounds": list(bounds), "is_target": True},
                     {"role": "group", "bounds": [280, 180, 920, 400], "is_target": False},
                     {"role": "document", "bounds": [108, 137, 1692, 992], "is_target": False}]}


def test_the_levels_from_the_control_upwards_are_kept_as_kinds_and_sizes(monkeypatch):
    asked = []

    def fn(handle, bounds, name="", **kw):
        asked.append((handle, list(bounds), kw.get("runtime_id")))
        return _clear(handle, bounds, name, **kw)

    monkeypatch.setitem(rec_mod.HIERARCHY, "fn", fn)
    look, seen, masked = _page()
    levels = rec_mod.hierarchy("777", look, seen)
    entry = levels["composer_entry"]
    assert entry["state"] == "clear" and entry["control_at_level"] == 1 and entry["levels_read"] == 4
    assert [r["role"] for r in entry["levels"]] == ["text", "button", "group", "document"]
    assert entry["levels"][1] == {"level": 1, "role": "button", "size": [600, 60], "is_the_control": True}
    assert entry["reaches_the_page_document"] is True and entry["inside_a_dialog"] is False
    assert entry["identified_by"] == "runtime_id"
    assert ("777", ENTRY_BOX, "42.7.1") in asked
    assert len(asked) <= 4                                     # one control per part, never the whole page
    kept = rec_mod.evidence(look, seen, masked, CONSENT, GEOM, levels)
    row = next(c for c in kept["controls"] if c["part"] == "composer_entry")
    assert row["levels"]["control_at_level"] == 1 and kept["levels_asked"] is True


def test_a_covered_control_says_what_kind_of_thing_covers_it_and_never_its_words(monkeypatch):
    def fn(handle, bounds, name="", **kw):
        return {"state": "covered", "identity": "runtime_id", "point": [1, 1],
                "by": {"name": "陳大華邀請你加入活動", "role": "group", "bounds": [200, 100, 1000, 700]},
                "path": [{"role": "group", "bounds": [200, 100, 1000, 700], "is_target": False},
                         {"role": "dialog", "bounds": [200, 100, 1000, 700], "is_target": False},
                         {"role": "document", "bounds": [108, 137, 1692, 992], "is_target": False}]}

    monkeypatch.setitem(rec_mod.HIERARCHY, "fn", fn)
    look, seen, masked = _page()
    entry = rec_mod.hierarchy("777", look, seen)["composer_entry"]
    assert entry["state"] == "covered" and entry["control_at_level"] is None
    assert entry["covered_by"] == {"role": "group", "has_a_name": True, "size": [800, 600]}
    assert entry["inside_a_dialog"] is True
    assert "陳大華" not in json.dumps(entry, ensure_ascii=False)


def test_the_browsers_own_window_above_the_page_is_not_a_dialog(monkeypatch):
    """The first real look (2026-12-09): the chain goes on above the page's document to the
    browser's panes and its window - that window is not a dialog the control is in."""
    def fn(handle, bounds, name="", **kw):
        return {"state": "clear", "identity": "runtime_id", "point": [1, 1],
                "path": [{"role": "button", "bounds": list(bounds), "is_target": True},
                         {"role": "group", "bounds": [0, 0, 1545, 1650], "is_target": False},
                         {"role": "document", "bounds": [0, 121, 1920, 1040], "is_target": False},
                         {"role": "pane", "bounds": [0, 121, 1920, 1040], "is_target": False},
                         {"role": "window", "bounds": [-8, -8, 1928, 1048], "is_target": False},
                         {"role": "pane", "bounds": [0, 0, 1920, 1080], "is_target": False}]}

    monkeypatch.setitem(rec_mod.HIERARCHY, "fn", fn)
    look, seen, _ = _page()
    entry = rec_mod.hierarchy("777", look, seen)["composer_entry"]
    assert entry["inside_a_dialog"] is False and entry["reaches_the_page_document"] is True
    assert entry["levels_inside_the_page"] == 1


def test_the_hit_test_names_kinds_in_its_own_words_not_windows_localized_ones():
    from pathlib import Path

    from app.browser import windows_uia_bridge

    src = Path(windows_uia_bridge.__file__).read_text(encoding="utf-8")
    src = src[src.index("def what_is_on_top("):src.index("def _within(")]
    assert 'link["kind"] = _CONTROLTYPE_ROLE.get(int(node.CurrentControlType), "")' in src
    assert 'n.get("kind") or n.get("role")' in src


def test_a_hit_test_that_fails_or_is_unsure_is_said(monkeypatch):
    def boom(*a, **kw):
        raise OSError("no uia")

    monkeypatch.setitem(rec_mod.HIERARCHY, "fn", boom)
    look, seen, _ = _page()
    entry = rec_mod.hierarchy("777", look, seen)["composer_entry"]
    assert entry["state"] == "unknown" and entry["reason"] == "error:OSError"
    monkeypatch.setitem(rec_mod.HIERARCHY, "fn",
                        lambda *a, **kw: {"state": "unknown", "reason": "hit_test_unsettled", "point": [1, 1]})
    entry = rec_mod.hierarchy("777", look, seen)["composer_entry"]
    assert entry["state"] == "unknown" and entry["reason"] == "hit_test_unsettled" and entry["levels"] == []


def test_a_control_with_no_box_is_not_asked(monkeypatch):
    asked = []
    monkeypatch.setitem(rec_mod.HIERARCHY, "fn", lambda *a, **kw: asked.append(a) or {"state": "clear"})
    look = _look([b("建立貼文", "button", None)])
    look["elements"][-1]["bounds"] = None
    assert rec_mod.hierarchy("777", look, recognize.recognize(look, EXPECTED)) == {} and asked == []


def test_the_real_hit_test_hands_back_kinds_only():
    """`what_is_on_top` adds `path`: kinds and boxes, no names (source check - no window is asked)."""
    from pathlib import Path

    from app.browser import windows_uia_bridge

    src = Path(windows_uia_bridge.__file__).read_text(encoding="utf-8")      # the test session stands the function in
    src = src[src.index("def what_is_on_top("):]
    assert '"path": path' in src[:src.index("def _within(")]
    part = src[src.index("path = ["):]
    part = part[:part.index("return {")]
    assert '"role"' in part and '"bounds"' in part and "name" not in part


# ---- the whole record ------------------------------------------------------------------------

def test_the_record_of_a_look_holds_all_six_things_and_no_name(monkeypatch):
    monkeypatch.setitem(rec_mod.HIERARCHY, "fn", _clear)
    look = _look([b(f"在想些什麼，{PAGE}？", "button", ENTRY_BOX), b(f"以{ME}的身分留言", "edit", [300, 600, 900, 640]),
                  b("相片／影片", "button", [300, 330, 460, 370]), b("專業主控板", "link", [20, 300, 200, 330]),
                  b("陳大華的大頭貼照", "link", [300, 500, 340, 540])])
    seen = recognize.recognize(look, EXPECTED)
    masked = recognize.redacted(seen, names=[PAGE, ME])
    kept = rec_mod.evidence(look, seen, masked, CONSENT, GEOM, rec_mod.hierarchy("777", look, seen))
    assert kept["page_ref"]["kind"] == "username" and kept["page_ref"]["address"] == FB + "haozhai"   # 1 the page
    assert kept["who_acts"]["by_use"] == {"comment": ["the_person_account"], "post": ["the_page"]}    # 2 person vs Page
    assert kept["management"]["strongest"] == "composer_names_the_page"                               # 3 management
    row = next(c for c in kept["controls"] if c["part"] == "composer_entry")
    assert row["role"] == "button" and row["levels"]["levels"]                                         # 4 control + levels
    assert row["on_screen"] == ENTRY_BOX and kept["geometry"]["window_dpi"] == 96                      # 5 position + DPI
    assert isinstance(kept["identity"]["why_not"], list) and kept["who_acts"]["explained"]             # 6 why not
    text = json.dumps(kept, ensure_ascii=False)
    for secret in (ME, "陳大華", PAGE):
        assert secret not in text, secret


def test_the_consent_keeps_the_manager_account_and_the_record_masks_it(tmp_path, monkeypatch):
    monkeypatch.setattr(observation, "_dir", lambda: tmp_path)
    consent = observation.grant(platform="facebook", kind="page", destination_name=PAGE, url="http://127.0.0.1:9/p",
                                identity=PAGE, acknowledged=list(observation.REQUIRED_ACKS),
                                manager_account=f"  {ME}  ")
    assert consent["manager_account"] == ME
    assert observation._expected(consent)["manager_account"] == ME
    look = _look([b(f"在想些什麼，{ME}？"), b(f"切換為 {PAGE}")])
    seen = recognize.recognize(look, observation._expected(consent))
    exp = observation._expected(consent)
    masked = recognize.redacted(seen, names=[exp["identity"], *exp["identity_aliases"], exp["group_name"],
                                             exp["manager_account"]])
    assert ME not in json.dumps(masked, ensure_ascii=False)
    old = observation.grant(platform="facebook", kind="page", destination_name=PAGE, url="http://127.0.0.1:9/p",
                            identity=PAGE, acknowledged=list(observation.REQUIRED_ACKS))
    assert old["manager_account"] == ""                         # optional: a consent without it is as before


def test_a_look_with_no_real_window_asks_no_hit_test(monkeypatch):
    asked = []
    monkeypatch.setitem(rec_mod.HIERARCHY, "fn", lambda *a, **kw: asked.append(a) or {"state": "clear"})
    look, seen, masked = _page()
    kept = observation._look_evidence(look, seen, masked, CONSENT, "not-a-window")
    assert asked == [] and kept["levels_asked"] is False and kept["geometry"]["readable"] is False


# ---- where else the screen carries the destination's name -------------------------------------

def test_the_title_and_headings_that_name_the_page_are_kept_as_yes_or_no():
    look = _look([b("在想些什麼？"), {"role": "heading", "name": PAGE, "heading_level": 1, "bounds": [0, 0, 9, 9]},
                  b(PAGE, "link"), b(f"{PAGE} 的封面相片", "image"), {"role": "heading", "name": "貼文", "heading_level": 2}])
    got = rec_mod.named_on_screen(look, CONSENT, f"{PAGE} | Facebook - Google Chrome")
    dest = got["destination"]
    assert dest["window_title"] == "starts_with" and dest["headings"] == [{"level": 1, "whole_name": True}]
    assert dest["controls_named_exactly"] == {"link": 1}
    assert dest["controls_naming_it_among_other_words"] == {"image": 1} and dest["in_page_text"] is True
    assert got["manager_account"]["window_title"] == "no" and got["manager_account"]["headings"] == []
    assert got["title_read"] is True
    text = json.dumps(got, ensure_ascii=False)
    assert PAGE not in text and ME not in text and "Chrome" not in text       # yes / no and counts only


def test_a_title_that_could_not_be_read_is_said_and_a_name_not_given_is_said():
    got = rec_mod.named_on_screen(_look([b("在想些什麼？")], text="x"), {**CONSENT, "manager_account": ""}, None)
    assert got["destination"]["window_title"] == "unknown" and got["title_read"] is False
    assert got["manager_account"] == {"given": False}


def test_the_person_named_in_the_title_instead_of_the_page():
    got = rec_mod.named_on_screen(_look([b("在想些什麼？")], text="x"), CONSENT, f"(3) {ME} | Facebook")
    assert got["destination"]["window_title"] == "no" and got["manager_account"]["window_title"] == "contains"
