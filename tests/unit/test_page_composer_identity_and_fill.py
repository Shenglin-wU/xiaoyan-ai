"""The formal Page identity check and 「只填文字、不發布」 (2026-12-09), offline.

The composer here has the structure two read-only looks found on a real Page: a `window`
named 「建立貼文」 holding one `edit` (「在想些什麼？」), buttons, an image, a small header window of
the same name, and one `text` whose whole name is the Page's name. Names are fictional; no
real browser, no real page, no AI. Nothing in these flows presses a button of the composer."""

from __future__ import annotations

import contextlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from social_fixtures import ME, PAGE, REAL_PAGE_AS_PAGE, REAL_PAGE_AS_PERSON, REAL_PAGE_URL, b, obs  # noqa: E402

from app.browser import runtime_router as rr  # noqa: E402
from app.social import draft_fill, identity, observation, page_composer as pc  # noqa: E402
from app.tools import results  # noqa: E402

DRAFT = "這是一段測試文字，不會發布"
BOUND = {"platform": "facebook", "kind": "page", "address": REAL_PAGE_URL, "name": PAGE}


def composer(author=PAGE, box_value="", extra=(), submit_enabled=False, fields=1):
    """The real composer's shape. `box_value`: what the field holds."""
    els = [{"role": "window", "name": "建立貼文", "bounds": [400, 100, 901, 529]},
           {"role": "window", "name": "建立貼文", "bounds": [400, 100, 901, 161]},          # its header
           {"role": "heading", "name": "建立貼文", "bounds": [560, 115, 740, 145]},
           {"role": "button", "name": "關閉", "bounds": [850, 112, 890, 150], "enabled": True},
           {"role": "image", "name": "", "bounds": [416, 176, 456, 216]},
           {"role": "edit", "name": "在想些什麼？", "bounds": [416, 240, 885, 380], "value": box_value},
           {"role": "button", "name": "相片／影片", "bounds": [640, 400, 677, 437], "enabled": True},
           {"role": "button", "name": "標註用戶", "bounds": [690, 400, 727, 437], "enabled": True},
           {"role": "button", "name": "下一頁", "bounds": [416, 470, 885, 510], "enabled": submit_enabled}]
    if author:
        els.append({"role": "text", "name": author, "bounds": [470, 180, 700, 205]})
    for i in range(fields - 1):
        els.append({"role": "edit", "name": "新增說明", "bounds": [416, 385 + i, 600, 398 + i], "value": ""})
    els += [dict(e) for e in extra]
    # Which dialog each control is INSIDE, as the reader marks it from the accessibility tree:
    # the composer (D1), and its header (D2) nested in it.
    for i, e in enumerate(els):
        if "dialogs" in e:
            continue
        e["dialogs"] = [] if i == 0 else ["D1"] if i == 1 or i > 3 else ["D1", "D2"]
    els[0]["runtime_id"], els[1]["runtime_id"] = "D1", "D2"
    return els


def looks(page=None, comp=None, url=REAL_PAGE_URL, url_after=None):
    page = REAL_PAGE_AS_PAGE if page is None else page
    behind = [e for e in page if e.get("name") != "在想些什麼？"]       # the entry is not read behind the open composer
    after = obs(url_after or url, behind + (composer() if comp is None else comp), "x")
    return obs(url, page, "x"), {**after, "containment": "ancestry"}


# ── the formal check ────────────────────────────────────────────────────────────
def test_the_bound_address_the_page_view_and_the_author_line_together_verify():
    got = pc.identity(*looks(), BOUND)
    assert got["status"] == pc.VERIFIED and got["reasons"] == []
    assert got["checks"] == {"address": "same_page", "named_signs": {"before": "unknown", "after": "unknown"},
                             "view_before": "page", "composer_open": True, "author_line": "page",
                             "author_candidates": 1, "inside_the_composer_known_by": "ancestry"}
    assert "person account" in got["not_read"]                      # what it does not claim


def test_a_name_alone_is_never_enough():
    before, after = looks()
    # the author line says the Page, but there is no bound address to check it against
    got = pc.identity(before, after, {**BOUND, "address": ""})
    assert got["status"] == pc.INSUFFICIENT and "no_bound_address" in got["reasons"]
    # ... or the bound address is another page / the home feed
    for other in ("https://www.facebook.com/profile.php?id=61500000000009", "https://www.facebook.com/"):
        got = pc.identity(before, after, {**BOUND, "address": other})
        assert got["status"] != pc.VERIFIED, other
    # ... or the screen is on another address although it shows the same name
    got = pc.identity(*looks(url="https://www.facebook.com/profile.php?id=61500000000009"), BOUND)
    assert got["status"] == pc.MISMATCH and got["reasons"] == ["not_on_the_bound_page"]
    # ... or the address changed between the two looks
    got = pc.identity(*looks(url_after="https://www.facebook.com/"), BOUND)
    assert got["status"] == pc.MISMATCH


def test_an_avatar_or_a_heading_with_the_name_is_not_the_author_line():
    page = [e for e in REAL_PAGE_AS_PAGE] + [b(f"{PAGE}的大頭貼照", "link")]
    got = pc.identity(*looks(page=page, comp=composer(author="")), BOUND)
    assert got["status"] == pc.INSUFFICIENT and got["reasons"] == ["author_line_none"]
    # the Page's name as the window's heading / in a button is not a `text` author line either
    comp = composer(author="", extra=[{"role": "heading", "name": PAGE, "bounds": [470, 180, 700, 205]},
                                      {"role": "button", "name": PAGE, "bounds": [470, 210, 700, 230]}])
    assert pc.identity(*looks(comp=comp), BOUND)["status"] == pc.INSUFFICIENT


def test_the_person_view_before_or_the_person_in_the_composer_is_a_mismatch():
    got = pc.identity(*looks(page=REAL_PAGE_AS_PERSON), BOUND)
    assert got["status"] == pc.MISMATCH and "acting_as_person" in got["reasons"]
    got = pc.identity(*looks(comp=composer(author=ME)), BOUND)
    assert got["status"] == pc.MISMATCH and got["reasons"] == ["composer_names_another"]
    named = composer(extra=[b(f"在想些什麼，{ME}？")])                # the existing named-identity rule decides
    got = pc.identity(*looks(comp=named), BOUND)
    assert got["status"] == pc.MISMATCH and "another_identity_named" in got["reasons"]


def test_missing_evidence_is_insufficient_never_verified():
    before, _ = looks()
    assert pc.identity(before, obs(REAL_PAGE_URL, REAL_PAGE_AS_PAGE, "x"), BOUND)["reasons"] == ["composer_not_open"]
    unclear = [e for e in REAL_PAGE_AS_PAGE if e["name"] != "在想些什麼？"]     # no entry, no switch: nothing either way
    got = pc.identity(*looks(page=unclear), BOUND)
    assert got["status"] == pc.INSUFFICIENT and "page_view_not_seen" in got["reasons"]
    two = composer(author="", extra=[{"role": "text", "name": "公開", "bounds": [470, 180, 520, 200]},
                                     {"role": "text", "name": "任何人", "bounds": [530, 180, 600, 200]}])
    assert pc.identity(*looks(comp=two), BOUND)["reasons"] == ["author_line_ambiguous"]
    assert pc.identity(*looks(), {**BOUND, "name": ""})["status"] == pc.INSUFFICIENT
    assert pc.identity(*looks(), {**BOUND, "platform": "instagram"})["reasons"] == ["no_rule_for_this_destination"]
    assert pc.identity(*looks(), {**BOUND, "kind": "profile"})["status"] == pc.INSUFFICIENT


def test_what_was_typed_and_the_windows_title_are_not_author_lines():
    typed = composer(author="", box_value=PAGE, extra=[{"role": "text", "name": PAGE, "bounds": [430, 250, 700, 275]}])
    assert pc.author(typed, PAGE)["status"] == "none"                # the Page's name typed INTO the field proves nothing
    titled = composer(author="", extra=[{"role": "text", "name": "建立貼文", "bounds": [560, 165, 740, 178]}])
    assert pc.author(titled, PAGE)["status"] == "none"
    assert pc.author(composer(), PAGE.replace("（", " （"))["status"] == "page"   # spacing aside, the same name


def test_this_module_cannot_act():
    src = Path(pc.__file__).read_text(encoding="utf-8")
    for forbidden in ("dispatch", "registry", "browser_click", "browser_type", "send_text", "keyboard", "mouse",
                      "urllib", "httpx", "requests", "Invoke"):
        assert forbidden not in src, forbidden


# ── the one field, where the text is, and the buttons as they are ────────────────
def _with_refs(els):
    return [{**e, "ref": f"r{i}"} for i, e in enumerate(els)]


def test_the_one_field_of_the_composer_or_no_target_at_all():
    got = pc.box(_with_refs(composer()))
    assert got["status"] == "found" and got["element"]["name"] == "在想些什麼？"
    assert pc.box(_with_refs(composer(fields=2)))["status"] == "several"
    assert pc.box(composer())["status"] == "none"                    # a field with no reference is not a target
    assert pc.box(_with_refs(REAL_PAGE_AS_PAGE))["status"] == "no_composer"
    search = _with_refs(REAL_PAGE_AS_PAGE + [{"role": "combobox", "name": "搜尋 Facebook", "bounds": [0, 0, 200, 30]}])
    assert pc.box(search)["status"] == "no_composer"                 # a field outside a composer is never one


def test_where_the_text_is_after_typing():
    assert pc.fill_state(_with_refs(composer(box_value=DRAFT)), DRAFT)["verdict"] == "in_the_box"
    assert pc.fill_state(_with_refs(composer(box_value="")), DRAFT)["verdict"] == "not_in_the_box"
    assert pc.fill_state(_with_refs(composer(box_value="別的字")), DRAFT)["verdict"] == "not_in_the_box"
    nodes = composer()
    for e in nodes:
        e.pop("value", None)
    assert pc.fill_state(_with_refs(nodes), DRAFT)["verdict"] == "unreadable"
    inside = nodes + [{"role": "text", "name": DRAFT, "bounds": [430, 250, 800, 275]}]
    assert pc.fill_state(_with_refs(inside), DRAFT)["verdict"] == "in_the_box"       # read from what lies inside the field
    wrong = composer() + [{"role": "combobox", "name": "搜尋 Facebook", "bounds": [0, 0, 200, 30], "value": DRAFT}]
    got = pc.fill_state(_with_refs(wrong), DRAFT)
    assert got["verdict"] == "in_another_field" and got["elsewhere"] == 1
    both = composer(box_value=DRAFT) + [{"role": "edit", "name": "留言", "bounds": [0, 600, 300, 640], "value": DRAFT}]
    assert pc.fill_state(_with_refs(both), DRAFT)["verdict"] == "in_another_field"
    assert pc.fill_state(_with_refs(REAL_PAGE_AS_PAGE), DRAFT)["verdict"] == "no_box"


def test_the_text_read_back_must_be_exactly_the_text():
    exact = pc.fill_state(_with_refs(composer(box_value=DRAFT)), DRAFT)
    assert exact["verdict"] == "in_the_box" and exact["exact_match"] is True
    assert exact["characters_read"] == exact["characters_expected"] == len(DRAFT)
    # what an editor adds by itself is not a difference: a line end, zero-width marks, a no-break space
    for held in (DRAFT + chr(10), chr(0x200B) + DRAFT + chr(0xFEFF), "  " + DRAFT + chr(13) + chr(10),
                 DRAFT.replace("，", "，" + chr(0x200D))):
        assert pc.fill_state(_with_refs(composer(box_value=held)), DRAFT)["verdict"] == "in_the_box", repr(held)
    spaced = "hello world"
    assert pc.fill_state(_with_refs(composer(box_value="hello" + chr(0xA0) + "world")), spaced)["exact_match"] is True
    # anything else is: one character more, one less, another character, the text twice, other words around it
    for held in (DRAFT + "！", DRAFT[:-1], DRAFT.replace("測試", "測驗"), DRAFT + DRAFT, "之前留下的字" + DRAFT,
                 DRAFT.replace("，", ",")):
        got = pc.fill_state(_with_refs(composer(box_value=held)), DRAFT)
        assert got["verdict"] in ("in_the_box_with_other_text", "not_in_the_box"), (held, got)
        assert got["exact_match"] is False
    assert pc.fill_state(_with_refs(composer(box_value=DRAFT + DRAFT)), DRAFT)["verdict"] == "in_the_box_with_other_text"
    assert pc.fill_state(_with_refs(composer(box_value="hello  world")), spaced)["exact_match"] is False   # two spaces are not one


def test_a_fill_that_left_more_than_the_text_is_held_and_said():
    def doubled(sc):
        for e in sc.comp:
            if e["role"] == "edit":
                e["value"] = DRAFT + DRAFT

    screen = Screen(after_typing=doubled)
    out = _run(screen)
    assert out["state"] == "held" and out["hold_reasons"] == ["fill_in_the_box_with_other_text"]
    assert [t for t, _ in screen.acted()] == ["browser_click", "browser_type"]       # nothing is pressed to put it right
    assert out["findings"][-1]["composer"]["text"]["exact_match"] is False


def test_a_refusal_by_the_runtimes_own_guards_ends_with_nothing_else_done():
    """Phase 0's guards sit below this flow (a paused platform, a verification seen right before
    acting): when the typing call is refused by them, the session reads the screen, says the
    text is not there, and does nothing more."""
    screen = Screen(lands="nowhere")
    real = screen.dispatch

    def refusing(tool, args):
        if tool == "browser_type":
            screen.calls.append((tool, dict(args)))
            return results.fail("social_account_paused", "這個平台的自動操作已暫停")
        return real(tool, args)

    screen.dispatch = refusing
    out = _run(screen)
    assert out["state"] == "held" and out["hold_reasons"] == ["fill_not_in_the_box"]
    assert out["fill"]["tool_success"] is False and out["fill"]["tool_error"] == "social_account_paused"
    assert [t for t, _ in screen.acted()] == ["browser_click", "browser_type"]


def test_the_buttons_are_read_with_their_state_and_carry_nothing_to_press_them_with():
    got = pc.state(_with_refs(composer(box_value=DRAFT, submit_enabled=True,
                                       extra=[{"role": "button", "name": f"以 {PAGE} 身分", "bounds": [416, 440, 600, 460]}])),
                   [PAGE, ME], DRAFT)
    assert got["open"] is True and got["size"] == [501, 429] and got["pressed_by_this_look"] is False
    assert got["submit_buttons"] == [{"label": "下一頁", "enabled": True}]
    kinds = {x["label"]: x["kind"] for x in got["buttons"]}
    assert kinds["關閉"] == "close" and kinds["相片／影片"] == "other" and kinds["下一頁"] == "next"
    text = json.dumps(got, ensure_ascii=False)
    assert PAGE not in text and DRAFT not in text and '"ref"' not in text
    off = pc.state(_with_refs(composer()), [PAGE], "")
    assert off["submit_buttons"] == [{"label": "下一頁", "enabled": False}] and "text" not in off


# ── 「只填文字、不發布」 in a session ─────────────────────────────────────────────────
@pytest.fixture(autouse=True)
def _own_data(tmp_path, monkeypatch):
    monkeypatch.setattr(observation, "_dir", lambda: tmp_path)
    monkeypatch.setenv(observation.REAL_ENV, "1")
    monkeypatch.setattr(rr, "_window_we_work_in", lambda: {"window_handle": "77"})
    monkeypatch.setattr(identity, "remember_pages", lambda *a, **k: None)


def _grant(level="fill_draft", acks=None, draft=DRAFT, **kw):
    args = dict(platform="facebook", kind="page", destination_name=PAGE, url=REAL_PAGE_URL, identity=PAGE,
                minutes=10, level=level, account_kind=observation.PERSONAL, where=observation.OWNER_TAB,
                manager_account=ME, draft_text=draft,
                acknowledged=list(acks if acks is not None else observation.PERSONAL_PAGE_FILL_ACKS))
    args.update(kw)
    return observation.grant(**args)


class Screen:
    """The owner's tab. A press of the entry opens the composer; typing puts the text where
    `lands` says; Esc closes the composer. Everything done is kept in `calls`."""

    def __init__(self, page=None, comp=None, lands="box", readable=True, after_typing=None):
        self.page = REAL_PAGE_AS_PAGE if page is None else page
        self.comp = composer() if comp is None else comp
        self.lands, self.readable, self.after_typing = lands, readable, after_typing
        self.open, self.tab_url, self.containment = False, REAL_PAGE_URL, "ancestry"
        self.calls: list[tuple[str, dict]] = []
        self.search = {"role": "combobox", "name": "搜尋 Facebook", "bounds": [0, 0, 200, 30], "value": ""}

    def elements(self):
        page = [e for e in self.page if not (self.open and e.get("name") == "在想些什麼？")]
        els = [self.search] + list(page) + (list(self.comp) if self.open else [])
        out = []
        for i, e in enumerate(els):
            e = {**e, "ref": f"r{i}", "bounds": e.get("bounds") or [10, 600 + 3 * i, 300, 602 + 3 * i]}
            if not self.readable and e["role"] == "edit":
                e.pop("value", None)
            out.append(e)
        return out

    def dispatch(self, tool, args):
        self.calls.append((tool, dict(args)))
        if tool == "browser_click":
            self.open = True
        elif tool == "browser_press_key":
            self.open = False
        elif tool == "browser_type":
            if self.lands == "box":
                for e in self.comp:
                    if e["role"] == "edit" and e["name"] == "在想些什麼？":
                        e["value"] = args["text"]
                    if e["name"] == "下一頁":
                        e["enabled"] = True
            elif self.lands == "search":
                self.search["value"] = args["text"]
            if self.after_typing:
                self.after_typing(self)
        return results.ok("", {})

    def acted(self):
        return [(t, a) for t, a in self.calls if t not in ("browser_snapshot", "browser_read_page")]


def _run(screen, consent=None, after_look=None):
    consent = consent or _grant()
    s = observation.start(consent["id"])
    n = [0]

    @contextlib.contextmanager
    def window():
        yield {"ok": True, "handle": "77", "tab_id": "1.1"}

    def observe(guard, handle, c, evidence, step):
        guard("browser_snapshot", {})
        guard("browser_read_page", {})
        n[0] += 1
        out = {**obs(REAL_PAGE_URL, screen.elements(), "x"), "containment": screen.containment}
        if after_look:
            after_look(n[0], screen)
        return out

    return observation.run(s["id"], dispatch=screen.dispatch, window=window, observe=observe,
                           tab_now=lambda h: {"tab_id": "1.1", "url": screen.tab_url, "reason": ""})


def test_the_text_goes_into_the_composers_field_once_and_nothing_is_pressed():
    screen = Screen()
    out = _run(screen)
    assert out["state"] == "finished", out["hold_reasons"]
    assert out["done"] == observation.OWNER_TAB_FILL_STEPS
    acted = screen.acted()
    assert [t for t, _ in acted] == ["browser_click", "browser_type"]          # the entry, then the one fill: no key at all
    box = next(e for e in screen.elements() if e["role"] == "edit")
    assert acted[1][1] == {"target_ref": box["ref"], "text": DRAFT}
    assert out["page_identity"]["status"] == "verified"
    filled = out["findings"][-1]
    assert filled["step"] == "look_filled" and filled["composer"]["text"]["verdict"] == "in_the_box"
    assert filled["composer"]["submit_buttons"] == [{"label": "下一頁", "enabled": True}]   # read, as it is
    assert filled["composer"]["pressed_by_this_look"] is False and filled["page_identity"]["status"] == "verified"
    assert out["left_on_screen"] == "the_draft_is_in_the_composer_not_published_nothing_was_pressed"
    assert out["fill"]["characters"] == len(DRAFT) and out["refused"] == []
    assert DRAFT not in json.dumps(out, ensure_ascii=False)                 # the words themselves are not kept in the record
    assert PAGE not in json.dumps(out["findings"], ensure_ascii=False)


def test_nothing_is_typed_unless_the_page_identity_is_verified():
    for comp, reason in ((composer(author=ME), "composer_names_another"), (composer(author=""), "author_line_none")):
        screen = Screen(comp=comp)
        out = _run(screen)
        assert out["state"] == "held" and reason in out["hold_reasons"], out["hold_reasons"]
        assert out["hold_reasons"][0].startswith("page_identity_")
        assert [t for t, _ in screen.acted()] == ["browser_click", "browser_press_key"]   # opened by us, closed by us
        assert screen.open is False and "fill" not in out
    person = Screen(page=REAL_PAGE_AS_PERSON)
    out = _run(person)
    assert out["hold_reasons"] == ["acting_as_person"] and person.acted() == []


def test_no_single_field_means_no_typing_and_no_looking_for_one_by_clicking():
    screen = Screen(comp=composer(fields=2))
    out = _run(screen)
    assert out["state"] == "held" and out["hold_reasons"] == ["composer_box_several"]
    assert [t for t, _ in screen.acted()] == ["browser_click", "browser_press_key"]
    assert "fill" not in out


def test_text_that_landed_elsewhere_or_cannot_be_read_back_is_said_and_no_key_follows():
    for lands, readable, reason in (("search", True, "fill_in_another_field"), ("nowhere", True, "fill_not_in_the_box"),
                                    ("box", False, "fill_unreadable")):
        screen = Screen(lands=lands, readable=readable)
        out = _run(screen)
        assert out["state"] == "held" and out["hold_reasons"] == [reason], (lands, out["hold_reasons"])
        assert [t for t, _ in screen.acted()] == ["browser_click", "browser_type"]      # nothing after the fill
        assert out["left_on_screen"] and "composer_closed_on_hold" not in out


def test_a_wall_or_a_changed_screen_after_typing_stops_with_no_key():
    def wall(sc):
        sc.comp.extend([{"role": "edit", "name": "密碼", "bounds": [420, 300, 880, 330]},
                        {"role": "button", "name": "登入", "bounds": [420, 340, 880, 370]}])

    screen = Screen(after_typing=wall)
    out = _run(screen)
    assert out["state"] == "held" and any(r.startswith("needs_owner") for r in out["hold_reasons"])
    assert [t for t, _ in screen.acted()] == ["browser_click", "browser_type"]

    def author_gone(sc):
        sc.comp[:] = [e for e in sc.comp if e.get("name") != PAGE]

    screen = Screen(after_typing=author_gone)
    out = _run(screen)
    assert out["state"] == "held" and out["hold_reasons"][0] == "screen_changed_after_fill"
    assert [t for t, _ in screen.acted()] == ["browser_click", "browser_type"]


def test_the_tab_changing_before_the_fill_means_nothing_is_typed():
    screen = Screen()

    def away(n, sc):
        if n == 2:
            sc.tab_url = "https://mail.example/"

    out = _run(screen, after_look=away)
    assert out["state"] == "held" and out["hold_reasons"] == ["not_the_approved_page"]
    assert [t for t, _ in screen.acted()] == ["browser_click"]


def test_the_guard_types_only_that_text_into_that_field_once_and_then_only_reads():
    def guard():
        g = draft_fill.FillGuard(lambda t, a: results.ok("", {}), host="facebook.com", level="fill_draft",
                                 exact_url=REAL_PAGE_URL, may_open=False, before_read=lambda: "")
        g.allow_fill("r7", DRAFT)
        return g

    for args in ({"target_ref": "r7", "text": DRAFT + "！"}, {"target_ref": "r8", "text": DRAFT}, {"text": DRAFT},
                 {"target_ref": "r7", "text": DRAFT, "submit": True}):
        with pytest.raises(observation.ActionRefused):
            guard()("browser_type", args)
    g = guard()
    g("browser_type", {"target_ref": "r7", "text": DRAFT})
    for tool, args in (("browser_type", {"target_ref": "r7", "text": DRAFT}), ("browser_press_key", {"key": "Escape"}),
                       ("browser_press_key", {"key": "Enter"}), ("browser_click", {"target_ref": "r7"}),
                       ("browser_commit_action", {}), ("browser_open_new_tab", {"url": REAL_PAGE_URL})):
        with pytest.raises(observation.ActionRefused):
            g(tool, args)
    g("browser_snapshot", {})                                           # reading goes on
    with pytest.raises(observation.ActionRefused):
        g.allow_fill("r7", DRAFT)                                       # never a second fill
    look = draft_fill.FillGuard(lambda t, a: results.ok("", {}), host="facebook.com",
                                level="look_and_open_composer", exact_url=REAL_PAGE_URL)
    with pytest.raises(observation.ActionRefused):
        look.allow_fill("r7", DRAFT)                                    # not at any other level
    with pytest.raises(observation.ActionRefused):
        look("browser_type", {"target_ref": "r7", "text": DRAFT})
    plain = observation.ReadOnlyGuard(lambda t, a: results.ok("", {}), host="facebook.com", level="fill_draft",
                                      exact_url=REAL_PAGE_URL)
    assert not hasattr(plain, "allow_fill")                             # the read-only guard cannot type at any level
    with pytest.raises(observation.ActionRefused):
        plain("browser_type", {"target_ref": "r7", "text": DRAFT})


def test_the_read_only_module_itself_still_cannot_type_and_the_fill_module_cannot_publish():
    watch = Path(observation.__file__).read_text(encoding="utf-8")
    assert "browser_type" not in watch and "allow_fill" not in watch
    fill = Path(draft_fill.__file__).read_text(encoding="utf-8")
    code = fill.split(chr(34) * 3, 2)[2]                                # after the module's own description
    for forbidden in ("browser_commit_action", "browser_upload_file", "browser_click", "browser_press_key", "Enter"):
        assert forbidden not in code, forbidden


# ── the consent ────────────────────────────────────────────────────────────────
def test_filling_needs_its_own_acknowledgement_and_the_owners_own_one_line_text():
    c = _grant()
    assert c["level"] == "fill_draft" and c["draft_text"] == DRAFT and "fill_draft_once" in c["acknowledged"]
    assert observation.consent_problem(c) == "" and observation._steps_for(c) == observation.OWNER_TAB_FILL_STEPS
    with pytest.raises(ValueError, match="還沒勾選"):
        _grant(acks=observation.PERSONAL_PAGE_COMPOSER_ACKS)
    for bad in ("", "   ", "有" + chr(9) + "定位", "字" * (observation.DRAFT_MAX_CHARS + 1)):
        with pytest.raises(ValueError):
            _grant(draft=bad)
    assert observation.consent_problem({**c, "draft_text": ""})
    assert observation.consent_problem({**c, "acknowledged": list(observation.PERSONAL_PAGE_COMPOSER_ACKS)})


def test_where_filling_is_allowed_at_all():
    local = observation.grant(platform="facebook", kind="page", destination_name=PAGE, url="http://127.0.0.1:9/p",
                              identity=PAGE, level="fill_draft", draft_text=DRAFT,
                              acknowledged=list(observation.TEST_FILL_ACKS))
    assert observation.consent_problem(local) == "" and observation._steps_for(local) == observation.STEPS["fill_draft"]
    with pytest.raises(ValueError, match="還不能填文字"):                 # a test account on a real site: only looked at
        observation.grant(platform="facebook", kind="page", destination_name=PAGE, url=REAL_PAGE_URL, identity=PAGE,
                          level="fill_draft", draft_text=DRAFT, acknowledged=list(observation.TEST_FILL_ACKS))
    with pytest.raises(ValueError, match="只看畫面"):                     # the two fixed personal pages: only looked at
        observation.grant(platform="facebook", kind="profile", destination_name="x", identity=ME,
                          url="https://www.facebook.com/pages/creation/", level="fill_draft", draft_text=DRAFT,
                          acknowledged=list(observation.PERSONAL_PAGE_FILL_ACKS), account_kind=observation.PERSONAL)
    with pytest.raises(ValueError, match="你自己開的 Chrome 分頁"):
        _grant(where=observation.OWN_PROFILE)


# ── from the first real fill-only run (2026-12-09) ─────────────────────────────────
def test_a_second_session_is_refused_while_one_is_running():
    """「開始」 was pressed for two consents and two sessions worked on one tab at once."""
    first, second = Screen(), Screen()
    c2 = _grant()
    s2 = observation.start(c2["id"])
    seen = {}

    def start_the_other(n, sc):
        if n == 1 and "other" not in seen:
            @contextlib.contextmanager
            def window():
                yield {"ok": True, "handle": "77", "tab_id": "1.1"}

            seen["other"] = observation.run(s2["id"], dispatch=second.dispatch, window=window,
                                            observe=lambda *a: {**obs(REAL_PAGE_URL, second.elements(), "x"),
                                                                "containment": "ancestry"},
                                            tab_now=lambda h: {"tab_id": "1.1", "url": REAL_PAGE_URL, "reason": ""})

    out = _run(first, after_look=start_the_other)
    assert seen["other"]["state"] == "refused" and seen["other"]["hold_reasons"] == ["another_session_is_running"]
    assert second.calls == []                                           # nothing opened, read or pressed by it
    assert out["state"] == "finished"                                   # the first one is not disturbed
    again = _run(Screen())                                              # and afterwards the next one may run
    assert again["state"] == "finished"


def test_why_the_runtime_refused_the_fill_is_kept_as_kinds():
    screen = Screen(lands="nowhere")
    real = screen.dispatch

    def refusing(tool, args):
        if tool == "browser_type":
            screen.calls.append((tool, dict(args)))
            return results.fail("editable_target_not_available", "網頁欄位沒有成功接收文字",
                                data={"reason": "blocked_by_dialog", "blocked_by": "某個人的對話框"})
        return real(tool, args)

    screen.dispatch = refusing
    out = _run(screen)
    assert out["fill"]["tool_error"] == "editable_target_not_available"
    assert out["fill"]["refused_because"] == {"reason": "blocked_by_dialog", "blocked_by_a_dialog": True}
    assert "某個人" not in json.dumps(out, ensure_ascii=False)             # what was in the way: its kind, never its words


# ── what is IN the composer, by the tree - not what lies under its box ────────────────────
BEHIND = [{"role": "text", "name": PAGE, "bounds": [470, 440, 700, 462]},            # the Page's name on its own page
          {"role": "button", "name": "撰寫歡迎貼文", "bounds": [300, 320, 731, 365]},
          {"role": "button", "name": "連結 WhatsApp 帳號", "bounds": [300, 392, 731, 437]}]


def test_the_pages_own_name_behind_the_composer_is_not_its_author_line():
    """The first real fill (2026-12-09): controls of the page BEHIND the open composer lay under
    its box and were counted as inside it - 3 author candidates where the composer had 1."""
    comp = composer(author=ME)                                       # the composer itself names the PERSON
    after = {**obs(REAL_PAGE_URL, BEHIND + comp, "x"), "containment": "ancestry"}
    before = obs(REAL_PAGE_URL, REAL_PAGE_AS_PAGE, "x")
    got = pc.identity(before, after, BOUND)
    assert got["status"] == pc.MISMATCH and got["reasons"] == ["composer_names_another"]
    assert got["checks"]["author_candidates"] == 1                    # only what is IN the composer
    # by position the same screen would have passed: the Page's name behind it reads as the author
    unmarked = [{k: v for k, v in e.items() if k != "dialogs"} for e in BEHIND + comp]
    assert pc.author(unmarked, PAGE)["status"] == "page" and pc.author(unmarked, PAGE)["containment"] == "position"
    none = {**obs(REAL_PAGE_URL, BEHIND + composer(author=""), "x"), "containment": "ancestry"}
    assert pc.identity(before, none, BOUND)["reasons"] == ["author_line_none"]


def test_without_the_tree_nothing_is_verified_and_nothing_is_a_target():
    before, after = looks()
    by_box = {**after, "containment": "position",
              "elements": [{k: v for k, v in e.items() if k != "dialogs"} for e in after["elements"]]}
    got = pc.identity(before, by_box, BOUND)
    assert got["status"] == pc.INSUFFICIENT and got["reasons"] == ["containment_not_read"]
    assert got["checks"]["inside_the_composer_known_by"] == "position"
    assert pc.box(_with_refs(by_box["elements"]), "position")["status"] == "containment_not_read"
    assert pc.fill_state(_with_refs(by_box["elements"]), DRAFT, "position")["verdict"] == "no_box"
    screen = Screen()
    screen.containment = "position"
    for e in screen.comp:
        e.pop("dialogs", None)
    out = _run(screen)
    assert out["state"] == "held" and out["hold_reasons"][0] == "page_identity_insufficient"
    assert "containment_not_read" in out["hold_reasons"] and "fill" not in out
    assert [t for t, _ in screen.acted()] == ["browser_click", "browser_press_key"]   # nothing typed


def test_the_composers_buttons_are_only_the_ones_in_it():
    got = pc.state(_with_refs(BEHIND + composer()), [PAGE], "", "ancestry")
    labels = [x["label"] for x in got["buttons"]]
    assert "撰寫歡迎貼文" not in labels and "連結 WhatsApp 帳號" not in labels
    assert got["controls_inside"]["button"] == 4 and got["inside_known_by"] == "ancestry"
    assert pc.box(_with_refs(BEHIND + composer()), "ancestry")["status"] == "found"


def test_a_read_marks_each_control_with_the_dialogs_it_is_inside(monkeypatch):
    from app.browser import windows_uia_bridge as bridge

    els = [{"role": "window", "name": "建立貼文", "runtime_id": "D1"}, {"role": "edit", "name": "在想些什麼？", "runtime_id": "7"},
           {"role": "button", "name": "關閉", "runtime_id": "8"}, {"role": "text", "name": PAGE, "runtime_id": "9"},
           {"role": "button", "name": "沒有識別碼的"}]
    monkeypatch.setattr(bridge, "dialog_membership", lambda h: {"available": True, "dialogs": [
        {"runtime_id": "D1", "members": ["D2", "7", "8"], "inside": []},
        {"runtime_id": "D2", "members": ["8"], "inside": ["D1"]}]})
    marked, how = observation._with_dialog_membership("77", els)
    assert how == "ancestry"
    by = {e["name"]: e.get("dialogs") for e in marked}
    assert by["在想些什麼？"] == ["D1"] and by["關閉"] == ["D1", "D2"]
    assert by[PAGE] is None and by["沒有識別碼的"] is None            # behind the dialog / not told apart: not in it
    monkeypatch.setattr(bridge, "dialog_membership", lambda h: {"available": False, "reason": "no_root"})
    same, how = observation._with_dialog_membership("77", els)
    assert how == "position" and same == els                           # not read is said, never guessed


def test_the_field_check_asks_the_fills_own_question_without_filling(monkeypatch):
    from app.social import observation_record

    asked = []

    def fake(handle, target):
        asked.append((handle, target.get("role"), target.get("name")))
        return {"found": True, "ok": False, "reason": "blocked_by_dialog", "on_top_state": "", "dialogs_open": 2,
                "dialogs": [{"size": [501, 429], "contains_it": True, "inside_one_that_contains_it": False},
                            {"size": [501, 61], "contains_it": False, "inside_one_that_contains_it": True}],
                "name_of_something": PAGE}

    monkeypatch.setitem(observation_record.FIELD_CHECK, "fn", fake)
    _, after = looks()
    after = {**after, "elements": _with_refs(after["elements"])}
    got = observation_record.field_check("77", after)
    assert asked == [("77", "edit", "在想些什麼？")]
    assert got["asked"] is True and got["ok"] is False and got["reason"] == "blocked_by_dialog"
    assert got["dialogs"][1] == {"size": [501, 61], "contains_it": False, "inside_one_that_contains_it": True,
                                 "title_kind": "none"}
    assert PAGE not in json.dumps(got, ensure_ascii=False)             # only the kinds it was asked to keep
    none = observation_record.field_check("77", obs(REAL_PAGE_URL, REAL_PAGE_AS_PAGE, "x"))
    assert none == {"asked": False, "box": "no_composer"} and len(asked) == 1


def test_the_bridge_says_which_dialog_is_inside_which(monkeypatch):
    from app.browser import windows_uia_bridge as bridge

    class Node:
        def __init__(self, rid, kids=()):
            self.rid, self.kids = rid, list(kids)

        def FindAll(self, scope, cond):
            flat = []

            def walk(n):
                for k in n.kids:
                    flat.append(k)
                    walk(k)

            walk(self)

            class Found:
                Length = len(flat)

                @staticmethod
                def GetElement(i):
                    return flat[i]

            return Found

    header = Node("D2", [Node("8")])
    outer = Node("D1", [header, Node("7")])

    class Uia:
        def ElementFromHandle(self, h):
            return object()

        def CreateTrueCondition(self):
            return None

    monkeypatch.setattr(bridge, "full_tree_available", lambda: True)
    monkeypatch.setattr(bridge, "_uia", lambda: Uia())
    monkeypatch.setattr(bridge, "_open_dialogs", lambda iuia, root: [outer, header])
    monkeypatch.setattr(bridge, "_runtime_id_of", lambda n: n.rid)
    monkeypatch.setattr(bridge, "_element_bounds", lambda n: [0, 0, 10, 10])
    got = bridge.dialog_membership("77")
    assert got["available"] is True
    rows = {d["runtime_id"]: d for d in got["dialogs"]}
    assert rows["D1"]["members"] == ["D2", "8", "7"] and rows["D1"]["inside"] == []
    assert rows["D2"]["members"] == ["8"] and rows["D2"]["inside"] == ["D1"]
    monkeypatch.setattr(bridge, "_open_dialogs", lambda iuia, root: [Node("")])
    assert bridge.dialog_membership("77") == {"available": False, "reason": "dialog_without_identity"}


def test_the_field_check_keeps_a_dialogs_title_only_as_its_kind_and_the_fields_parents(monkeypatch):
    from app.social import observation_record

    def fake(handle, target):
        return {"found": True, "ok": False, "reason": "blocked_by_dialog", "dialogs_open": 2,
                "dialogs": [{"size": [501, 429], "contains_it": True, "inside_one_that_contains_it": False,
                             "is_the_blocker": False, "name": "建立貼文"},
                            {"size": [501, 61], "contains_it": False, "inside_one_that_contains_it": True,
                             "is_the_blocker": True, "name": PAGE}],
                "ancestors": [{"kind": "group", "size": [460, 40], "is_dialog": False},
                              {"kind": "window", "size": [501, 429], "is_dialog": True},
                              {"kind": "document", "size": [1900, 950], "is_dialog": False}]}

    monkeypatch.setitem(observation_record.FIELD_CHECK, "fn", fake)
    _, after = looks()
    after = {**after, "elements": _with_refs(after["elements"])}
    got = observation_record.field_check("77", after)
    assert [d["title_kind"] for d in got["dialogs"]] == ["composer_title", "other"]
    assert all("name" not in d for d in got["dialogs"]) and PAGE not in json.dumps(got, ensure_ascii=False)
    assert got["dialogs"][1]["is_the_blocker"] is True and got["ancestors"][1]["is_dialog"] is True
    assert got["field_inside_windows"] == len(next(e for e in after["elements"] if e["role"] == "edit")["dialogs"])


def test_the_bridge_names_the_blocker_by_the_dialog_rules_own_order_and_walks_the_fields_parents(monkeypatch):
    from app.browser import windows_uia_bridge as bridge

    class Node:
        def __init__(self, kind, parent=None, dialog=False, name="", box=(0, 0, 10, 10)):
            self.CurrentControlType = {"edit": 50004, "group": 50026, "window": 50032, "document": 50030}[kind]
            self.parent, self.dialog, self.CurrentName, self.box = parent, dialog, name, list(box)

        def GetCurrentPropertyValue(self, pid):
            return self.dialog

    doc = Node("document", box=(0, 0, 1900, 950))
    outer = Node("window", doc, True, "建立貼文", (0, 0, 501, 429))
    header = Node("window", outer, True, "建立貼文", (0, 0, 501, 61))
    group = Node("group", outer, box=(0, 0, 460, 40))
    field = Node("edit", group, box=(0, 0, 400, 30))

    class Walker:
        @staticmethod
        def GetParentElement(n):
            return n.parent

    class Uia:
        RawViewWalker = Walker

        def ElementFromHandle(self, h):
            return doc

        @staticmethod
        def CompareElements(a, b):
            return a is b

    def within(iuia, el, container):
        n = el
        while n is not None:
            if n is container:
                return True
            n = n.parent
        return False

    monkeypatch.setattr(bridge, "full_tree_available", lambda: True)
    monkeypatch.setattr(bridge, "_uia", lambda: Uia())
    monkeypatch.setattr(bridge, "_locate", lambda iuia, root, **k: {"ok": True, "element": field})
    monkeypatch.setattr(bridge, "interaction_check",
                        lambda iuia, el, h, name="": {"ok": True, "reason": ""})
    monkeypatch.setattr(bridge, "_open_dialogs", lambda iuia, root: [outer, header])
    monkeypatch.setattr(bridge, "_within", within)
    monkeypatch.setattr(bridge, "_element_bounds", lambda n: n.box)
    got = bridge.why_not_actable("77", {"role": "edit", "name": "在想些什麼？", "bounds": [0, 0, 400, 30]})
    assert got["ok"] and got["dialogs_open"] == 2
    # Option A (2026-12-13): the composer's own header, nested inside the composer that holds
    # the field, is no longer the blocker (it was before, and every fill was refused).
    assert [d["is_the_blocker"] for d in got["dialogs"]] == [False, False]
    assert got["dialogs"][1]["inside_one_that_contains_it"] is True and got["dialogs"][1]["size"] == [501, 61]
    assert [a["kind"] for a in got["ancestors"]] == ["group", "window", "document"]
    assert [a["is_dialog"] for a in got["ancestors"]] == [False, True, False]
