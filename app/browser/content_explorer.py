"""Generic page-content exploration — read enough, scrolling & expanding as needed.

Two reusable capabilities that apply to ANY site (no per-site logic, no keyword
rules):

  * scroll-to-explore: when the current view doesn't have enough content, scroll
    and re-read, accumulating, until there is enough or the page bottom is reached.
  * expand-item-to-read-detail: when a list/feed item is only a summary (truncated),
    expand it to read the full text before moving on.

Pure orchestration over injected I/O so it is fully unit-testable without a real
browser:
    read()                 -> list[{text, truncated, item_ref}]   (current viewport)
    scroll()               -> bool   (scrolled; False = bottom / can't scroll)
    expand_item(item_ref)  -> str|None  (full text after expanding; optional)

Returns the de-duplicated collected items plus how it explored, so the caller can
decide "enough" vs an HONEST "explored to the bottom and still nothing".
"""

from __future__ import annotations

from typing import Any, Callable, Optional


def _key(text: str) -> str:
    return " ".join((text or "").split())[:60]


HARD_CAP = 200          # absolute ceiling, far above any normal N — anti-infinite-loop
STAGNATION_ROUNDS = 3   # consecutive scrolls with no new content => really at bottom


def scroll_budget(target_count: int, override: Optional[int] = None,
                  hard_cap: int = HARD_CAP) -> int:
    """Max scrolls scales WITH the requested N (more posts => deeper exploration),
    never blocked by a fixed 8; capped by hard_cap to avoid infinite loops."""
    if override is not None:
        return min(int(override), hard_cap)
    return min(hard_cap, max(8, int(target_count) * 2))


def expand_budget(target_count: int, override: Optional[int] = None,
                  hard_cap: int = HARD_CAP) -> int:
    if override is not None:
        return min(int(override), hard_cap)
    return min(hard_cap, max(12, int(target_count) * 2))


def gather(*, read: Callable[[], list], scroll: Callable[[], bool],
           expand_item: Optional[Callable[[Any], Optional[str]]] = None,
           target_count: int = 5, max_scrolls: Optional[int] = None,
           max_expands: Optional[int] = None, stagnation_rounds: int = STAGNATION_ROUNDS,
           hard_cap: int = HARD_CAP,
           is_cancelled: Optional[Callable[[], bool]] = None) -> dict:
    """Collect at least ``target_count`` distinct content items, scrolling and
    expanding truncated items as needed.

    The exploration depth follows N: ``max_scrolls``/``max_expands`` default to a
    budget derived from ``target_count`` (so asking for 30 isn't cut off at 8),
    bounded by ``hard_cap``. Two honest exits: ``enough`` (collected >= N) or, when
    several consecutive scrolls add NOTHING new, ``stagnated`` (really at bottom —
    report the real M, not a count limit). Only the loop-control/limits changed; the
    accumulate/dedup/expand core is unchanged."""
    max_scrolls = scroll_budget(target_count, max_scrolls, hard_cap)
    max_expands = expand_budget(target_count, max_expands, hard_cap)
    seen: set[str] = set()
    items: list[str] = []
    scrolls = expands = 0
    reached_bottom = stagnated = False
    no_gain_rounds = 0

    while True:
        if is_cancelled is not None and is_cancelled():
            return _result(items, scrolls, expands, reached_bottom=False,
                           stagnated=False, enough=False, cancelled=True)
        before = len(items)
        for it in (read() or []):
            if is_cancelled is not None and is_cancelled():
                return _result(items, scrolls, expands, reached_bottom=False,
                               stagnated=False, enough=False, cancelled=True)
            text = (it.get("text") or "").strip()
            if it.get("truncated") and expand_item is not None and expands < max_expands:
                full = expand_item(it.get("item_ref"))
                expands += 1
                if full and full.strip():
                    text = full.strip()
            if not text:
                continue
            k = _key(text)
            if k in seen:
                continue
            seen.add(k)
            items.append(text)

        if len(items) >= target_count:
            return _result(items, scrolls, expands, reached_bottom=False,
                           stagnated=False, enough=True, cancelled=False)
        # Stagnation: this round added nothing new -> probably the real bottom.
        if len(items) == before:
            no_gain_rounds += 1
            if no_gain_rounds >= stagnation_rounds:
                stagnated = True
                break
        else:
            no_gain_rounds = 0
        if scrolls >= max_scrolls or not scroll():
            reached_bottom = True
            break
        scrolls += 1

    return _result(items, scrolls, expands, reached_bottom=reached_bottom,
                   stagnated=stagnated, enough=len(items) >= target_count,
                   cancelled=False)


def _result(items, scrolls, expands, *, reached_bottom, stagnated, enough,
            cancelled=False) -> dict:
    return {"items": items, "count": len(items), "scrolls": scrolls,
            "expands": expands, "reached_bottom": reached_bottom,
            "stagnated": stagnated, "enough": enough, "cancelled": cancelled}
