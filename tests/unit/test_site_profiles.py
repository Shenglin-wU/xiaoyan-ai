"""通用化 §六: site profiles are pure DATA adapters. Resolution by platform/URL works,
an unknown site falls back to GENERIC, a search profile needs no commit confirmation,
and no profile carries selectors/coordinates (only keyword hints + wording)."""

from __future__ import annotations

from app.browser import site_profiles as sp


def test_resolve_by_platform_and_url():
    assert sp.get_profile(platform="facebook") is sp.FACEBOOK
    assert sp.get_profile(platform="591") is sp.FIVE_NINE_ONE
    assert sp.get_profile(platform="gmail") is sp.GMAIL
    assert sp.get_profile(url="https://mail.google.com/mail/u/0") is sp.GMAIL
    assert sp.get_profile(url="https://www.facebook.com/me") is sp.FACEBOOK
    assert sp.get_profile(url="https://sale.591.com.tw/listing") is sp.FIVE_NINE_ONE


def test_unknown_falls_back_to_generic():
    assert sp.get_profile(platform="some-random-site") is sp.GENERIC
    assert sp.get_profile(url="https://example.org/foo") is sp.GENERIC
    assert sp.get_profile() is sp.GENERIC


def test_search_profile_is_low_risk_no_confirmation():
    assert sp.GOOGLE_SEARCH.requires_commit_confirmation is False
    assert sp.GOOGLE_SEARCH.commit_risk_phrase == ""
    # publish/send profiles require a confirmation.
    assert sp.FACEBOOK.requires_commit_confirmation is True
    assert "Facebook" in sp.FACEBOOK.commit_risk_phrase
    assert sp.GMAIL.requires_commit_confirmation is True
    assert sp.FIVE_NINE_ONE.requires_commit_confirmation is True
    assert sp.FIVE_NINE_ONE.commit_kind == "submit"


def test_profiles_carry_no_selectors_or_coordinates():
    for p in (sp.FACEBOOK, sp.GMAIL, sp.GOOGLE_SEARCH, sp.LINE, sp.FIVE_NINE_ONE,
              sp.GENERIC):
        blob = repr(p).lower()
        for banned in ("div[", "css", "xpath", "data-", "aria-label=", "nth-of-type",
                       "coordinate", "x=", "y="):
            assert banned not in blob, f"{p.name} leaks a selector/coordinate: {banned}"
