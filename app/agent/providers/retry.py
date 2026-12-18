"""One retry policy for every provider's request.

There were three. Gemini's request loop carried its own waits and backoff; Claude and
OpenAI / OpenRouter called `call_with_retry(call, retries=0)` - no retry at all, so one
429, one 「overloaded」 or one dropped connection before a single word had streamed failed
the whole round - and nobody read the provider's own 「Retry-After」.

The policy, for a request that has streamed NOTHING yet (a streamed fragment is never sent
twice):

  rate limited   wait as long as the provider says (its Retry-After header, or the delay in
                 its error body) and try again, twice at most; told to wait longer than a
                 turn can afford, the refusal is raised at once as what it is
  overloaded /   exponential backoff with a little jitter, three tries
  server error /
  network blip
  read timeout   never: the model was reached and took too long - asking again waits the
                 whole window again (the loop moves to another model instead)
  refused        never (400 / 401 / 403 / 404): asking again cannot change the answer

Every wait must fit inside what the turn can still afford (`budget_s`), and is slept in
slices so a stop ends it at once.

What an error IS comes from its fields - HTTP status, the provider's error type, the
Retry-After header - not from words in its message; the exception's class name is the
fallback for a failure that never reached the server.
"""

from __future__ import annotations

import email.utils
import random
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

RATE_LIMITED = "rate_limited"
OVERLOADED = "overloaded"
SERVER = "server_error"
NETWORK = "network"
TIMEOUT = "timeout"
REFUSED = "refused"
OTHER = "other"
_RETRYABLE_KINDS = (RATE_LIMITED, OVERLOADED, SERVER, NETWORK)

_OVERLOADED_STATUS = {503, 529}
# 408 / 409 / 425: the request did not get its turn - asked again, it may.
_SERVER_STATUS = {408, 409, 425, 500, 502, 504}
# Network/transient exception name fragments (when there is no HTTP status).
# NOTE: "timeout" is deliberately NOT here. A read/response timeout means the call
# reached the server but the MODEL took too long to answer; retrying just re-waits the
# whole timeout window again (the old behaviour turned one slow call into a multi-minute
# freeze). Timeouts are surfaced honestly instead (see classify + the loop).
_NETWORK_NAME_HINTS = ("connection", "overloaded", "protocol", "apiconnection", "urlerror")

DEFAULT_RETRIES = 3
RATE_LIMIT_RETRIES = 2
# Lowered (使用者:速度再快一點): a transient blip should recover fast, not add ~7s of waiting.
# Backoff is 0.4 → 0.8 → 1.6s (was 1 → 2 → 4) capped at 6s — still backs off, far less idle.
DEFAULT_BASE_DELAY = 0.4
DEFAULT_MAX_DELAY = 6.0
# The longest wait a provider may ask for and still get it inside one request.
MAX_TOLD_WAIT_S = 45.0
_TOLD_WAIT_MARGIN_S = 0.5


@dataclass(frozen=True)
class Failure:
    kind: str
    status: int = 0
    retry_after_s: Optional[float] = None

    @property
    def retryable(self) -> bool:
        return self.kind in _RETRYABLE_KINDS


def _status_of(exc: BaseException) -> int:
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(exc, "code", None)           # urllib HTTPError.code
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    return status if isinstance(status, int) else 0


def _told_to_wait(exc: BaseException) -> Optional[float]:
    """Seconds the provider itself asked for: `retry_after_s` set on the exception, else
    the Retry-After / retry-after-ms header of its response."""
    told = getattr(exc, "retry_after_s", None)
    if isinstance(told, (int, float)) and told >= 0:
        return float(told)
    headers = getattr(getattr(exc, "response", None), "headers", None) or getattr(exc, "headers", None)
    if headers is None:
        return None
    try:
        ms = headers.get("retry-after-ms")
        if ms is not None:
            return max(0.0, float(ms) / 1000.0)
        value = headers.get("retry-after")
        if value is None:
            return None
        try:
            return max(0.0, float(value))
        except (TypeError, ValueError):
            when = email.utils.parsedate_to_datetime(str(value))      # an HTTP date
            return max(0.0, when.timestamp() - time.time())
    except Exception:  # noqa: BLE001 - an unreadable header is no header
        return None


def classify(exc: BaseException, *, retry_after_s: Optional[float] = None) -> Failure:
    """What kind of failure this is. `retry_after_s`: the provider's own delay when the
    caller has already read it from the error body."""
    told = retry_after_s if retry_after_s is not None else _told_to_wait(exc)
    # A read/response timeout is NOT retryable — even if it also carries a 5xx-ish status
    # the right move is to stop, not re-wait. Check this first.
    if isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower():
        return Failure(TIMEOUT, _status_of(exc), told)
    status = _status_of(exc)
    # An error reported inside an HTTP-200 stream names its own kind (base.stream_error).
    named = getattr(exc, "kind", None)
    if named == REFUSED:
        # The provider's own code says asking again cannot help, whatever the status:
        # OpenAI answers an account with no credit left with a 429 「insufficient_quota」.
        return Failure(REFUSED, status, told)
    if named == RATE_LIMITED or status == 429:
        return Failure(RATE_LIMITED, status or 429, told)
    if named == OVERLOADED or status in _OVERLOADED_STATUS:
        return Failure(OVERLOADED, status or 529, told)
    if status in _SERVER_STATUS:
        return Failure(SERVER, status, told)
    if status:
        return Failure(REFUSED if 400 <= status < 500 else OTHER, status, told)
    # Never reached the server (or lost it): by what the exception IS first - httpx's
    # ConnectError and ReadError carry neither a status nor 「connection」 in their names
    # and were not retried - and by its name only for a class this module does not know.
    if isinstance(exc, ConnectionError) or _is_transport_error(exc):
        return Failure(NETWORK, 0, told)
    name = type(exc).__name__.lower()
    if any(h in name for h in _NETWORK_NAME_HINTS):
        return Failure(NETWORK, 0, told)
    return Failure(OTHER, 0, told)


def _is_transport_error(exc: BaseException) -> bool:
    try:
        import httpx
    except Exception:  # noqa: BLE001 - no httpx, no httpx errors
        return False
    return isinstance(exc, httpx.TransportError)


def is_retryable(exc: Exception) -> bool:
    """True only for transient errors — never for 400/401/403/404/validation, and never
    for a read/response TIMEOUT (re-running just re-waits the full window; we surface
    「想太久了」 honestly instead)."""
    return classify(exc).retryable


def _jitter() -> float:
    """A little spread, so several requests refused together do not all come back together."""
    return random.uniform(0.85, 1.15)


def backoff(attempt: int, *, base_delay: float = DEFAULT_BASE_DELAY,
            max_delay: float = DEFAULT_MAX_DELAY) -> float:
    return min(max_delay, base_delay * (2 ** max(0, attempt)))


def decide(failure: Failure, *, attempt: int, started: bool, budget_s: float,
           retries: int = DEFAULT_RETRIES) -> Optional[float]:
    """Seconds to wait before asking again, or None to give up now.

    `attempt`: retries already made for this request. `started`: something has streamed -
    it is never sent again. `budget_s`: what the turn can still afford to wait."""
    if started or not failure.retryable:
        return None
    told = failure.retry_after_s
    if failure.kind == RATE_LIMITED:
        if attempt >= RATE_LIMIT_RETRIES:
            return None
        if told is not None:
            if told > MAX_TOLD_WAIT_S:
                return None                     # a day's quota is not waited for
            wait = told + _TOLD_WAIT_MARGIN_S
        else:
            wait = backoff(attempt) * _jitter()
    else:
        if attempt >= retries:
            return None
        wait = backoff(attempt) * _jitter()
        if told is not None and told <= MAX_TOLD_WAIT_S:
            wait = max(wait, told + _TOLD_WAIT_MARGIN_S)
    return wait if wait <= budget_s else None


def note_retry(provider_name: str, model: str, failure: Failure, wait: float, attempt: int) -> None:
    """One log line per retry (never the key, never the request): a round that took 6 s
    because the provider was busy twice should be readable in the log as that."""
    import logging

    logging.getLogger(__name__).info(
        "provider retry provider=%s model=%s kind=%s status=%s wait=%.1fs attempt=%d",
        provider_name, model, failure.kind, failure.status or "-", wait, attempt + 1)


def run(call: Callable[[], Any], *, provider: Any, started: Callable[[], bool],
        on_activity: Optional[Callable[[], None]] = None):
    """Make a provider's request under the one policy.

    `provider` supplies the turn's limits (`wait_budget_s`, `sleep_alive` on
    BaseAgentProvider); `started()` says whether this attempt has streamed anything."""
    attempt = 0
    began = time.monotonic()
    while True:
        try:
            return call()
        except Exception as exc:  # noqa: BLE001 — classified, then raised unless a retry is right
            failure = classify(exc)
            wait = decide(failure, attempt=attempt, started=bool(started()),
                          budget_s=provider.wait_budget_s(began, kept_alive=on_activity is not None))
            if wait is None:
                raise
            note_retry(getattr(provider, "name", "?"), getattr(provider, "model", "?"), failure, wait, attempt)
            attempt += 1
            provider.sleep_alive(wait, alive=on_activity)
