"""A file fetched from an address onto the disk - the one copy.

Four modules each carried this loop (the cut-out model, the offline voice, adb, stock
footage - survey, 2026-11-11); two were word for word the same. It streams a megabyte at
a time through the project's own TLS context, reports how far it is about once a second,
and leaves checking what arrived (size, that the model opens) to the caller, who knows
what it asked for.
"""
from __future__ import annotations

import time
import urllib.request
from pathlib import Path
from typing import Callable, Optional

CHUNK = 1 << 20


def to_file(url: str, to: Path, progress: Optional[Callable[[int, int], None]] = None, *,
            expected_bytes: int = 0, user_agent: str = "", timeout: float = 60.0) -> int:
    """Write what `url` serves to `to`; returns the bytes written.

    `progress(done, total)`: `total` is the server's Content-Length, else `expected_bytes`.
    """
    from app.providers import http_client_factory

    request = urllib.request.Request(url, headers={"User-Agent": user_agent}) if user_agent else url
    with urllib.request.urlopen(request, timeout=timeout, context=http_client_factory.urllib_context()) as r, \
            open(to, "wb") as f:
        total = int(r.headers.get("Content-Length") or expected_bytes or 0)
        done, last = 0, 0.0
        while True:
            chunk = r.read(CHUNK)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress is not None and time.monotonic() - last > 1.0:
                progress(done, total)
                last = time.monotonic()
    return done
