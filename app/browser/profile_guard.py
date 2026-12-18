"""Stay-on-profile guard for reading the user's own posts.

While learning style on the current user's OWN profile, a mis-clicked expand control
or a tagged-friend link can navigate onto SOMEONE ELSE's page; we must not read/learn
that content. Detection is generic (any platform, no selectors, and no page URL
needed — existing_uia can't read the DOM URL): it reuses the per-post
``authored_by_user`` signal the reader already produces.

Drift signal: a captured view that contains posts but NONE are the current logged-in
user's own original means we are looking at another person's page. The caller then
navigates back to the user's own profile and discards whatever was on the wrong page.
"""

from __future__ import annotations


def is_off_profile(raw_posts) -> bool:
    """True when the view has real posts but none are the current user's own original
    (i.e. we drifted onto someone else's page). Empty/blank views are NOT drift —
    they just mean nothing was read this frame."""
    raw = [p for p in (raw_posts or []) if (p.get("text") or "").strip()]
    if not raw:
        return False
    # Missing flag defaults to own (matches own_posts), so only an EXPLICIT all-others
    # view (every post authored_by_user=False) counts as drift.
    return not any(p.get("authored_by_user", True) for p in raw)


def own_posts(raw_posts) -> list:
    """The current user's own-original posts from a view (others filtered out)."""
    return [p for p in (raw_posts or [])
            if p.get("authored_by_user", True) and (p.get("text") or "").strip()]
