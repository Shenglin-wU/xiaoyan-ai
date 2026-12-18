"""The browser states the URL; nothing was reading it.

Every layer guessed the page's identity from the window title: a hardcoded list of
six site names that matched 「Google」 in every Chrome window's title suffix, could
not name ChatGPT at all, and could never match a Chinese page title to a latin
domain. So a task on exactly the right page was refused as 「the target is not in
front」, and every web task on the user's own browser stopped there.

Verified against a live Chrome with no CDP and no extension: the address bar reads
https://lvr.land.moi.gov.tw and https://chatgpt.com/c/… from their own windows.
"""
from __future__ import annotations

from app.browser import perception_hub, tab_strip_reader, web_task_entry as wte


def test_the_browsers_own_name_is_not_a_website():
    # 「內政部…不動產交易實價查詢服務網 - Google Chrome」 was read as google.com, which
    # would let a task believe it had reached Google from any page at all.
    assert tab_strip_reader._without_browser_name(
        "內政部:::不動產交易實價查詢服務網 - Google Chrome") == "內政部:::不動產交易實價查詢服務網"
    assert tab_strip_reader._domain_from_title(
        "內政部:::不動產交易實價查詢服務網 - Google Chrome") == ""
    assert tab_strip_reader._domain_from_title("YouTube - Google Chrome") == "youtube.com"


def test_a_tab_record_with_no_title_answers_nothing():
    # Taking it as the answer discarded a perfectly good window title and left every
    # observation without a visible surface to name.
    surface = perception_hub._active_surface("")
    assert surface["active_title"] == ""


def test_the_target_is_matched_on_the_real_url():
    on_lvr = {"active_probable_domain": "lvr.land.moi.gov.tw",
              "active_title": "內政部:::不動產交易實價查詢服務網 - Google Chrome",
              "url": "https://lvr.land.moi.gov.tw"}
    assert wte._target_foreground(on_lvr, "https://lvr.land.moi.gov.tw/") is True
    assert wte._target_foreground(on_lvr, "https://chatgpt.com") is False


def test_a_site_is_named_without_a_list_of_sites():
    assert wte._site_label("chatgpt.com") == "chatgpt"
    assert wte._site_label("www.youtube.com") == "youtube"
    assert wte._title_names_target("ChatGPT - Google Chrome", "https://chatgpt.com") is True
    assert wte._title_names_target("內政部 - Google Chrome", "https://chatgpt.com") is False


def test_an_unknown_surface_is_still_not_verified():
    """The conservative half must survive all of this: with nothing observable,
    typing could land in whichever window happens to be focused."""
    assert wte._target_foreground({}, "https://chatgpt.com") is False


def test_a_loading_page_is_not_a_failed_one():
    """The tab was opened and observed in the same breath, so the window still
    carried the previous page's title and the task stopped. Reproduced on a real
    Chrome, where the identical call succeeds with a pause in front of it."""
    calls = {"n": 0}

    class Ops:
        _handle = "1"

        def observe(self):
            calls["n"] += 1
            if calls["n"] < 3:
                return {"active_title": "上一頁 - Google Chrome", "url": ""}
            return {"active_probable_domain": "chatgpt.com", "url": "https://chatgpt.com"}

    obs = wte._observe_until_target(Ops(), "https://chatgpt.com")
    assert wte._target_foreground(obs, "https://chatgpt.com") is True
    assert calls["n"] == 3
