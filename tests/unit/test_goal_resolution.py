"""Unit tests for goal normalization, should_clarify, and candidate ranking."""

from app.agent import candidate_ranker, goal_normalizer


def test_normalize_media_goal():
    g = goal_normalizer.normalize("幫我打開 YouTube 播放 2026 的抖音流行音樂")
    assert g["goal_type"] == "play_relevant_media"
    assert g["target_domain"] == "browser"
    assert "2026" in g["search_query"] and "抖音" in g["search_query"]
    assert "youtube" not in g["search_query"].lower()  # platform stripped from query
    assert g["selection_policy"]["exclude_ads"] and g["selection_policy"]["prefer_watch_page"]
    assert "media_is_playing" in g["success_conditions"]
    assert g["ambiguity_level"] == "medium" and g["clarification_required"] is False


def test_normalize_delete_is_high_risk():
    g = goal_normalizer.normalize("刪掉沒用的檔案")
    assert g["goal_type"] == "delete_files"
    assert g["target_domain"] == "file"
    assert g["ambiguity_level"] == "high"
    assert g["clarification_required"] is True


def test_normalize_open_app_low_ambiguity():
    g = goal_normalizer.normalize("打開記事本")
    assert g["goal_type"] == "open_app"
    assert g["target_domain"] == "desktop"
    assert g["ambiguity_level"] == "low"


def test_should_clarify_high_risk():
    g = goal_normalizer.normalize("刪掉所有檔案")
    d = goal_normalizer.should_clarify(g, candidates=[], risk="high")
    assert d["clarify"] is True


def test_should_clarify_autonomous_when_confident():
    g = goal_normalizer.normalize("播放 2026 抖音流行音樂")
    cands = [{"score": 0.82, "href": "/watch?v=1"}, {"score": 0.30, "href": "/channel/x"}]
    d = goal_normalizer.should_clarify(g, candidates=cands, risk="low")
    assert d["clarify"] is False


def test_should_clarify_when_top_two_close_and_different():
    g = goal_normalizer.normalize("打開搜尋結果")
    cands = [{"score": 0.5, "href": "/a"}, {"score": 0.46, "href": "/b"}]
    d = goal_normalizer.should_clarify(g, candidates=cands, risk="low")
    assert d["clarify"] is True


def test_ranker_prefers_video_excludes_ad():
    g = goal_normalizer.normalize("播放 2026 抖音流行音樂")
    candidates = [
        {"candidate_id": "c1", "ref": "e1", "role": "link", "name": "2026 抖音流行音樂 合集",
         "text": "2026 抖音流行音樂 合集", "href": "/watch?v=song-2026", "visible": True,
         "in_viewport": True, "is_ad_like": False, "is_sponsored_like": False, "enabled": True},
        {"candidate_id": "c2", "ref": "e2", "role": "link", "name": "抖音 官方頻道",
         "text": "抖音 官方頻道", "href": "/channel/douyin", "visible": True,
         "in_viewport": True, "is_ad_like": False, "is_sponsored_like": False, "enabled": True},
        {"candidate_id": "c3", "ref": "e3", "role": "link", "name": "2026 抖音流行音樂 立即購買",
         "text": "廣告", "href": "/ad/buy", "visible": True, "in_viewport": True,
         "is_ad_like": True, "is_sponsored_like": True, "enabled": True},
    ]
    out = candidate_ranker.rank(g, candidates)
    assert out["excluded_count"] >= 1  # the ad is excluded
    top = out["ranked_candidates"][0]
    assert top["candidate_id"] == "c1"  # video/watch page wins
    assert "/watch" in top["href"]
    assert all(c["candidate_id"] != "c3" for c in out["ranked_candidates"])  # ad not ranked
