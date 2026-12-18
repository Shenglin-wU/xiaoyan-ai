"""通用化 §四: the candidate classifier is GENERIC and profile-weighted. The same core
classifies a Facebook composer, a Gmail form and a Google search box — Facebook is just
one SiteProfile, never a special case. The high-risk commit control is ALWAYS marked
never-auto-clickable; feed/ad items are never preferred; the composer trigger ranks first.
"""

from __future__ import annotations

from app.browser import candidate_classifier as cc
from app.browser import site_profiles as sp


def test_generic_commit_action_always_high_risk():
    for label in ("送出", "提交", "Submit", "OK 送出"):
        r = cc.classify_candidate(role="button", label=label)
        assert r["semantic_type"] == cc.COMMIT_ACTION
        assert r["risk"] == "high" and r["probe_allowed"] is False


def test_generic_editable_but_not_search():
    assert cc.classify_candidate(role="textbox", label="")["semantic_type"] == cc.EDITABLE_AREA
    assert cc.classify_candidate(role="", label="", contenteditable=True)["semantic_type"] == cc.EDITABLE_AREA
    assert cc.classify_candidate(role="document", label="Facebook")["semantic_type"] != cc.EDITABLE_AREA
    assert cc.classify_candidate(role="document", label="", contenteditable=True)["semantic_type"] == cc.EDITABLE_AREA
    # a search box is editable in shape but is NOT a compose target by default
    assert cc.classify_candidate(role="textbox", label="搜尋").get("semantic_type") != cc.EDITABLE_AREA


def test_facebook_profile_only_weights_the_generic_core():
    fb = sp.FACEBOOK
    # composer trigger recognised via the FB profile hints, before the commit word.
    t = cc.classify_candidate(role="button", label="在想什麼？", profile=fb)
    assert t["semantic_type"] == cc.COMPOSER_TRIGGER
    # "Create post" contains the commit word "post" but is a trigger, not a commit btn.
    cp = cc.classify_candidate(role="button", label="Create post", profile=fb)
    assert cp["semantic_type"] == cc.COMPOSER_TRIGGER
    pub = cc.classify_candidate(role="button", label="發佈", profile=fb)
    assert pub["semantic_type"] == cc.COMMIT_ACTION and pub["risk"] == "high"


def test_gmail_profile_editable_fields_and_send():
    g = sp.GMAIL
    assert cc.classify_candidate(role="textbox", label="主旨", profile=g)["semantic_type"] == cc.EDITABLE_AREA
    assert cc.classify_candidate(role="textbox", label="收件者", profile=g)["semantic_type"] == cc.EDITABLE_AREA
    send = cc.classify_candidate(role="button", label="傳送", profile=g)
    assert send["semantic_type"] == cc.COMMIT_ACTION and send["risk"] == "high"


def test_facebook_message_controls_are_not_post_composer():
    fb = sp.FACEBOOK
    for label in ("發訊息", "新消息", "新訊息", "New message", "New chat", "Messenger", "Chat"):
        r = cc.classify_candidate(role="button", label=label, profile=fb)
        assert r["semantic_type"] == cc.NAVIGATION
        assert r["probe_allowed"] is False


def test_google_search_profile_search_box_is_editable():
    gs = sp.GOOGLE_SEARCH
    box = cc.classify_candidate(role="combobox", label="搜尋", profile=gs)
    assert box["semantic_type"] == cc.EDITABLE_AREA  # profile says the search box IS the target


def test_pool_ranks_trigger_first_commit_last_with_profile():
    pool = [
        {"candidate_id": "a", "role": "button", "label": "發佈"},
        {"candidate_id": "b", "role": "link", "label": "首頁"},
        {"candidate_id": "c", "role": "button", "label": "在想什麼？", "clickable_point": [10, 10]},
        {"candidate_id": "d", "role": "link", "label": "贊助"},
        {"candidate_id": "e", "role": "textbox", "label": ""},
    ]
    ranked = cc.classify_pool(pool, profile=sp.FACEBOOK)
    assert ranked[0]["semantic_type"] == cc.COMPOSER_TRIGGER
    assert ranked[-1]["semantic_type"] == cc.COMMIT_ACTION
    assert cc.pick_composer_trigger(ranked)["candidate_id"] == "c"
    assert cc.find_editable(ranked)["candidate_id"] == "e"
    assert cc.has_commit_action(ranked) is True


def test_dom_composer_trigger_is_actionable_without_screen_point():
    ranked = cc.classify_pool([
        {"candidate_id": "dom:0:1", "role": "button", "label": "在想些什麼？",
         "source": "dom", "clickable_point": None},
    ], profile=sp.FACEBOOK)
    assert cc.pick_composer_trigger(ranked)["candidate_id"] == "dom:0:1"


def test_placeholder_button_beats_outer_create_post_group():
    ranked = cc.classify_pool([
        {"candidate_id": "outer", "role": "group", "label": "建立貼文",
         "clickable_point": [952, 224]},
        {"candidate_id": "inner", "role": "button", "label": "王小明，在想些什麼？",
         "clickable_point": [895, 226]},
    ], profile=sp.FACEBOOK)

    assert cc.pick_composer_trigger(ranked)["candidate_id"] == "inner"


def test_placeholder_edit_control_is_editable_not_trigger():
    r = cc.classify_candidate(
        role="edit",
        label="王小明，在想些什麼？",
        profile=sp.FACEBOOK,
    )
    assert r["semantic_type"] == cc.EDITABLE_AREA


def test_45_candidates_become_actionable_plan_generic():
    pool = [{"candidate_id": f"n{i}", "role": "link", "label": "留言"} for i in range(43)]
    pool.append({"candidate_id": "trig", "role": "button", "label": "你在想些什麼？",
                 "clickable_point": [5, 5]})
    pool.append({"candidate_id": "box", "role": "textbox", "label": ""})
    ranked = cc.classify_pool(pool, profile=sp.FACEBOOK)
    assert cc.pick_composer_trigger(ranked)["candidate_id"] == "trig"
    assert cc.find_editable(ranked) is not None
