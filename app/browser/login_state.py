"""Login-state classifier (S2-2) — turn the OPEN-profile outcome into ONE honest
state so 「沒到平台」never hides inside 「存疑」.

The OPEN-my-profile flow (worker `_do_open_my_profile`) can end in four genuinely
different situations, and the brain must tell them apart to answer 「登入了沒」
honestly and to pick the right next move:

  logged_in     — reached the CURRENT login's OWN profile (real arrival, the only
                  success). `reached_profile` is true.
  login_required — ON the requested platform's host, but the page is an auth gate
                  (login / 2FA / password) with no own-profile signal → very
                  likely the backend browser is not logged in. The user logs in
                  by hand (S2-2 never touches the account/password).
  unknown        — ON the platform, but NEITHER a confirmed own-profile NOR an
                  auth gate. Genuinely doubtful — reported honestly, never faked
                  as success, never read as someone else's page.
  off_platform   — the landing url does NOT belong to the requested platform
                  (`on_platform` is false): 「連平台都沒到」. This is the original
                  `profile_not_reached` semantics the worker reported before the
                  four-state split.

Why four and not three: a single `unknown` would carry two unrelated meanings —
「在平台上但存疑」and「根本沒到平台」— so the brain could not phrase an honest
reply. `off_platform` splits the latter out.

Pure: `site_profiles` (host lookup), `profile_entry_locator` (own-profile signal)
and `session_readiness` (generic auth-gate keywords) are all pure, so this needs
no real browser, no network, and no per-site selector.
"""

from __future__ import annotations

from typing import Any

from app.agent import session_readiness as sr
from app.browser import profile_entry_locator as pel
from app.browser import site_profiles

# The four honest states.
LOGGED_IN = "logged_in"
LOGIN_REQUIRED = "login_required"
UNKNOWN = "unknown"
OFF_PLATFORM = "off_platform"


def _on_platform(url: str, platform: str) -> bool:
    """True when the landing url's host belongs to the REQUESTED platform. Mirrors
    the worker's existing `on_platform` check (and `reached_expected_profile`'s host
    gate) so the same host list drives all of them. No platform requested => we are
    not measuring against any platform, so it cannot be 'off' it."""
    if not platform:
        return True
    hosts = site_profiles.get_profile(platform=platform).url_hosts or ()
    return site_profiles.on_host(url, hosts)


def _login_gate(text: str, elements: list[dict] | None) -> bool:
    """Generic auth-gate detection over the page (login / 2FA prompt). Reuses the
    site-agnostic keyword scan from session_readiness — no per-site selector. The
    body text is wrapped as one element when structured elements aren't supplied."""
    els = list(elements or [])
    if text:
        els.append({"text": text})
    blk = sr.detect_page_blockers(els)
    return bool(blk["login_required"] or blk["two_factor_required"])


def classify_login_state(*, url: str, title: str = "", text: str = "",
                         platform: str = "",
                         elements: list[dict] | None = None) -> dict[str, Any]:
    """Classify the OPEN-profile outcome into exactly one of the four states.

    Returns {state, on_platform, reached_profile, login_gate, reason}. Ordering:
    a verified own-profile is `logged_in` first; otherwise a wrong host is
    `off_platform` (so login-looking words on the wrong site never imply 「在該
    平台沒登入」); otherwise an auth gate is `login_required`; otherwise `unknown`."""
    on_platform = _on_platform(url, platform)
    reached = pel.reached_expected_profile(url, title, text, platform)
    login_gate = _login_gate(text, elements)

    if reached:
        state, reason = LOGGED_IN, "reached_own_profile"
    elif not on_platform:
        state, reason = OFF_PLATFORM, "not_on_requested_platform"
    elif login_gate:
        state, reason = LOGIN_REQUIRED, "auth_gate_on_platform"
    else:
        state, reason = UNKNOWN, "on_platform_but_unconfirmed"

    return {"state": state, "on_platform": on_platform,
            "reached_profile": reached, "login_gate": login_gate, "reason": reason}
