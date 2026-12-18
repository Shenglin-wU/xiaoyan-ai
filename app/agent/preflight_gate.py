"""The posting page opens while the model thinks (2026-11-07).

Before a post the router opened the platform's page first and only then asked the model
for its first step: median ~0.3 s, but p90 8.8 s for posting turns (speed review). The
owner chose to overlap the two. The page now opens in its own thread while the model's
first round runs, and the FIRST step that drives the browser or the desktop waits until
the opening is finished - two openers at once is how one post opened three Facebook tabs
(2026-11-05). What the opening found reaches the model with that step's result; an
opening that stops (a sign-in wall, a page that never came up) ends the turn there with
its own message, as it did before.

Only posting turns: a real-price query's next step needs the page already open.
"""

from __future__ import annotations

import concurrent.futures
import logging
import threading
from typing import Any, Callable

logger = logging.getLogger(__name__)

WAIT_S = 90.0
_LOCK = threading.Lock()
_PENDING: dict[str, concurrent.futures.Future] = {}
_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="xiaoyan-preflight")

# Tools that drive the screen: they wait for the page that is being opened.
_DRIVES_THE_SCREEN = ("browser_", "desktop_")
_ALSO_DRIVES = frozenset({"ask_other_ai", "make_song", "gmail_list", "gmail_read", "gmail_organize",
                          "gmail_unsubscribe", "social_accounts", "social_inbox", "social_insights"})


def drives_the_screen(tool: str) -> bool:
    name = str(tool or "")
    return name.startswith(_DRIVES_THE_SCREEN) or name in _ALSO_DRIVES


def start(conversation_id: str, open_page: Callable[[], dict]) -> None:
    """Open the page in the background; the first screen step waits for it."""
    future = _POOL.submit(open_page)
    with _LOCK:
        _PENDING[conversation_id or ""] = future


def pending(conversation_id: str) -> bool:
    with _LOCK:
        return (conversation_id or "") in _PENDING


def wait(conversation_id: str, timeout: float = WAIT_S) -> dict[str, Any] | None:
    """The opening's result once it is done (None when nothing was opening). Taken once."""
    with _LOCK:
        future = _PENDING.pop(conversation_id or "", None)
    if future is None:
        return None
    try:
        return future.result(timeout=timeout)
    except concurrent.futures.TimeoutError:
        logger.warning("preflight: the page did not finish opening in %.0f s", timeout)
        return {"stop": False, "note_addition": "\n注意：目標頁面還在開啟中，沒能確認已就緒；請依實際可見的頁面操作。"}
    except Exception as exc:  # noqa: BLE001 - an opening that failed is said, never a crash
        logger.warning("preflight failed in the background: %s", exc)
        return {"stop": False, "note_addition": "\n注意：目標頁面前置開啟失敗，改由一般流程嘗試，不可假裝已完成。"}


def forget(conversation_id: str) -> None:
    with _LOCK:
        _PENDING.pop(conversation_id or "", None)
