"""A read-only look at a Page the owner made with their OWN personal account (2026-12-09).

Owner: 「用個人帳號、只讀我開的分頁」. Only the tab the owner opened and put in front; only
that one Page; only reading; its own acknowledgements. 小言 opens nothing. Offline: stand-in
screens, made-up names and a made-up Page address; no real browser, no AI."""

from __future__ import annotations

import contextlib
import json

import pytest

from app.browser import runtime_router as rr
from app.social import identity, observation, observation_record
from app.tools import results

PAGE_URL = "https://www.facebook.com/profile.php?id=61500000000001"
PAGE, OWNER = "示範測試專頁", "王小明"


def _grant(**kw):
    args = dict(platform="facebook", kind="page", destination_name=PAGE, url=PAGE_URL, identity=PAGE,
                minutes=10, level="look", acknowledged=list(observation.PERSONAL_PAGE_ACKS),
                account_kind=observation.PERSONAL, where=observation.OWNER_TAB, manager_account=OWNER)
    args.update(kw)
    return observation.grant(**args)


@pytest.fixture(autouse=True)
def _own_data(tmp_path, monkeypatch):
    monkeypatch.setattr(observation, "_dir", lambda: tmp_path)
    monkeypatch.setenv(observation.REAL_ENV, "1")


# ── the consent ───────────────────────────────────────────────────────────────
def test_the_owners_own_page_is_a_consent_of_its_own():
    c = _grant(url=PAGE_URL + "&sk=about&__tn__=x")
    assert c["purpose"] == observation.OWNED_PAGE and c["kind"] == "page" and c["where"] == observation.OWNER_TAB
    assert c["url"] == PAGE_URL                                   # the Page's own address, nothing else rides
    assert c["level"] == "look" and c["account_kind"] == observation.PERSONAL
    assert c["expires_at"] - c["granted_at"] <= 60 * observation.PERSONAL_MAX_MINUTES
    assert observation.consent_problem(c) == ""
    assert "own_page_own_tab" in c["acknowledged"] and "test_account" not in c["acknowledged"]


def test_it_is_refused_anywhere_but_the_owners_own_tab_and_without_its_own_acknowledgement():
    with pytest.raises(ValueError, match="你自己開的 Chrome 分頁"):
        _grant(where=observation.OWN_PROFILE)                      # 小言 never opens it for a personal account
    with pytest.raises(ValueError, match="還沒勾選"):
        _grant(acknowledged=list(observation.PERSONAL_ACKS))       # the two fixed pages' boxes are not enough
    with pytest.raises(ValueError, match="測試帳號"):
        _grant(acknowledged=[*observation.PERSONAL_PAGE_ACKS, "test_account"])
    with pytest.raises(ValueError, match="還沒勾選"):
        _grant(level="look_and_open_composer")                     # opening the composer has a box of its own to tick
    with pytest.raises(ValueError, match="只有你本人"):
        _grant(by="assistant")


def test_only_an_address_that_is_one_page_of_that_platform():
    for bad in ("https://www.facebook.com/", "https://www.facebook.com/groups/123456",
                "https://www.facebook.com/marketplace", "https://www.facebook.com/someone/photos",
                "https://www.facebook.com/settings"):
        with pytest.raises(ValueError):
            _grant(url=bad)
    with pytest.raises(ValueError):
        _grant(url="https://www.instagram.com/someone/")           # not this platform's address
    assert observation.owned_page("facebook", "http://127.0.0.1:9/p") is None
    assert observation.owned_page("facebook", "https://www.facebook.com/demo.page")["url"] \
        == "https://www.facebook.com/demo.page"


def test_a_record_changed_by_hand_is_refused_at_the_start():
    c = _grant()
    assert observation.consent_problem({**c, "where": observation.OWN_PROFILE})
    assert observation.consent_problem({**c, "level": "look_and_open_composer"})
    assert observation.consent_problem({**c, "url": "https://www.facebook.com/"})
    assert observation.consent_problem({**c, "acknowledged": list(observation.PERSONAL_ACKS)})
    assert observation.consent_problem({**c, "expires_at": c["granted_at"] + 3600})
    monkey = {**c, "purpose": "managed_pages"}                     # the fixed-page purpose with a Page address
    assert observation.consent_problem(monkey)


def test_the_two_fixed_personal_pages_are_as_they_were():
    fixed = "https://www.facebook.com/pages/?category=your_pages"
    c = observation.grant(platform="facebook", kind="profile", destination_name="x", url=fixed, identity=OWNER,
                          acknowledged=list(observation.PERSONAL_ACKS), account_kind=observation.PERSONAL)
    assert c["purpose"] == "managed_pages" and c["kind"] == "profile" and observation.consent_problem(c) == ""
    assert not observation.approved_address(PAGE_URL, c)


# ── which address is the approved one ───────────────────────────────────────────
def test_the_same_page_with_or_without_www_and_with_extra_parameters():
    c = _grant()
    for same in (PAGE_URL, "https://facebook.com/profile.php?id=61500000000001",
                 PAGE_URL + "&sk=about", "https://facebook.com/profile.php?id=61500000000001&__cft__=abc"):
        assert observation.approved_address(same, c), same
    for other in ("https://www.facebook.com/profile.php?id=61500000000002", "https://www.facebook.com/",
                  "https://www.facebook.com/profile.php", "https://www.facebook.com/login/?next=x",
                  "https://evil.example/profile.php?id=61500000000001", ""):
        assert not observation.approved_address(other, c), other


# ── a run ────────────────────────────────────────────────────────────────────
def _screen(extra=()):
    els = [{"role": "link", "name": "首頁"}, {"role": "button", "name": "你的個人檔案"},
           {"role": "button", "name": f"切換為 {PAGE}"}, {"role": "link", "name": "專業主控板"},
           {"role": "button", "name": "追蹤"}, *extra]
    return {"url": PAGE_URL, "title": f"{PAGE} | Facebook", "text": "",
            "elements": [{**e, "ref": f"r{i}", "bounds": [10, 10 + 40 * i, 300, 40 + 40 * i]} for i, e in enumerate(els)]}


def _run(consent, monkeypatch, *, tab_url=PAGE_URL, screen=None, change=None):
    monkeypatch.setattr(identity, "remember_pages", lambda *a, **k: None)
    monkeypatch.setattr(rr, "_window_we_work_in", lambda: {"window_handle": "77"})
    state = {"tab_id": "42.7.1", "url": tab_url}
    s = observation.start(consent["id"])
    calls: list[str] = []

    @contextlib.contextmanager
    def window():
        yield {"ok": True, "handle": "77", "tab_id": "42.7.1"}

    def dispatch(tool, args):
        calls.append(tool)
        return results.ok("", {})

    def observe(guard, handle, c, evidence, step):
        guard("browser_snapshot", {})
        guard("browser_read_page", {})
        if change:
            change(state)
        return screen or _screen()

    out = observation.run(s["id"], dispatch=dispatch, window=window, observe=observe,
                          tab_now=lambda h: {"tab_id": state["tab_id"], "url": state["url"], "reason": ""})
    return out, calls


def test_the_page_is_read_and_the_record_tells_the_person_from_the_page(monkeypatch):
    out, calls = _run(_grant(), monkeypatch)
    assert set(calls) <= {"browser_snapshot", "browser_read_page"}       # nothing opened, pressed or typed
    assert out["done"] == ["check_tab", "look"] or out["state"] == "held"
    look = out["findings"][-1]
    ev = look["evidence"]
    assert ev["page_ref"]["kind"] == "numeric_id" and "address" not in ev["page_ref"]   # personal: the kind only
    assert ev["who_acts"]["acting_as"] == "not_said" and ev["who_acts"]["switch_controls"] == 1
    assert ev["management"]["manager_signs"] == {"professional_dashboard": 1, "switch_identity": 1}
    assert ev["management"]["visitor_signs"] == {"follow": 1}
    text = json.dumps(out, ensure_ascii=False)
    assert OWNER not in text and PAGE not in json.dumps(look, ensure_ascii=False)


def test_a_composer_that_names_the_person_account_is_recorded_as_the_person(monkeypatch):
    screen = _screen([{"role": "button", "name": f"在想些什麼，{OWNER}？"}])
    out, _ = _run(_grant(), monkeypatch, screen=screen)
    ev = out["findings"][-1]["evidence"]
    assert ev["who_acts"]["acting_as"] == "the_person_account"
    assert out["state"] == "held"                                   # the Page is not who acts: said, nothing switched


def test_another_tab_in_front_is_never_read(monkeypatch):
    out, calls = _run(_grant(), monkeypatch, tab_url="https://mail.google.com/mail/u/0/")
    assert out["state"] == "held" and out["hold_reasons"] == ["not_the_approved_page"]
    assert calls == [] and out["findings"] == []


def test_the_tab_changing_after_the_read_stops_the_hit_test(monkeypatch):
    asked = []
    monkeypatch.setitem(observation_record.HIERARCHY, "fn", lambda *a, **k: asked.append(a) or {"state": "clear"})
    monkeypatch.setattr(observation_record, "geometry", lambda handle: {"readable": True, "window": [0, 0, 1000, 900]})
    screen = _screen([{"role": "button", "name": "建立貼文"}])
    out, _ = _run(_grant(), monkeypatch, screen=screen,
                  change=lambda st: st.update(url="https://www.facebook.com/"))
    assert asked == []                                              # the owner moved on: no point of that tab is asked
    assert out["findings"][-1]["evidence"]["levels_asked"] is False


def test_the_hit_test_is_asked_while_the_tab_is_still_the_approved_one(monkeypatch):
    asked = []
    monkeypatch.setitem(observation_record.HIERARCHY, "fn",
                        lambda *a, **k: asked.append(a) or {"state": "clear", "path": []})
    monkeypatch.setattr(observation_record, "geometry", lambda handle: {"readable": True, "window": [0, 0, 1000, 900]})
    out, _ = _run(_grant(), monkeypatch, screen=_screen([{"role": "button", "name": "建立貼文"}]))
    assert len(asked) == 1 and asked[0][0] == "77"
    assert out["findings"][-1]["evidence"]["levels_asked"] is True


# ── waiting for the owner to put the page in front ──────────────────────────────
def _fronts(monkeypatch, urls, clock):
    """The front tab over time: one address per look."""
    looks = iter(urls)
    seen = []

    def front(tab_now):
        url = next(looks)
        seen.append(url)
        return {"ok": True, "handle": "77", "tab_id": "1.1", "url": url} if url else {"ok": False, "reason": "browser_window_ambiguous"}

    monkeypatch.setattr(observation, "_front_tab", front)
    monkeypatch.setattr(observation.time, "time", lambda: clock[0])
    monkeypatch.setattr(observation.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    return seen


def test_the_session_waits_until_the_owner_puts_the_page_in_front(monkeypatch):
    c, clock = _grant(), [1000.0]
    seen = _fronts(monkeypatch, ["http://127.0.0.1:8820/social-observe", "", "https://mail.example/", PAGE_URL + "&sk=x"], clock)
    with observation._owner_tab(lambda h: {}, approved=lambda u: observation.approved_address(u, c), wait_s=60) as win:
        assert win == {"ok": True, "handle": "77", "tab_id": "1.1"}          # the address is compared, never handed on
    assert len(seen) == 4 and clock[0] == 1000.0 + 3 * observation.OWNER_TAB_POLL_S


def test_the_wait_ends_and_nothing_is_read_when_the_page_never_comes(monkeypatch):
    c, clock = _grant(), [1000.0]
    seen = _fronts(monkeypatch, ["https://mail.example/"] * 100, clock)
    with observation._owner_tab(lambda h: {}, approved=lambda u: observation.approved_address(u, c), wait_s=10) as win:
        assert win == {"ok": False, "reason": "not_the_approved_page"}
    assert len(seen) == 6                                           # 0, 2, 4, 6, 8, 10 s


def test_a_stop_ends_the_wait_at_once(monkeypatch):
    c, clock = _grant(), [1000.0]
    seen = _fronts(monkeypatch, ["https://mail.example/"] * 100, clock)
    with observation._owner_tab(lambda h: {}, approved=lambda u: observation.approved_address(u, c), wait_s=60,
                                stopped=lambda: True) as win:
        assert win["ok"] is False
    assert len(seen) == 1


def test_without_a_wait_it_is_one_look_as_before(monkeypatch):
    clock = [1000.0]
    seen = _fronts(monkeypatch, [PAGE_URL], clock)
    with observation._owner_tab(lambda h: {}) as win:
        assert win["ok"] is True
    assert len(seen) == 1 and clock[0] == 1000.0
