from app.browser import task_surface


def test_social_post_rejects_content_viewer_surface():
    r = task_surface.classify(
        "https://www.facebook.com/reel/1749123696452657",
        task_type="social_post",
        platform="facebook",
    )
    assert r["ok"] is False
    assert r["reason"] == "content_viewer_surface"


def test_social_post_rejects_marketplace_listing_surface():
    r = task_surface.classify(
        "https://www.facebook.com/commerce/listing/3575513239269893/",
        task_type="social_post",
        platform="facebook",
    )
    assert r["ok"] is False
    assert r["reason"] == "content_viewer_surface"


def test_social_post_allows_platform_root_surface():
    r = task_surface.classify(
        "https://www.facebook.com/",
        task_type="social_post",
        platform="facebook",
    )
    assert r["ok"] is True


def test_non_compose_task_does_not_reject_viewer_surface():
    r = task_surface.classify(
        "https://www.youtube.com/shorts/abc",
        task_type="media_play",
        platform="youtube",
    )
    assert r["ok"] is True
