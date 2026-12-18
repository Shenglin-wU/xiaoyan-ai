"""Module E1 — provider-layer retry: transient errors retry, real errors don't."""

from __future__ import annotations

import pytest

from app.agent.providers import retry


class _StatusError(Exception):
    def __init__(self, status):
        super().__init__(f"status {status}")
        self.status_code = status


class _UrllibHTTPError(Exception):
    def __init__(self, code):
        super().__init__(f"http {code}")
        self.code = code


class ConnectionResetError2(Exception):
    """Name contains 'connection' -> treated as transient network error."""


# ── classification ──────────────────────────────────────────────────────────
def test_retryable_statuses():
    assert retry.is_retryable(_StatusError(429)) is True
    assert retry.is_retryable(_StatusError(500)) is True
    assert retry.is_retryable(_StatusError(529)) is True
    assert retry.is_retryable(_UrllibHTTPError(503)) is True


def test_non_retryable_statuses():
    assert retry.is_retryable(_StatusError(400)) is False
    assert retry.is_retryable(_StatusError(401)) is False
    assert retry.is_retryable(_StatusError(404)) is False


def test_network_errors_are_retryable_by_name():
    assert retry.is_retryable(ConnectionResetError2()) is True


class ReadTimeout(Exception):
    """httpx-style read timeout (name contains 'timeout')."""


def test_timeouts_are_NOT_retryable():
    # A read/response timeout means the model took too long — re-running just re-waits
    # the whole window. Must NOT retry (this was the multi-minute-freeze bug).
    assert retry.is_retryable(TimeoutError("slow")) is False
    assert retry.is_retryable(ReadTimeout("read timed out")) is False
    import socket
    assert retry.is_retryable(socket.timeout("timed out")) is False


class _Provider:
    """The two things `retry.run` asks of a provider: what the turn can still afford, and
    a wait that a stop can end."""

    def __init__(self, budget=30.0):
        self.budget, self.slept = budget, []

    def wait_budget_s(self, started_at, *, kept_alive=False):
        return self.budget

    def sleep_alive(self, seconds, alive=None):
        self.slept.append(seconds)


def _run(fn, provider=None, started=False):
    return retry.run(fn, provider=provider or _Provider(), started=lambda: started)


def test_timeout_raises_immediately_no_rewait():
    calls = {"n": 0}

    def fn():
        calls["n"] += 1
        raise TimeoutError("model too slow")

    with pytest.raises(TimeoutError):
        _run(fn)
    assert calls["n"] == 1   # one attempt only — never re-waits the timeout ×3


# ── retry behaviour ─────────────────────────────────────────────────────────
def test_retries_then_succeeds_on_529():
    calls = {"n": 0}
    provider = _Provider()

    def fn():
        calls["n"] += 1
        if calls["n"] < 3:
            raise _StatusError(529)
        return "ok"

    assert _run(fn, provider) == "ok" and calls["n"] == 3
    assert len(provider.slept) == 2 and provider.slept[1] > provider.slept[0]      # backs off


def test_non_transient_raises_immediately():
    calls = {"n": 0}

    def fn():
        calls["n"] += 1
        raise _StatusError(400)

    with pytest.raises(_StatusError):
        _run(fn)
    assert calls["n"] == 1  # no retries on a 400


def test_exhaustion_reraises():
    calls = {"n": 0}

    def fn():
        calls["n"] += 1
        raise _StatusError(503)

    with pytest.raises(_StatusError):
        _run(fn)
    assert calls["n"] == 1 + retry.DEFAULT_RETRIES


def test_nothing_is_sent_again_after_it_started_streaming():
    calls = {"n": 0}

    def fn():
        calls["n"] += 1
        raise _StatusError(529)

    with pytest.raises(_StatusError):
        _run(fn, started=True)
    assert calls["n"] == 1


def test_a_wait_the_turn_cannot_afford_is_not_taken():
    calls = {"n": 0}
    provider = _Provider(budget=0.1)

    def fn():
        calls["n"] += 1
        raise _StatusError(503)

    with pytest.raises(_StatusError):
        _run(fn, provider)
    assert calls["n"] == 1 and provider.slept == []
