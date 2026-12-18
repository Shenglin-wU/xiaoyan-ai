"""BrowserService — process-wide singleton facade over the single BrowserWorker.

This is the ONLY browser runtime. Nothing else may own Playwright.
"""

from __future__ import annotations

import threading
from typing import Optional

from app.browser.worker import BrowserWorker

_worker: Optional[BrowserWorker] = None
_worker_lock = threading.Lock()


def get_worker() -> BrowserWorker:
    # double-checked locking:FastAPI threadpool 首請求併發時,不建出兩個 worker(孤兒 daemon)。
    global _worker
    if _worker is None:
        with _worker_lock:
            if _worker is None:
                _worker = BrowserWorker()
    return _worker


def execute(action: str, payload: Optional[dict] = None, timeout: float = 30.0) -> dict:
    return get_worker().execute(action, payload, timeout=timeout)


def state() -> dict:
    return get_worker().state()


def installed() -> bool:
    return get_worker().installed()


def prewarm() -> None:
    get_worker().prewarm()


def shutdown() -> None:
    global _worker
    if _worker is not None:
        _worker.shutdown()
