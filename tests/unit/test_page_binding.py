"""Tying a destination to its page (2026-12-09), on the LOCAL MOCK Page.

From the chat: the owner gives the address, 小言 looks once (reading only), asks once, and
only the owner's yes writes the binding. A binding made on a test page says nothing about
a real site: a real Facebook address stays unbound, is never opened, and is never published
to - whatever record a destination carries.

Stand-ins, as in the Phase 3 tests: the screen (`FbPage`, at the tool layer), the job
window, the clock. The chat route, the command layer, the binding, the destination rules,
the assignment engine and the visible publisher are the product's own. No model is called."""

from __future__ import annotations

import pytest

from app.agent import assignment_route
from app.assignments import commands, engine, intent, permissions, store
from app.social import account_guard, binding, destinations
from app.social import visible_publisher as vp
from tests.unit.test_phase3_chat_entry_and_identity import OTHER, _draft, _hand_over, _say
from tests.unit.test_phase3_fb_page_mvp import (URL, FbPage, _at, _monday, _run_day, desk)  # noqa: F401

PAGE = "好宅日常"
REAL = "https://www.facebook.com/haozhai.daily"


@pytest.fixture(autouse=True)
def _fresh():
    binding.forget_all()
    yield
    binding.forget_all()


def _assignment(conv: str, desk_: dict, screen=None, page: str = PAGE) -> dict:
    a = _hand_over(conv, page)
    desk_["screen"] = screen or FbPage(page)
    return a


def _looks(screen) -> int:
    return screen.calls.count("browser_open_new_tab")


def _acted(screen) -> int:
    return sum(screen.calls.count(t) for t in ("browser_type", "browser_click", "browser_press_key",
                                               "browser_commit_action", "browser_upload_file", "browser_steps"))


# ---- the sentence -----------------------------------------------------------------------

def test_the_binding_sentence_is_read_with_its_address():
    got = intent.parse(f"綁定「{PAGE}」的網址 {URL}")
    assert got["action"] == "bind" and got["target"] == PAGE and got["url"] == URL
    assert intent.parse(f"綁定「{PAGE}」的網址：{REAL}。")["url"] == REAL          # the full stop is not the address
    assert intent.parse(f"把「{PAGE}」綁定到粉專")["url"] == ""
    assert intent.parse(f"解除綁定「{PAGE}」")["action"] == "unbind"
    assert binding.normal_address(URL + "/?ref=x#top") == URL
    assert binding.normal_address("https://www.facebook.com/profile.php?id=61500000000007&sk=about") == \
        "https://www.facebook.com/profile.php?id=61500000000007"
    assert binding.normal_address("not an address") == ""


# ---- 1. look once, ask once, the owner's yes binds ----------------------------------------

def test_from_the_chat_the_page_is_looked_at_once_asked_once_and_bound_by_the_owners_yes(desk):  # noqa: F811
    a = _assignment("b1", desk)
    screen = desk["screen"]
    assert not destinations.bound(a["spec"]["destination"])
    asked = _say("b1", f"綁定「{PAGE}」的網址 {URL}")
    assert asked["meta"]["reason"] == "assignment_confirmation_asked"
    said = asked["friendly_message"]
    assert PAGE in said and URL in said and "本機的測試頁" in said and "另一個授權" in said
    assert _looks(screen) == 1 and _acted(screen) == 0                       # it looked; it touched nothing
    assert not destinations.bound(store.get(a["id"])["spec"]["destination"])  # the question binds nothing
    assert desk["windows"][-1] == destinations.browser_profile({})           # its own profile, not the owner's
    done = _say("b1", "好")
    assert done["meta"]["reason"] == "assignment_changed" and "已綁定" in done["friendly_message"]
    assert "不等於可以自動發布" in done["friendly_message"]
    dest = store.get(a["id"])["spec"]["destination"]
    rec = dest["bound"]
    assert dest["entry_url"] == URL and destinations.bound(dest)
    assert rec["by"] == "owner" and rec["address"] == URL and rec["local"] is True
    assert rec["identity"] == PAGE and rec["identity_strength"] == "strong" and rec["name"] == PAGE
    assert any(h.get("kind") == "bound" for h in store.history(a["id"]))
    assert _looks(screen) == 1                                               # the yes opened nothing more


def test_after_binding_the_assignment_posts_on_the_mock_page_as_before(desk):  # noqa: F811
    a = _assignment("b2", desk)
    _say("b2", f"綁定「{PAGE}」的網址 {URL}")
    _say("b2", "好")
    start = _at(_monday(), 6)
    store.update(a["id"], created_at=start.timestamp(), resumed_at=start.timestamp())
    _run_day(_monday())
    d = _draft(store.get(a["id"]), _at(_monday(), 9))
    assert d["status"] == engine.DONE, d.get("hold_reason")
    assert len(desk["screen"].posts) == 1


def test_no_answer_or_a_no_binds_nothing(desk):  # noqa: F811
    a = _assignment("b3", desk)
    _say("b3", f"綁定「{PAGE}」的網址 {URL}")
    out = _say("b3", "先不要")
    assert out["meta"]["reason"] == "assignment_declined" and "沒有綁定" in out["friendly_message"]
    assert not store.get(a["id"])["spec"]["destination"].get("bound")
    # A yes later, with no question waiting, is not an answer to it.
    assert assignment_route.waiting("b3") is None
    assert commands.apply({"action": "bind", "target": PAGE, "text": "", "url": URL}, confirm=True,
                          simulate=False)["ok"] is True                       # (the look is still fresh: see next test)


def test_a_yes_binds_only_the_address_that_was_looked_at_and_only_while_the_look_is_fresh(desk, monkeypatch):  # noqa: F811
    a = _assignment("b4", desk)
    parsed = {"action": "bind", "target": PAGE, "text": "", "url": URL}
    # No look at all: a confirm binds nothing.
    out = commands.apply(parsed, confirm=True, simulate=False)
    assert out["ok"] is False and out["reason"] == "no_fresh_look"
    assert commands.apply(parsed, confirm=False, simulate=False)["needs_confirmation"] is True
    # Another address than the one looked at.
    other = commands.apply({**parsed, "url": "http://127.0.0.1:9/d/fb-page-2"}, confirm=True, simulate=False)
    assert other["ok"] is False and other["reason"] == "address_differs"
    # The destination changed after the look.
    a2 = store.get(a["id"])
    store.update(a["id"], spec={"destination": {**a2["spec"]["destination"], "name": "另一個粉專"}})
    changed = binding.confirm(store.get(a["id"]), URL)
    assert changed["ok"] is False and changed["reason"] == "destination_changed"
    store.update(a["id"], spec={"destination": a2["spec"]["destination"]})
    # The look got old.
    real = binding.time.time
    monkeypatch.setattr(binding.time, "time", lambda: real() + binding.PROPOSAL_VALID_S + 5)
    stale = commands.apply(parsed, confirm=True, simulate=False)
    assert stale["ok"] is False and stale["reason"] == "no_fresh_look"
    assert not store.get(a["id"])["spec"]["destination"].get("bound")


def test_nobody_but_the_owner_binds(desk):  # noqa: F811
    from app.tools import assignments as tool

    a = _assignment("b5", desk)
    # The tool (a model can call it again and again) never binds, with or without a look.
    out = tool._run({"command": f"綁定「{PAGE}」的網址 {URL}"})
    assert not out.success and out.error_type == "bind_in_the_conversation"
    binding.propose(store.get(a["id"]), URL)
    out = tool._run({"command": f"綁定「{PAGE}」的網址 {URL}"})
    assert not out.success and not store.get(a["id"])["spec"]["destination"].get("bound")
    assert binding.confirm(store.get(a["id"]), URL, by="simulation")["reason"] == "not_the_owner"
    assert not store.get(a["id"])["spec"]["destination"].get("bound")


# ---- 2. what the look must show ---------------------------------------------------------------

class AvatarOnly(FbPage):
    def _controls(self):
        out = [e for e in super()._controls() if not self._names_identity(e)]
        return out + [{"ref": "av1", "role": "link", "name": f"{self.identity}的大頭貼照", "bounds": [10, 10, 50, 50]}]

    def _names_identity(self, e):
        name = str(e.get("name") or "")
        return self.identity in name and "大頭貼" not in name

    def _page(self):
        return super()._page().replace(self.identity, "")


@pytest.mark.parametrize("make, reason, words", [
    (lambda: FbPage(PAGE, identity=OTHER, offered=(OTHER,)), "another_identity", "不是「好宅日常」"),
    (lambda: FbPage(PAGE, condition="login"), "page_needs_the_owner", "沒有綁定"),
    (lambda: FbPage(PAGE, condition="verification"), "page_needs_the_owner", "沒有綁定"),
])
def test_a_page_that_does_not_show_the_identity_or_shows_a_wall_is_not_offered(desk, make, reason, words):  # noqa: F811
    a = _assignment("b6", desk, make())
    assert binding.look(store.get(a["id"]), URL)["reason"] == reason
    account_guard.forget_all()                                               # (a verification seen there pauses: next test)
    out = _say("b6", f"綁定「{PAGE}」的網址 {URL}")
    assert out["meta"]["reason"] == "assignment_not_changed" and words in out["friendly_message"], out["friendly_message"]
    assert assignment_route.waiting("b6") is None                           # no question to say yes to
    assert binding.proposed(a["id"]) is None
    assert not store.get(a["id"])["spec"]["destination"].get("bound") and _acted(desk["screen"]) == 0
    # A yes said afterwards answers nothing and binds nothing.
    assert assignment_route.resolve("好", "b6") is None
    assert commands.apply({"action": "bind", "target": PAGE, "text": "", "url": URL}, confirm=True,
                          simulate=False)["reason"] == "no_fresh_look"
    assert not store.get(a["id"])["spec"]["destination"].get("bound")


def test_a_verification_seen_while_looking_pauses_the_platform_and_binding_waits_for_it(desk):  # noqa: F811
    a = _assignment("b7", desk, FbPage(PAGE, condition="verification"))
    _say("b7", f"綁定「{PAGE}」的網址 {URL}")
    assert (account_guard.paused("facebook") or {}).get("kind") == account_guard.SECURITY_CHALLENGE
    desk["screen"] = FbPage(PAGE)                                            # the page is fine again ...
    before = _looks(desk["screen"])
    out = binding.look(store.get(a["id"]), URL)
    assert out["reason"] == "platform_paused" and _looks(desk["screen"]) == before   # ... but nothing is opened


def test_without_an_address_it_asks_for_one_and_looks_at_nothing(desk):  # noqa: F811
    _assignment("b8", desk)
    out = _say("b8", f"綁定「{PAGE}」")
    assert "完整網址" in out["friendly_message"] and _looks(desk["screen"]) == 0
    assert assignment_route.waiting("b8") is None


# ---- 3. a binding on the test page opens nothing real ---------------------------------------------

def test_a_real_address_is_not_opened_and_not_bound(desk):  # noqa: F811
    a = _assignment("b9", desk)
    for url in (REAL, "https://www.facebook.com/profile.php?id=61500000000007"):
        out = _say("b9", f"綁定「{PAGE}」的網址 {url}")
        assert out["meta"]["reason"] == "assignment_not_changed"
        assert "還不能綁定" in out["friendly_message"] and "不會打開這個網址" in out["friendly_message"]
        assert binding.look(store.get(a["id"]), url)["reason"] == "real_binding_not_open"
    assert binding.look(store.get(a["id"]), "https://www.facebook.com/")["reason"] == "address_names_no_page"
    assert _looks(desk["screen"]) == 0 and desk.get("windows") is None      # no window was even opened
    assert assignment_route.waiting("b9") is None
    assert not store.get(a["id"])["spec"]["destination"].get("bound")


def _bound_on_the_mock(desk_, conv="b10"):
    a = _assignment(conv, desk_)
    _say(conv, f"綁定「{PAGE}」的網址 {URL}")
    _say(conv, "好")
    a = store.get(a["id"])
    assert destinations.bound(a["spec"]["destination"])
    return a


def test_a_mock_binding_does_not_make_a_real_address_bound(desk):  # noqa: F811
    a = _bound_on_the_mock(desk)
    dest = a["spec"]["destination"]
    moved = {**dest, "entry_url": REAL}                                     # the address is swapped for a real one
    assert destinations.bound(moved) is False
    assert destinations.binding_problem(moved) == "bound_on_a_test_page_only"
    # Other ways a record does not fit a real address.
    real_rec = {**dest["bound"], "local": False, "address": REAL}
    assert destinations.binding_problem({**dest, "entry_url": REAL, "bound": real_rec}) == ""       # what a real one would be
    cases = {
        "no_binding_record": {**dest, "entry_url": REAL, "bound": None},
        "not_confirmed_by_the_owner": {**dest, "entry_url": REAL, "bound": {**real_rec, "by": "simulation"}},
        "identity_was_not_named_on_screen": {**dest, "entry_url": REAL, "bound": {**real_rec, "identity_strength": "avatar_only"}},
        "bound_to_another_address": {**dest, "entry_url": REAL + ".other", "bound": real_rec},
        "bound_for_another_name": {**dest, "name": "別的粉專", "entry_url": REAL, "bound": real_rec},
        "bound_for_another_platform": {**dest, "platform": "instagram", "entry_url": REAL, "bound": real_rec},
        "bound_on_a_test_page_only": {**dest, "entry_url": REAL, "bound": {**real_rec, "address": URL}},
    }
    for reason, d in cases.items():
        assert destinations.binding_problem(d) == reason and destinations.bound(d) is False, reason


def test_with_the_address_swapped_to_real_facebook_nothing_is_opened_or_posted(desk):  # noqa: F811
    a = _bound_on_the_mock(desk, "b11")
    assert engine.approve_auto_publish(a["id"], True, scope=commands.scope_of(a), until=_at(_monday(), 9).timestamp() + 30 * 86400)
    dest = a["spec"]["destination"]
    store.update(a["id"], spec={"destination": {**dest, "entry_url": REAL}})
    start = _at(_monday(), 6)
    store.update(a["id"], created_at=start.timestamp(), resumed_at=start.timestamp())
    screen = desk["screen"]
    before = (list(screen.calls), len(desk.get("windows") or []))
    _run_day(_monday())
    d = _draft(store.get(a["id"]), _at(_monday(), 9))
    assert d["status"] == engine.HELD and "還沒有正式綁定" in d["hold_reason"]
    assert (list(screen.calls), len(desk.get("windows") or [])) == before    # no window, no tool, no post
    assert not screen.posts
    assert permissions.auto_publish_allowed(a["id"], "")                    # the permission is still there - and is not enough


def test_even_a_record_forged_for_a_real_address_publishes_nothing(desk):  # noqa: F811
    """Belt and braces: suppose a destination carried a record that fits a real address.
    The visible publisher still refuses every address that is not local, and a real
    destination's mode is capped at 「the owner presses」."""
    a = _bound_on_the_mock(desk, "b12")
    dest = a["spec"]["destination"]
    forged = {**dest, "entry_url": REAL, "bound": {**dest["bound"], "local": False, "address": REAL}}
    assert destinations.bound(forged) is True
    assert destinations.effective_mode({**forged, "mode": destinations.AUTOMATIC}) == destinations.OWNER_PRESSES
    screen = desk["screen"]
    before = list(screen.calls)
    out = vp.publish(destination=forged, text="測試貼文")
    assert out.get("status") == vp.BLOCKED and "真實平台還沒開放" in str(out.get("message"))
    assert list(screen.calls) == before and not screen.posts
    seen = vp.find_on_screen(forged, "")
    assert seen["seen"] is None and list(screen.calls) == before


# ---- 4. the owner can take it back ---------------------------------------------------------------

def test_unbinding_goes_back_to_drafts_only(desk):  # noqa: F811
    a = _bound_on_the_mock(desk, "b13")
    out = _say("b13", f"解除綁定「{PAGE}」")
    assert "已解除綁定" in out["friendly_message"]
    dest = store.get(a["id"])["spec"]["destination"]
    assert "bound" not in dest and "entry_url" not in dest and not destinations.bound(dest)
    assert dest["name"] == PAGE and dest["platform"] == "facebook"          # nothing else was lost
    again = _say("b13", f"解除綁定「{PAGE}」")
    assert "本來就沒有綁定" in again["friendly_message"]
