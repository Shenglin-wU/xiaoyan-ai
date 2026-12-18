"""S2-1: open_my_profile navigation consistency — resolve by the REQUESTED platform and
target its self-profile URL (facebook.com/me), like open_url's goto, NOT 'click a link on
whatever page is loaded'. So 去FB always targets FB even when parked on YouTube.
"""

from __future__ import annotations

from app.browser import site_profiles as sp


def test_plan_resolves_by_platform_and_targets_fb_even_on_youtube():
    # the exact inconsistency: browser parked on YouTube, but a FB request must target FB
    plan = sp.open_profile_plan("facebook", "https://www.youtube.com/watch?v=abc")
    assert plan["platform"] == "facebook"
    assert plan["goto_url"] == "https://www.facebook.com/me"      # navigate to FB, not YouTube
    assert "facebook.com" in plan["url_hosts"]
    assert plan["profile_hints"] and plan["menu_hints"]          # has entry hints for the fallback


def test_plan_no_platform_falls_back_to_current_url():
    plan = sp.open_profile_plan("", "https://www.facebook.com/feed")
    assert plan["platform"] == "facebook"                        # resolved by current url host


def test_plan_unknown_site_has_no_goto_url_uses_generic_hints():
    # a site with no self-alias -> goto_url empty (caller uses the on-page avatar entry)
    plan = sp.open_profile_plan("", "https://some-unknown-site.example/x")
    assert plan["goto_url"] == ""
    assert plan["profile_hints"]                                 # generic entry hints still available


def test_youtube_no_longer_resolves_facebook():
    # sanity: without the platform, a YouTube url does NOT resolve to facebook
    plan = sp.open_profile_plan("", "https://www.youtube.com/watch?v=abc")
    assert plan["platform"] != "facebook"
