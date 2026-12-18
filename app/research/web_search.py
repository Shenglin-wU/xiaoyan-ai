"""Direct web search via DuckDuckGo (free, NO API key) — search ANYTHING, no browser.

This is the foundation of 「查任何東西都快」: news, stock prices, facts, data — the model
gets ranked results (title / url / snippet) directly in ~1-2s instead of opening a browser
to visually read Google (~16s). DuckDuckGo via the `ddgs` library needs no key and (tested
on this box) survives the Avast TLS interception. The browser is left for interactive tasks
(login / click / publish); reading a full page is a follow-up (open the url).

Honest: an empty query is rejected, a backend failure returns {"ok": False, "error": ...}
(never fabricated results), and zero hits is reported as zero — not invented. The backend is
injectable so the logic is unit-tested offline; a self-rolled httpx backend can be slotted
in later as a fallback without touching callers.
"""

from __future__ import annotations

import importlib.util
import threading
from typing import Any, Callable, Optional

from app.agent import operation_budget
from app.logging_setup import get_logger

logger = get_logger("app.research.web_search")

# Taiwan / Traditional-Chinese results by default (the user is in Taiwan); the model may
# override per query (e.g. "wt-wt" for worldwide).
DEFAULT_REGION = "tw-tzh"
MAX_RESULTS_CAP = 10
# Hard wall-clock cap on a single search (使用者:速度再快一點 + 防卡死). A slow/hung DuckDuckGo
# response must NOT freeze the whole agent turn — past this we give up honestly.
DEFAULT_TIMEOUT_S = operation_budget.WEB_SEARCH_TIMEOUT_S

Backend = Callable[[str, int, str], list]


def engine_available() -> bool:
    """True if the ddgs backend is importable (pure on-disk check, no network)."""
    try:
        return importlib.util.find_spec("ddgs") is not None
    except Exception:  # noqa: BLE001
        return False


# 「auto」 sends the query to whatever ddgs feels like, which includes Wikipedia's and
# Grokipedia's typeahead endpoints. On the owner's machine those raised ConnectError and
# Brave answered 429, and the WHOLE search then failed (「搜尋服務暫時連不上」) although
# Google would have answered - two research turns, 14 and 5 steps, died that way. These
# are real web engines, tried as two groups: the second is only reached if the first
# gives nothing.
# Measured on the owner's connection (2026-10-18): Google, DuckDuckGo, Brave and
# Startpage answered 「no results」 to every query, so every search began with a
# failed group. Yahoo and Yandex answered, each where the other did not (「颱風 最新消息」
# only Yandex, 「楊梅 房價」 both); asked together they cover each other. ddgs has no
# Bing for text. The ones that may come back stay last.
# 2026-10-25, the release check on a fresh install: ddgs 9.16 dropped Yandex and Google,
# and a name it does not have quietly becomes 「auto」 (Wikipedia typeahead and all) - so
# the group 「yahoo, yandex」 was Yahoo alone, which answered nothing, and web search
# failed outright for a new user. A grouped call also gave up when one engine of the
# group would have answered on its own. Now each engine the installed ddgs REALLY has is
# asked on its own thread, the first wave together, and the first one with results wins;
# the second wave is asked only if the first gives nothing. requirements pin ddgs < 9.15.
_BACKEND_WAVES = (("yahoo", "yandex", "google", "duckduckgo"), ("brave", "mojeek", "startpage"))


def _engines_installed() -> set[str]:
    try:
        from ddgs import engines  # noqa: PLC0415

        return set((getattr(engines, "ENGINES", {}) or {}).get("text", {}) or {})
    except Exception:  # noqa: BLE001 - an older layout: ask by name as before
        return {name for wave in _BACKEND_WAVES for name in wave}


# An engine that keeps answering nothing is left alone for a while. On the owner's
# connection Google and DuckDuckGo fail on EVERY search (installed log, 2026-11-10: five
# searches, ten failed requests): asked in parallel they cost no time, but they are two
# requests a search to services that have already said no. After REST_AFTER failures in a
# row an engine rests REST_S; when every engine of a wave is resting they are all asked,
# so a query that simply has no results cannot switch the search off.
REST_AFTER = 3
REST_S = 30 * 60.0
_FAILED: dict[str, tuple[int, float]] = {}      # engine -> (failures in a row, resting until)
_FAILED_LOCK = threading.Lock()


def _note_answer(name: str, answered: bool) -> None:
    import time

    with _FAILED_LOCK:
        if answered:
            _FAILED.pop(name, None)
            return
        count = _FAILED.get(name, (0, 0.0))[0] + 1
        _FAILED[name] = (count, time.time() + REST_S if count >= REST_AFTER else 0.0)


def _worth_asking(names: tuple[str, ...]) -> tuple[str, ...]:
    import time

    now = time.time()
    with _FAILED_LOCK:
        awake = tuple(n for n in names if _FAILED.get(n, (0, 0.0))[1] <= now)
    return awake or names


def _first_answer(query: str, max_results: int, region: str, names: tuple[str, ...]):
    """(rows, last failure) from whichever of `names` answers first with results."""
    import queue

    from ddgs import DDGS  # noqa: PLC0415

    answers: "queue.Queue[tuple[str, list, Exception | None]]" = queue.Queue()
    names = _worth_asking(names)

    def ask(name: str) -> None:
        try:
            rows = DDGS().text(query, region=region, max_results=max_results, backend=name) or []
            _note_answer(name, bool(rows))
            answers.put((name, rows, None))
        except Exception as exc:  # noqa: BLE001 - one engine failing is not the search failing
            _note_answer(name, False)
            answers.put((name, [], exc))

    for name in names:
        threading.Thread(target=ask, args=(name,), daemon=True).start()
    failure = None
    for _ in names:
        name, rows, exc = answers.get()
        if rows:
            return rows, None
        if exc is not None:
            failure = exc
            logger.info("search engine failed backend=%s %s", name, type(exc).__name__)
    return [], failure


def _ddgs_backend(query: str, max_results: int, region: str) -> list[dict]:
    """Return RAW ddgs rows ({title, href, body}); `search()` does the shaping."""
    have = _engines_installed()
    failure = None
    for wave in _BACKEND_WAVES:
        names = tuple(name for name in wave if name in have)
        if not names:
            continue
        rows, failure = _first_answer(query, max_results, region, names)
        if rows:
            return rows
    if failure is not None:
        raise failure
    return []


def _shape(row: dict) -> dict:
    """One raw search row → the neutral {title, url, snippet} the model sees."""
    return {"title": (row.get("title") or "").strip(),
            "url": row.get("href") or row.get("url") or "",
            "snippet": (row.get("body") or row.get("snippet") or "").strip()}


def search(query: str, *, max_results: int = 5, region: str = DEFAULT_REGION,
           backend: Optional[Backend] = None, timeout_s: float = DEFAULT_TIMEOUT_S) -> dict:
    """Search the web and return {"ok", "query", "count", "results":[{title,url,snippet}]}
    or {"ok": False, "error"}. `backend` is injectable for offline tests (it returns raw
    rows; shaping/filtering happens here).

    The backend runs in a worker thread bounded by `timeout_s` — a hung/slow DuckDuckGo
    response is given up on honestly (error="search_timeout") instead of freezing the turn."""
    q = (query or "").strip()
    if not q:
        return {"ok": False, "error": "empty_query"}
    n = max(1, min(MAX_RESULTS_CAP, int(max_results or 5)))
    be = backend or _ddgs_backend
    box: dict[str, Any] = {}

    def _run() -> None:
        try:
            box["raw"] = be(q, n, region or DEFAULT_REGION)
        except Exception as e:  # noqa: BLE001 — captured, classified below
            box["err"] = e

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    t.join(timeout_s if timeout_s and timeout_s > 0 else None)
    if t.is_alive():                       # backend still running past the deadline → give up
        logger.warning("web search timed out after %ss: %s", timeout_s, q[:40])
        return {"ok": False, "error": "search_timeout", "detail": f"{timeout_s}s"}
    if "err" in box:
        e = box["err"]
        logger.warning("web search failed: %s: %s", type(e).__name__, e)
        return {"ok": False, "error": "search_unavailable", "detail": f"{type(e).__name__}"}
    results = [s for s in (_shape(r) for r in (box.get("raw") or [])) if s["url"]]
    # Content farms and spam last; dropped when two real pages answered (source_quality).
    from app.research import source_quality

    good = [r for r in results if not source_quality.low_quality(r["url"], r["title"])]
    poor = [r for r in results if r not in good]
    results = good if len(good) >= 2 else good + poor
    return {"ok": True, "query": q, "count": len(results), "results": results}
