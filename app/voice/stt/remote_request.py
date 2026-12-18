"""Cancellation-aware blocking HTTP request helper for remote STT providers."""

from __future__ import annotations

import queue
import threading


class RequestCancelled(RuntimeError):
    pass


def post(client, url: str, *, cancel_event=None, poll_s: float = 0.05, **kwargs):
    if cancel_event is None:
        return client.post(url, **kwargs)
    if cancel_event.is_set():
        raise RequestCancelled("stt_request_cancelled")

    result: queue.Queue = queue.Queue(maxsize=1)

    def run() -> None:
        try:
            result.put((True, client.post(url, **kwargs)))
        except BaseException as exc:  # noqa: BLE001 - re-raised on caller thread
            result.put((False, exc))

    threading.Thread(target=run, name="stt-http-request", daemon=True).start()
    while True:
        if cancel_event.is_set():
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass
            raise RequestCancelled("stt_request_cancelled")
        try:
            ok, value = result.get(timeout=max(0.01, float(poll_s)))
        except queue.Empty:
            continue
        if ok:
            return value
        raise value
