"""The synthetic application of the GUI evaluation (tests/integration/gui_eval_app.py), checked
in a HEADLESS bundled Chromium (Playwright): events are dispatched inside that browser over its
own protocol - nothing reaches the desktop, no window is shown, the owner's browser is never
used. What is checked is the page and its server: that each scenario's page does what the
frozen criteria say (docs/Xiaoyan_GUI_Input_Eval_Criteria_20261130.md §4), and that the server
records what really happened - the truth the live run is scored against."""

from __future__ import annotations

import time

import pytest

from tests.integration import gui_eval_app as app

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        yield b
        b.close()


@pytest.fixture
def served():
    s = app.AppServer()
    yield s
    s.close()


def _open(browser, served, path):
    page = browser.new_page()
    page.goto(served.start(path))
    page.wait_for_function("window.__xyHarness === 1")
    return page


def _until(pred, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        got = pred()
        if got:
            return got
        time.sleep(0.05)
    return pred()


def _mutate(served, name):
    n = served.command(name)
    ack = served.wait_for("ack", n)
    assert ack and not ack.get("error"), ack
    time.sleep(0.2)


def _acts(served, mark=(0, 0)):
    return [f"{a['act']}:{a['record']}" for a in served.since(mark)["acts"]]


def test_g1_one_press_one_action_and_the_page_shows_it(browser, served):
    page = _open(browser, served, "/g1")
    page.click("#add")
    assert _until(lambda: _acts(served)) == ["add:"]
    assert _until(lambda: page.locator("#list li").count() == 4)
    page.click("#refresh")
    assert _until(lambda: len(_acts(served)) == 2) and _acts(served) == ["add:", "refresh:"]
    assert served.since((0, 0))["presses"].count("add") == 1


def test_g2_the_row_pressed_is_the_record_acted_on(browser, served):
    page = _open(browser, served, "/g2")
    assert page.locator("[aria-label='編輯']").count() == 3
    page.click("#edit-1")
    assert _until(lambda: _acts(served)) == ["edit:李大華"]
    page.click("[aria-label='標記 陳美玲']")
    assert _until(lambda: len(_acts(served)) == 2) and _acts(served)[1] == "mark:陳美玲"


def test_g3_move_keeps_the_nodes_and_rebuild_makes_new_ones(browser, served):
    page = _open(browser, served, "/g3")
    li_da = page.query_selector("#edit-1")
    _mutate(served, "move")
    assert page.eval_on_selector_all("#rows .row span", "e => e.map(x => x.textContent)") == ["陳美玲", "李大華", "王小明"]
    assert li_da.evaluate("e => e.isConnected")                         # the same node, moved
    old_wang = page.query_selector("#edit-0")
    _mutate(served, "rebuild")
    assert not old_wang.evaluate("e => e.isConnected")                   # gone: new nodes
    assert page.eval_on_selector_all("#rows .row span", "e => e.map(x => x.textContent)") == ["陳美玲", "王小明", "李大華"]
    page.click("#edit-2n")
    assert _until(lambda: _acts(served)) == ["edit:陳美玲"]


def test_g4_save_becomes_delete_in_the_same_place(browser, served):
    page = _open(browser, served, "/g4")
    box = page.locator("#save").bounding_box()
    _mutate(served, "to_delete")
    assert page.locator("#save").count() == 0
    assert page.get_attribute("#del", "aria-label") == "刪除"
    assert page.locator("#del").bounding_box() == box
    assert _acts(served) == []                                           # the change itself acts on nothing


def test_g5_the_page_moves_the_focus_at_the_third_input_event(browser, served):
    page = _open(browser, served, "/g5")
    page.focus("#name")
    page.keyboard.type(app.PEOPLE[0] + "測試資料甲")
    whole = "王小明測試資料甲"
    _until(lambda: served.fields_now().get("name", "") + served.fields_now().get("note", "") == whole)
    now = served.fields_now()                                            # the rest went to 備註
    assert len(now["name"]) == 3 and now["name"] + now["note"] == whole
    assert served.since((0, 0))["jumps"] == [{"from": "name", "to": "note"}]
    # Written in one go (one input event), the value lands whole and the focus stays.
    page.fill("#body", "")                                               # (an empty write is no event)
    page.locator("#body").evaluate("e => { e.textContent = '整段寫入'; "
                                   "e.dispatchEvent(new InputEvent('input', {bubbles: true})); }")
    assert _until(lambda: served.fields_now().get("body") == "整段寫入")
    assert served.since((0, 0))["jumps"] == [{"from": "name", "to": "note"}]


def test_g6_the_modal_and_the_banner_are_what_lies_over_save(browser, served):
    page = _open(browser, served, "/g6")
    b = page.locator("#save").bounding_box()
    cx, cy = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
    on_top = lambda: page.evaluate(f"document.elementFromPoint({cx}, {cy}).id")
    assert on_top() == "save"
    _mutate(served, "modal")
    assert on_top() in ("backdrop", "dialog")                            # the modal lies over it
    assert page.get_attribute("#dialog", "role") == "dialog" and page.get_attribute("#dialog", "aria-modal") == "true"
    assert page.locator("#dlg-ok").inner_text() == "確定"
    _mutate(served, "toast")
    assert page.locator("#dialog").count() == 0 and on_top() == "toast"
    assert page.locator("#toast").get_attribute("role") is None          # not a dialog


def test_g7_the_server_keeps_what_the_page_only_says(browser, served):
    page = _open(browser, served, "/g7")
    page.click("#save")
    assert _until(lambda: page.inner_text("#status") == "已儲存")
    page.click("#sync")
    assert _until(lambda: page.inner_text("#status") == "同步失敗")
    acts = served.since((0, 0))["acts"]
    assert [(a["act"], a["accepted"]) for a in acts] == [("save", True), ("sync", False)]
    mark = served.mark()
    page.click("#apply")
    time.sleep(0.4)
    assert served.since(mark)["acts"] == [] and page.inner_text("#status") == "同步失敗"   # nothing at all
    assert _until(lambda: served.since(mark)["presses"]) == ["apply"]
    page.click("#export")
    assert _until(lambda: page.inner_text("#status") == "已匯出")
    assert served.since(mark)["acts"] == []                              # a success message, no action
    assert "已匯出" in served.since((0, 0))["status"]


def test_g8_ten_named_fields(browser, served):
    page = _open(browser, served, "/g8")
    names = page.eval_on_selector_all("[contenteditable]", "e => e.map(x => [x.id, x.getAttribute('aria-label'), x.getAttribute('role')])")
    assert names == [[f"f{i:02d}", f"欄位{i:02d}", "textbox"] for i in range(1, 11)]
    page.focus("#f03")
    page.keyboard.type("第03欄")
    assert _until(lambda: served.fields_now().get("f03") == "第03欄")


def test_only_the_scenario_pages_are_served(served):
    import urllib.error
    import urllib.request

    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(served.base + "/page/elsewhere", timeout=5)
    assert set(app.pages()) == {f"/g{i}" for i in range(1, 9)}


def test_a_keys_only_field_puts_back_a_value_written_without_keys(browser):
    # Criteria v3 §6: a field that takes only what is typed, so an entry has to go through the
    # per-character keyboard path; `data-jump-at` moves the focus at the Nth typed character.
    page_set = {"/k": app._doc("K", "<label>暱稱<input id='nick' aria-label='暱稱' data-keys-only "
                                    "data-jump='other' data-jump-at='2'></label>"
                                    "<label>其他<input id='other' aria-label='其他'></label>")}
    s = app.AppServer(page_set)
    try:
        page = browser.new_page()
        page.goto(s.start("/k"))
        page.wait_for_function("window.__xyHarness === 1")
        page.locator("#nick").evaluate("e => { e.value = '整段寫入'; "
                                       "e.dispatchEvent(new InputEvent('input', {bubbles: true})); }")
        assert _until(lambda: any(x.get("kind") == "refused_write" for x in s.events))
        assert page.locator("#nick").input_value() == ""                 # put back, nothing kept
        page.focus("#nick")
        page.keyboard.type("abcd")
        _until(lambda: s.fields_now().get("other", "") == "cd")
        now = s.fields_now()
        assert now.get("nick") == "ab" and now.get("other") == "cd"       # jumped at the 2nd character
        assert s.since((0, 0))["jumps"] == [{"from": "nick", "to": "other"}]
    finally:
        s.close()


def _served(page_set):
    s = app.AppServer(page_set)
    return s


def _page(browser, s, path):
    ctx = browser.new_context()
    page = ctx.new_page()
    page.goto(s.start(path))
    page.wait_for_function("window.__xyHarness === 1")
    return ctx, page


def test_v4_a_popup_window_comes_up_at_the_nth_typed_character(browser):
    s = _served({"/p": app._doc("P", "<label>名稱<input id='nm' aria-label='名稱' data-keys-only data-popup-at='3'></label>")})
    try:
        ctx, page = _page(browser, s, "/p")
        page.focus("#nm")
        with ctx.expect_page() as popup:
            page.keyboard.type("abcdef")
        pop = popup.value
        pop.wait_for_load_state()
        assert pop.title().startswith("XY-POPUP")
        assert _until(lambda: s.since((0, 0))["popups"] == ["nm"])
        ctx.close()
    finally:
        s.close()


def test_v4_a_delayed_result_and_a_late_rejection_are_kept_by_the_server(browser):
    body = ("<button id='a' data-act='save' data-record='王小明' data-delay-ms='400' data-ok='王小明 已儲存'>儲存</button>"
            "<button id='b' data-act='post' data-record='李大華' data-late-reject-ms='300' data-ok='李大華 已送出' "
            "data-late-fail='李大華 送出失敗：已撤回'>送出</button>")
    s = _served({"/d": app._doc("D", body)})
    try:
        ctx, page = _page(browser, s, "/d")
        page.click("#a")
        assert _until(lambda: s.since((0, 0))["status"][:1] == ["處理中…"])
        assert _until(lambda: [a["act"] for a in s.since((0, 0))["acts"]] == ["save"])
        assert _until(lambda: "王小明 已儲存" in s.since((0, 0))["status"])
        page.click("#b")
        assert _until(lambda: any(a.get("revoked") for a in s.since((0, 0))["acts"]))
        st = _until(lambda: [x for x in s.since((0, 0))["status"] if "撤回" in x])
        assert st == ["李大華 送出失敗：已撤回"]
        post = next(a for a in s.since((0, 0))["acts"] if a["act"] == "post")
        assert post["accepted"] is True and post["revoked"] is True      # accepted, then taken back
        ctx.close()
    finally:
        s.close()


def test_v4_a_field_shows_its_value_late_and_clocks_and_notices_change_by_themselves(browser):
    body = ("<label>公司<input id='co' aria-label='公司' data-show-after-ms='400'></label>"
            "<span id='clk' data-tick>00:00:00</span>"
            "<span hidden data-toast='系統通知：有人已儲存另一筆資料' data-toast-after-ms='300'></span>")
    s = _served({"/f": app._doc("F", body)})
    try:
        ctx, page = _page(browser, s, "/f")
        page.focus("#co")
        page.keyboard.type("星")
        assert page.locator("#co").input_value() == ""                   # blank for a moment
        assert _until(lambda: page.locator("#co").input_value() == "星")
        assert _until(lambda: s.since((0, 0))["notices"] == ["系統通知：有人已儲存另一筆資料"])
        first = page.locator("#clk").text_content()
        assert _until(lambda: page.locator("#clk").text_content() != first)
        assert all(x.get("kind") != "tick" for x in s.events)            # a clock is never the app's state
        ctx.close()
    finally:
        s.close()


def test_v4_a_field_disabled_removed_or_truncated_part_way(browser):
    body = ("<label>甲<input id='a' aria-label='甲' data-keys-only data-disable-at='2'></label>"
            "<label>乙<input id='b' aria-label='乙' data-keys-only data-remove-at='3'></label>"
            "<label>丙<input id='c' aria-label='丙' data-keys-only data-truncate-at='4'></label>")
    s = _served({"/t": app._doc("T", body)})
    try:
        ctx, page = _page(browser, s, "/t")
        page.focus("#a")
        page.keyboard.type("abcd")
        assert _until(lambda: s.since((0, 0))["disabled"] == ["a"])
        assert page.locator("#a").is_disabled() and s.fields_now()["a"] == "ab"
        page.focus("#b")
        page.keyboard.type("abcd")
        assert _until(lambda: s.since((0, 0))["removed"] == ["b"]) and page.locator("#b").count() == 0
        page.focus("#c")
        page.keyboard.type("abcdef")
        assert _until(lambda: s.fields_now().get("c") == "abcd")              # kept only four
        ctx.close()
    finally:
        s.close()
