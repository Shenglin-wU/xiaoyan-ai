"""Fields that want text typed AND one of the offered choices picked (a category, a city).

Installed log + the owner's screenshot, 2026-11-10: 「幫我建立粉專」 filled the page's name and
description, and 「類別（必填）」 stayed empty for three minutes. Read on the live page: the
field is a ComboBox with 「haspopup=listbox」; its text was written the silent way (read back
fine, thrown away by the page), the choices it offers were never shown to the model, and a
click on one answered 「no usable click point」. In between, a reply had turned the whole job
down untried: 「沒辦法由我完全自動在後台建立…您只要直接複製貼上」.
"""

from __future__ import annotations

import pytest

from app.agent import completion_claim as claims
from app.browser import page_accessibility_service as pas
from app.browser import runtime_router as rr
from app.browser import windows_uia_bridge as bridge


def test_a_type_ahead_is_told_from_a_plain_field():
    fb_category = "disabled=false;expanded=false;haspopup=listbox;multiline=false;required=false"
    fb_name = "expanded=false;multiline=false;multiselectable=false;required=false"
    assert bridge.suggests_from(50003, fb_category, True)
    assert not bridge.suggests_from(50004, fb_name, False)
    assert bridge.suggests_from(50004, "autocomplete=list;multiline=false", False)       # an edit that completes
    assert not bridge.suggests_from(50000, "expanded=false;haspopup=dialog", True)        # a menu button's dialog
    assert not bridge.suggests_from(50004, "autocomplete=none;haspopup=false", False)


def test_the_snapshot_says_which_field_is_type_then_choose_and_shows_the_choices():
    elements = [{"ref": f"page:0:{i}", "role": "button", "name": f"按鈕{i}"} for i in range(22)] + [
        {"ref": "page:0:40", "role": "edit", "name": "粉絲專頁名稱（必填）", "value": "範例札記"},
        {"ref": "page:0:56", "role": "combobox", "name": "類別（必填）", "value": "", "suggests": True},
        {"ref": "page:0:7", "role": "combobox", "name": "搜尋 Facebook", "suggests": True},
        {"ref": "page:0:90", "role": "option", "name": "房地產經紀人"},
        {"ref": "page:0:91", "role": "option", "name": "房地產公司"}]
    groups, _n = pas.group_elements(elements)
    category = next(e for e in groups["forms"] if e["name"] == "類別（必填）")
    assert category["choose_with"] == "browser_select_option" and category["fill"] == "type_then_choose"
    assert "choose_with" not in next(e for e in groups["forms"] if e["name"] == "搜尋 Facebook")   # Enter runs a search
    assert "choose_with" not in next(e for e in groups["forms"] if e["name"] == "粉絲專頁名稱（必填）")
    # The offered choices come first: after 22 buttons they were cut off by the group cap.
    assert [e["name"] for e in groups["primary_actions"][:2]] == ["房地產經紀人", "房地產公司"]


def test_typing_into_a_type_ahead_goes_through_the_keyboard_and_brings_back_the_choices(monkeypatch):
    from app.browser import existing_browser_executor as ex

    typed = []
    monkeypatch.setattr(ex, "type_text", lambda text, window=None, **_k: typed.append(text) or
                        {"success": True, "verified": True})
    offers = iter([["首頁"], ["首頁", "房地產經紀人", "房地產公司"]])
    monkeypatch.setattr(bridge, "offered_options", lambda handle: next(offers, ["首頁", "房地產經紀人", "房地產公司"]))
    monkeypatch.setattr(rr.time, "sleep", lambda s: None)
    r = rr._fill_suggesting_field("1", "page:0:56", "房地產",
                                  {"success": True, "suggests": True, "typed": False, "offered_before": ["首頁"]})
    assert typed == ["房地產"]                                  # as a person types - not a value set behind the page
    assert r["success"] and r["suggestions"] == ["房地產經紀人", "房地產公司"] and r["verified"]
    assert "typed_as_keys" in r["verification_evidence"]


def test_the_reply_to_the_model_carries_the_choices(monkeypatch):
    from app.tools import browser as tools

    monkeypatch.setattr(tools, "_note_acted", lambda payload: None)
    monkeypatch.setattr(tools.runtime_router, "execute", lambda action, payload, timeout=0: {
        "success": True, "verified": True, "suggests": True, "actual_value": "房地產",
        "suggestions": ["房地產經紀人", "房地產公司"], "verification_evidence": ["typed_as_keys"]})
    r = tools._type({"target_ref": "page:0:56", "text": "房地產", "revision": 3})
    assert r.success and "房地產經紀人、房地產公司" in r.summary and "browser_select_option" in r.summary
    assert r.data["suggestions"] == ["房地產經紀人", "房地產公司"]
    monkeypatch.setattr(tools.runtime_router, "execute", lambda action, payload, timeout=0: {
        "success": True, "verified": True, "suggests": True, "suggestions": []})
    assert "沒有跳出選項" in tools._type({"target_ref": "page:0:56", "text": "不動產仲介業者", "revision": 3}).summary


@pytest.fixture()
def category(monkeypatch):
    target = {"source": "uia", "ref": "page:0:56", "role": "combobox", "name": "類別（必填）", "bounds": [10, 10, 90, 30]}
    monkeypatch.setitem(rr._OBS, "revision", 7)
    monkeypatch.setitem(rr._OBS, "fused_elements", [target])
    monkeypatch.setattr(rr.uia, "focus", lambda handle: {"foreground": True})
    return target


def test_choosing_types_the_words_first_when_the_choice_is_not_offered_yet(monkeypatch, category):
    answers = iter([{"success": False, "error": "option_not_found"},
                    {"success": True, "verified": True, "how": "invoke"}])
    monkeypatch.setattr(bridge, "select_in_page_list", lambda handle, target, label: next(answers))
    monkeypatch.setattr(bridge, "set_page_element_value", lambda handle, target, text: {
        "success": True, "suggests": True, "typed": False, "offered_before": []})
    filled = []
    monkeypatch.setattr(rr, "_fill_suggesting_field", lambda handle, ref, text, wrote: filled.append(text) or {
        "success": True, "suggestions": ["房地產經紀人"]})
    r = rr._select_target("1", {"target_ref": "page:0:56", "label": "房地產經紀人", "revision": 7})
    assert filled == ["房地產經紀人"] and r["success"] and r["verified"]


def test_a_choice_the_site_does_not_offer_comes_back_with_what_it_does(monkeypatch, category):
    """Nothing is chosen in its place - a real-estate page ended up 「運動和休閒」."""
    monkeypatch.setattr(bridge, "select_in_page_list", lambda handle, target, label: {
        "success": False, "error": "option_not_found", "offered": []})
    monkeypatch.setattr(bridge, "set_page_element_value", lambda handle, target, text: {
        "success": True, "suggests": True, "typed": False, "offered_before": []})
    monkeypatch.setattr(rr, "_fill_suggesting_field", lambda handle, ref, text, wrote: {
        "success": True, "suggestions": ["房地產經紀人", "房地產公司", "房地產開發商"]})
    r = rr._select_target("1", {"target_ref": "page:0:56", "label": "房仲", "revision": 7})
    assert not r["success"] and r["error_type"] == "option_not_found"
    assert r["offered"] == ["房地產經紀人", "房地產公司", "房地產開發商"] and "房地產經紀人" in r["error_message"]
    monkeypatch.setattr(bridge, "select_in_page_list", lambda handle, target, label: {
        "success": False, "error": "ambiguous_option", "offered": ["房地產公司", "房地產經紀人"]})
    r = rr._select_target("1", {"target_ref": "page:0:56", "label": "房地產", "revision": 7})
    assert r["error_type"] == "ambiguous_option" and "好幾個" in r["error_message"]


def test_set_this_field_to_this_value_works_in_the_owners_browser(monkeypatch, category):
    """browser_set_field answered needs_richer_page_access for every field there."""
    name_box = {"source": "uia", "ref": "page:0:43", "role": "edit", "name": "粉絲專頁名稱（必填）"}
    search = {"source": "uia", "ref": "page:0:7", "role": "combobox", "name": "搜尋 Facebook"}
    monkeypatch.setitem(rr._OBS, "fused_elements", [category, name_box, search])
    calls = []
    monkeypatch.setattr(rr, "_select_target", lambda handle, payload: calls.append(("choose", payload["label"])) or
                        {"success": True})
    monkeypatch.setattr(rr, "_fill_target", lambda handle, payload: calls.append(("fill", payload["text"])) or
                        {"success": True})
    assert rr._set_field_target("1", {"target_ref": "page:0:56", "value": "房地產經紀人", "revision": 7})
    assert rr._set_field_target("1", {"target_ref": "page:0:43", "value": "範例札記", "revision": 7})
    assert rr._set_field_target("1", {"target_ref": "page:0:7", "value": "楊梅 房仲", "revision": 7})
    assert calls == [("choose", "房地產經紀人"), ("fill", "範例札記"), ("fill", "楊梅 房仲")]
    assert rr._set_field_target("1", {"target_ref": "page:0:56", "value": True, "revision": 7}) is None   # a check box
    assert rr._set_field_target("1", {"target_ref": "page:9:9", "value": "x", "revision": 7}) is None     # not read


def test_what_was_chosen_counts_as_done_and_an_action_is_not_an_item_to_type():
    """Live, 2026-11-10: the form was finished (「已建立：房地產經紀人／桃園市楊梅區」) and the turn
    ended 「部分完成」 - a choice is not typing, 「城市選楊梅」 was given 桃園市楊梅區, and
    「然後按建立」 is something to do."""
    from app.agent import requested_items as ri

    items = ri.listed_items("幫我在這一頁建立專頁：名稱「楊梅好宅指南」，類別選房地產經紀人，城市選楊梅，然後按建立")
    assert len(items) == 4
    assert ri.missing(items, ["楊梅好宅指南", "房地產經紀人", "桃園市楊梅區"]) == []
    assert "類別選房地產經紀人" in ri.missing(items, ["楊梅好宅指南"])                     # not chosen yet
    assert ri.missing(["名稱填好宅指南", "城市選楊梅", "類別選餐廳"], ["好宅指南"]) == ["城市選楊梅", "類別選餐廳"]
    # The old form case still holds: fields to make, none of them an action.
    form = ri.listed_items("欄位有社區名子、戶別、參加小朋友姓名、家長姓名、家長電話、備註等")
    assert ri.missing(form, ["社區名稱", "戶別"]) == ["參加小朋友姓名", "家長姓名", "家長電話", "備註"]


def test_words_appearing_after_a_press_made_through_accessibility_are_the_page_answering():
    before = frozenset({("button", "建立", 1), ("edit", "專頁名稱（必填）", 1)})
    after = before | {("text", "已建立：房地產經紀人／桃園市楊梅區", 1)}
    assert rr._page_changed(before, after, new_words_count=True)
    assert not rr._page_changed(before, after)                       # a mouse click: could be a tooltip
    assert not rr._page_changed(before, before | {("text", "建立", 1)}, new_words_count=True)   # too short to be an answer


def test_a_job_turned_down_untried_is_told_from_a_real_limit():
    refused = ("建立 Facebook 粉絲專頁涉及外部帳號的公開發布與資產建立權限，沒辦法由我完全自動在後台建立。"
               "不過，我可以替 BOSS 把整套粉專設定規劃好，您只要直接複製貼上就能幾分鐘開好：")
    assert claims.refuses_without_trying(refused, "幫我開設一個粉絲專頁是你自己定")
    assert not claims.refuses_without_trying(refused, "你可以幫我開粉專嗎？")            # asked what it can do
    assert not claims.refuses_without_trying("這一步需要您先登入 Facebook，登入後我無法幫您完成的部分只有驗證碼，"
                                             "請您自己輸入。", "幫我開設一個粉絲專頁")     # the owner's own part
    assert not claims.refuses_without_trying("粉專已經建立好了，名稱是範例札記。", "幫我開設一個粉絲專頁")
    assert not claims.refuses_without_trying("我沒辦法幫你打電話，但可以幫你寫好要說的話。", "幫我打電話給房東")
