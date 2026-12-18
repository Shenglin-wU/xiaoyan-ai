"""Tab reuse: matcher + safety policy (開發指令 §五/§六/§七)."""

from app.browser import tab_matcher as tm
from app.browser import tab_reuse_policy as trp


def test_domain_and_task_type():
    assert tm.domain_of("https://www.youtube.com/watch?v=1") == "youtube.com"
    assert tm.task_type_for("https://www.youtube.com/results") == "media"
    assert tm.task_type_for("https://www.facebook.com") == "social"
    assert tm.task_type_for("https://lvr.land.moi.gov.tw/") == "research"


def test_match_score_same_domain_wins_control_never():
    tabs = [{"url": "https://www.youtube.com/feed", "role": "user"},
            {"url": "https://news.example/a", "role": "user"},
            {"url": "http://127.0.0.1:8800/", "role": "control"}]
    best = tm.best_match(tabs, "https://www.youtube.com/results?q=music")
    assert best and tm.domain_of(best["url"]) == "youtube.com"
    # control tab is never a match for an external target
    assert tm.match_score({"url": "http://127.0.0.1:8800/", "role": "control"},
                          "https://youtube.com") == 0.0


def test_reuse_policy_blocks_sensitive_and_drafts():
    assert trp.can_reuse({"role": "user", "url": "https://shop/checkout"})["reuse"] is False
    assert trp.can_reuse({"role": "user", "has_unsubmitted_form": True})["reuse"] is False
    assert trp.can_reuse({"role": "control"})["reuse"] is False
    assert trp.can_reuse({"role": "user", "media_playing": True})["reuse"] is False
    assert trp.can_reuse({"role": "user", "url": "https://www.youtube.com/feed"})["reuse"] is True


def test_social_post_does_not_reuse_content_viewer_tab():
    tab = {"url": "https://www.facebook.com/reel/1749123696452657",
           "role": "user", "title": "Facebook"}
    assert trp.can_reuse(tab, task_type="social_post") == {
        "reuse": False,
        "reason": "content_viewer_surface",
    }
    d = trp.decide([tab], "https://www.facebook.com/", task_type="social_post")
    assert d["action"] == "open_new"
    assert d["reason"] == "matched_but_unsafe:content_viewer_surface"

    listing = {"url": "https://www.facebook.com/commerce/listing/3575513239269893/",
               "role": "user", "title": "Facebook Marketplace"}
    d2 = trp.decide([listing], "https://www.facebook.com/", task_type="social_post")
    assert d2["action"] == "open_new"


def test_decide_reuse_youtube_else_open_new():
    tabs = [{"url": "https://www.youtube.com/feed", "role": "user", "title": "YouTube"}]
    d = trp.decide(tabs, "https://www.youtube.com/results?q=jazz")
    assert d["action"] == "reuse" and tm.domain_of(d["tab"]["url"]) == "youtube.com"
    # no facebook tab open -> open new
    d2 = trp.decide(tabs, "https://www.facebook.com")
    assert d2["action"] == "open_new" and d2["reason"] == "no_matching_tab"
    # explicit new always opens new
    d3 = trp.decide(tabs, "https://www.youtube.com", user_requested_new=True)
    assert d3["action"] == "open_new"
