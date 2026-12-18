"""Which view of a Page's own page the screen has, read from its STRUCTURE (2026-12-09).

Two read-only looks at a real Page found no control that names who acts; what differs between
acting as the Page and looking at it as a person is which controls exist. The fixtures carry
that real structure with fictional names. A candidate rule from one Page: it may say which
view a look sees, and it is never a named identity."""

from __future__ import annotations

import contextlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from social_fixtures import FB, FB_NAV, FIXTURES, ME, PAGE, REAL_PAGE_AS_PAGE, REAL_PAGE_AS_PERSON, REAL_PAGE_URL, b, obs  # noqa: E402

from app.browser import runtime_router as rr  # noqa: E402
from app.social import identity, observation, observation_record, recognize  # noqa: E402
from app.tools import results  # noqa: E402

EXPECTED = {"platform": "facebook", "kind": "page", "identity": PAGE, "address": REAL_PAGE_URL}


def _see(elements, url=REAL_PAGE_URL, expected=None):
    return recognize.recognize(obs(url, elements, "x"), expected or EXPECTED)


# ── the two views ────────────────────────────────────────────────────────────────
def test_acting_as_the_page_is_seen_from_the_structure_and_stays_a_weak_identity():
    r = _see(REAL_PAGE_AS_PAGE)
    ident = r["identity"]
    assert r["decision"] == "ok" and ident["matches_expected"] is True
    assert ident["by_structure"] is True and ident["weak"] is True
    assert ident["enough_for_unattended_post"] is False               # never enough for a press nobody watches
    assert ident["structure"]["view"] == "page" and ident["structure"]["rule"] == recognize.PAGE_VIEW_RULE
    assert ident["seen"] == [] and "structure" in ident["sources"]    # no name was read: none is claimed


def test_a_person_looking_at_their_own_page_is_held_and_said_as_that():
    r = _see(REAL_PAGE_AS_PERSON)
    assert r["decision"] == "hold" and r["hold_reasons"] == ["acting_as_person"]
    assert r["identity"]["matches_expected"] is False and r["identity"]["structure"]["view"] == "person"
    assert r["identity"]["structure"]["switch_controls"] == 2 and r["identity"]["structure"]["visitor_buttons"] == 2


def test_a_visitor_who_manages_nothing_is_not_the_page_either():
    r = _see(FB_NAV + [b("追蹤"), b("發送訊息"), b("讚")])
    assert r["hold_reasons"] == ["acting_as_person"] and r["identity"]["structure"]["switch_controls"] == 0


# ── what it does not conclude ───────────────────────────────────────────────────
def test_off_the_pages_own_address_nothing_is_concluded():
    # A home feed has a composer in every identity.
    for url in (FB, FB + "?locale=zh_TW", FB + "profile.php?id=61500000000002", FB + "groups/123"):
        r = _see(REAL_PAGE_AS_PAGE, url=url)
        assert "identity_unknown" in r["hold_reasons"], url
        assert r["identity"]["structure"]["view"] == "unclear" and not r["identity"].get("by_structure")
    assert _see(REAL_PAGE_AS_PAGE, url=REAL_PAGE_URL + "&locale=zh_TW")["decision"] == "ok"   # the same Page


def test_a_composer_beside_a_switch_or_nothing_at_all_is_unclear():
    r = _see(REAL_PAGE_AS_PAGE + [b("切換")])
    assert "identity_unknown" in r["hold_reasons"] and r["identity"]["structure"]["view"] == "unclear"
    r = _see(REAL_PAGE_AS_PAGE + [b("追蹤")])
    assert "identity_unknown" in r["hold_reasons"]
    r = _see(FB_NAV + [b("洞察報告", "link"), b("刊登廣告")])
    assert "identity_unknown" in r["hold_reasons"] and r["identity"]["structure"]["why"] == "no_sign_either_way"


def test_words_of_a_post_are_not_controls_of_the_page():
    long_post = b("今天教大家怎麼切換到省電模式，記得追蹤我們、發送訊息給小編，還有更多好康等你來拿喔", "link")
    assert _see(REAL_PAGE_AS_PAGE + [long_post])["decision"] == "ok"
    assert recognize.page_view([long_post], on_own_address=True)["view"] == "unclear"


def test_a_named_identity_still_decides_before_the_structure_is_asked():
    r = _see(REAL_PAGE_AS_PAGE + [b(f"在想些什麼，{ME}？")])        # the page names the person
    assert "wrong_account" in r["hold_reasons"] and "structure" not in r["identity"]
    screen, expected, _ = FIXTURES["fb_page_as_page"]                # the mock page names the Page
    r = recognize.recognize(screen, expected)
    assert r["identity"]["enough_for_unattended_post"] is True and "structure" not in r["identity"]


def test_only_a_facebook_page_destination_and_never_behind_a_wall():
    profile = {"platform": "facebook", "kind": "profile", "identity": ME, "address": REAL_PAGE_URL}
    assert "identity_unknown" in _see(REAL_PAGE_AS_PAGE, expected=profile)["hold_reasons"]
    ig = recognize.recognize(obs("https://www.instagram.com/demo/", [b("首頁", "link"), b("新貼文", "link")], "x"),
                             {"platform": "instagram", "kind": "page", "identity": PAGE})
    assert "structure" not in ig["identity"]
    wall = _see(REAL_PAGE_AS_PAGE + [{"role": "edit", "name": "密碼"}, b("登入")])
    assert wall["decision"] == "hold" and not wall["identity"].get("by_structure")


# ── what it is never used for ───────────────────────────────────────────────────
def test_the_rule_the_publisher_and_the_binding_use_is_unchanged():
    got = recognize.identity_status(REAL_PAGE_AS_PAGE, "", PAGE)
    assert got["status"] == "unknown"                                # no named sign: not ok, not weak_ok
    root = Path(recognize.__file__).resolve().parent
    for name in ("visible_publisher.py", "binding.py", "account_guard.py", "assignment.py"):
        src = (root / name).read_text(encoding="utf-8")
        assert "page_view" not in src and "by_structure" not in src, name


def test_the_record_says_structure_only_and_what_it_is_not_enough_for():
    r = _see(REAL_PAGE_AS_PAGE)
    ev = observation_record.identity_evidence(r)
    assert ev["strength"] == "page_structure" and ev["why_not"] == ["structure_only"]
    assert ev["enough_for_an_unattended_post"] is False and "不足以發文、綁定或解除暫停" in ev["explained"][-1]
    assert ev["structure"]["view"] == "page"
    held = observation_record.identity_evidence(_see(REAL_PAGE_AS_PERSON))
    assert held["why_not"] == ["acting_as_person"] and "個人身分" in held["explained"][0]
    assert PAGE not in json.dumps([ev, held], ensure_ascii=False)


# ── in a look ──────────────────────────────────────────────────────────────────
@pytest.fixture()
def _look(tmp_path, monkeypatch):
    monkeypatch.setattr(observation, "_dir", lambda: tmp_path)
    monkeypatch.setenv(observation.REAL_ENV, "1")
    monkeypatch.setattr(rr, "_window_we_work_in", lambda: {"window_handle": "77"})
    remembered: list = []
    monkeypatch.setattr(identity, "remember_pages", lambda *a, **k: remembered.append(a))

    def run(elements):
        consent = observation.grant(platform="facebook", kind="page", destination_name=PAGE, url=REAL_PAGE_URL,
                                    identity=PAGE, minutes=10, level="look",
                                    acknowledged=list(observation.PERSONAL_PAGE_ACKS),
                                    account_kind=observation.PERSONAL, where=observation.OWNER_TAB)
        s = observation.start(consent["id"])

        @contextlib.contextmanager
        def window():
            yield {"ok": True, "handle": "77", "tab_id": "1.1"}

        screen = obs(REAL_PAGE_URL, [{**e, "ref": f"r{i}"} for i, e in enumerate(elements)], "x")
        out = observation.run(s["id"], dispatch=lambda t, a: results.ok("", {}), window=window,
                              observe=lambda *a: screen,
                              tab_now=lambda h: {"tab_id": "1.1", "url": REAL_PAGE_URL, "reason": ""})
        return out, remembered

    return run


def test_a_look_in_the_page_identity_finishes_and_keeps_the_structure(_look):
    out, remembered = _look(REAL_PAGE_AS_PAGE)
    assert out["state"] == "finished", out["hold_reasons"]
    ident = out["findings"][-1]["identity"]
    assert ident["by_structure"] is True and ident["structure"]["view"] == "page"
    assert out["findings"][-1]["evidence"]["identity"]["strength"] == "page_structure"
    assert remembered == []                                          # a structure names no account: nothing is kept as the owner's


def test_a_look_in_the_person_identity_is_held_with_its_reason(_look):
    out, _ = _look(REAL_PAGE_AS_PERSON)
    assert out["state"] == "held" and out["hold_reasons"] == ["acting_as_person"]
    assert out["findings"][-1]["evidence"]["identity"]["structure"]["view"] == "person"
