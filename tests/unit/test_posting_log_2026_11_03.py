"""A Threads post that never got written (owner's log, 2026-11-03: 「我要她發文 他有問題」).

「幫我在脆發一篇今日新聞 科技業的」 came back as one headline; 「幫我發文」 started the post,
and 「發布」 typed while it ran stopped it as a new task; 「發布」 alone then ran with no topic
and no platform and ended 「內容還沒完整放進發文框」.
"""

from __future__ import annotations

import pytest

from app.agent import cancellation, interrupt_controller as ic, router_news, understanding


@pytest.mark.parametrize("text", ["幫我在脆發一篇今日新聞 科技業的", "在FB發一篇今日新聞 科技業的",
                                  "每天早上九點在脆發一篇房地產新聞"])
def test_a_post_about_the_news_is_not_a_news_list(text):
    assert router_news.asks_for_more_than_a_list(text)


@pytest.mark.parametrize("text", ["今天的科技新聞", "最新房地產新聞", "今天有什麼重大新聞", "幫我查最新房地產新聞"])
def test_asking_for_the_news_still_is(text):
    assert not router_news.asks_for_more_than_a_list(text)


_HISTORY = [{"role": "user", "content": "幫我在脆發一篇今日新聞 科技業的"},
            {"role": "assistant", "content": "幫你找到 1 則今天「科技業」新聞"},
            {"role": "user", "content": "幫我發文"},
            {"role": "assistant", "content": "好的，我已經停下來了"},
            {"role": "user", "content": "發布"}]


@pytest.mark.parametrize("text", ["發布", "幫我發文"])
def test_a_bare_publish_word_carries_the_earlier_post(text):
    u = understanding.understand(text, {"history": _HISTORY})
    assert "脆發一篇今日新聞" in u["goal"] and u["target_platform"] == "threads"
    assert "脆發一篇今日新聞" in u["normalized_request"]


def test_with_nothing_earlier_it_stays_as_it_was():
    u = understanding.understand("發布", {"history": []})
    assert u["normalized_request"] == "發布" and u["goal"] != "幫我在脆發一篇今日新聞 科技業的"


@pytest.fixture
def running(monkeypatch):
    monkeypatch.setattr(cancellation, "status", lambda cid: {"state": cancellation.RUNNING,
                                                              "generation": 1})
    stopped = []
    monkeypatch.setattr(cancellation, "request_cancel", lambda cid: stopped.append(cid) or {"found": True})
    monkeypatch.setattr(cancellation, "note_interrupt", lambda cid, kind: None)
    ic._PENDING_AMEND.clear()
    yield stopped
    ic._PENDING_AMEND.clear()


@pytest.mark.parametrize("go", ["發布", "發吧", "好 發", "直接發", "po文", "發出去"])
def test_go_ahead_while_the_post_runs_does_not_stop_it(running, monkeypatch, go):
    monkeypatch.setattr(ic, "_last_user_message", lambda cid: ("幫我發文", 9.0))
    out = ic.handle("orb", go)
    assert out.get("absorbed") and not out["handled"] and not out["needs_followup_turn"]
    assert running == []


def test_a_new_request_while_posting_still_takes_over(running, monkeypatch):
    monkeypatch.setattr(ic, "_last_user_message", lambda cid: ("幫我發文", 9.0))
    out = ic.handle("orb", "幫我查明天台北天氣")
    assert out["type"] == ic.NEW_TASK and running == ["orb"]


def test_a_publish_word_after_something_else_is_not_absorbed(running, monkeypatch):
    monkeypatch.setattr(ic, "_last_user_message", lambda cid: ("幫我剪一支影片", 9.0))
    out = ic.handle("orb", "發布")
    assert not out.get("absorbed")


def test_a_verified_post_says_what_went_out_and_where():
    from app.agent import loop

    post = "【今日科技焦點】台灣半導體產業動能強勁，業界預估今年產值將突破9兆元大關。"
    said = loop._with_posted_summary("BOSS，目前發文與驗證流程均已全數確認完畢，隨時可進行下一項任務。",
                                     {"publication_verified": True}, ["短", post], "threads")
    assert said.startswith("已經發到 Threads（脆） 了") and post in said and "隨時可進行" not in said


def test_a_reply_that_already_shows_the_post_is_kept():
    from app.agent import loop

    post = "【今日科技焦點】台灣半導體產業動能強勁，業界預估今年產值將突破9兆元大關。"
    reply = "發好了，內容是：" + post
    assert loop._with_posted_summary(reply, {"publication_verified": True}, [post], "") == reply
    assert loop._with_posted_summary("還沒發。", {"publication_verified": False}, [post], "") == "還沒發。"


# The owner's own test at 18:51: Threads now answers on threads.com, the preflight
# waited for threads.net for 36 s with the page in front and refused the post.
def test_a_site_that_moved_its_ending_is_the_same_site():
    from app.browser import web_task_entry as wte

    assert wte._same_site("www.threads.com", "https://www.threads.net/")
    assert wte._target_foreground({"active_probable_domain": "www.threads.com",
                                   "active_title": "(3) 首頁 • Threads"}, "https://www.threads.net/")
    assert not wte._same_site("threads.com", "x.com")
    assert not wte._same_site("591.com.tw", "pchome.com.tw")
    assert wte._same_site("sale.591.com.tw", "https://www.591.com.tw/")


def test_threads_opens_at_its_current_address():
    from app.agent import site_catalog
    from app.browser import site_profiles

    assert "threads.com" in site_catalog.URLS["threads"]
    assert site_profiles.get_profile(platform="threads").url_hosts[0] == "threads.com"


# The owner's FB test at 19:04: the logged-in feed read as a cookie banner (the
# footer's 「Cookie」 list item), and its 「Facebook」 link was picked as the button
# that dismisses it (「ok」 inside 「Facebook」).
_FEED = [{"role": "listitem", "name": "隱私政策 "}, {"role": "link", "name": "隱私政策"},
         {"role": "listitem", "name": "Cookie "}, {"role": "link", "name": "Cookie"},
         {"role": "link", "label": "Facebook"}, {"role": "button", "name": "Facebook 功能表"},
         {"role": "button", "name": "確認"}, {"role": "button", "name": "刪除"},
         {"role": "button", "name": "王小明，在想些什麼？"}]


def test_a_feed_footer_is_not_a_cookie_banner():
    from app.browser import obstruction_detector as od

    assert od.detect(_FEED)["present"] is False
    assert od._find_dismiss(_FEED) is None


def test_a_real_cookie_banner_is_still_seen_and_dismissed():
    from app.browser import obstruction_detector as od

    banner = _FEED + [{"role": "text", "name": "我們使用 Cookie 來改善你的瀏覽體驗"},
                      {"role": "button", "name": "接受全部"}]
    d = od.detect(banner)
    assert d["present"] and "cookie_consent" in d["obstructions"]
    assert d["dismiss_target"]["name"] == "接受全部"
    assert od._find_dismiss([{"role": "button", "name": "OK"}])["name"] == "OK"
    assert od._find_dismiss([{"role": "button", "name": "Accept all cookies"}])


def test_the_chat_column_does_not_grow_with_every_message():
    """Each growth of the message column made Windows repaint every bubble: a send
    froze the panel ~0.6 s with 20 messages (owner: 「送出時感覺 LAG」)."""
    import tkinter as tk

    from app.orb import app as oa

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    try:
        root.geometry("350x520")
        frame = tk.Frame(root, width=350, height=520)
        frame.W = 350
        frame.pack(fill="both", expand=True)
        chat = oa.BubbleChat(frame, "#ffffff")
        chat.pack(fill="both", expand=True)
        root.update()
        heights = set()
        for i in range(30):
            chat.add("幫我查天氣 %d" % i, "you")
            heights.add(chat.canvas.itemcget(chat._win, "height"))
        root.update()
        used = chat.inner.winfo_reqheight()
        assert len(heights) <= 2 and chat._room >= used
        assert chat.canvas.cget("scrollregion").split()[-1] == str(used)
        assert chat.canvas.yview()[1] == 1.0
    finally:
        root.destroy()
