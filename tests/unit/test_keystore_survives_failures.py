"""The keystore under failure: one signing secret per process, a corrupt fallback
file that heals instead of refusing every save forever, and saves that do not
lose each other's keys."""
from __future__ import annotations

import threading

import pytest

from app.security import keystore


@pytest.fixture(autouse=True)
def _fresh_backend():
    keystore.reset_backend()
    yield
    keystore.reset_backend()


class _BrokenBackend:
    name = "broken"

    def get(self, provider):
        raise keystore.KeystoreError("cannot read")

    def save(self, provider, key):
        raise keystore.KeystoreError("cannot write")


def test_the_app_secret_stays_the_same_when_it_cannot_be_saved(monkeypatch):
    monkeypatch.setattr(keystore, "get_backend", lambda: _BrokenBackend())
    first = keystore.get_or_create_app_secret()
    second = keystore.get_or_create_app_secret()
    assert first == second, "a token signed a moment ago must still verify"
    assert len(first) >= 32


def test_tokens_still_verify_when_the_backend_is_broken(monkeypatch):
    from app.artifacts import permissions

    monkeypatch.setattr(keystore, "get_backend", lambda: _BrokenBackend())
    token = permissions.make_token("art_0123456789abcdef")
    assert permissions.verify_token("art_0123456789abcdef", token)["valid"] is True


def _backend(tmp_path):
    return keystore.FernetFileBackend(tmp_path / "secrets" / "secrets.enc",
                                      tmp_path / "keys" / "fernet.key")


def test_an_undecryptable_store_is_moved_aside_and_saving_works_again(tmp_path):
    backend = _backend(tmp_path)
    backend.secrets_path.parent.mkdir(parents=True)
    garbage = b"not a fernet token at all"
    backend.secrets_path.write_bytes(garbage)

    with pytest.raises(keystore.KeystoreError):
        backend.get("openai")          # a read says honestly that it cannot read

    backend.save("openai", "sk-test-123")
    assert backend.get("openai") == "sk-test-123"
    aside = list(backend.secrets_path.parent.glob("secrets.enc.corrupt-*"))
    assert len(aside) == 1
    assert aside[0].read_bytes() == garbage, "moved aside as it was, never decoded"
    assert b"sk-test-123" not in backend.secrets_path.read_bytes(), "still encrypted"


def test_concurrent_saves_keep_every_key(tmp_path):
    backend = _backend(tmp_path)
    n = 30
    barrier = threading.Barrier(n)
    errors = []

    def save(i):
        try:
            barrier.wait(5)
            backend.save(f"provider{i}", f"key-{i}")
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=save, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert errors == []
    for i in range(n):
        assert backend.get(f"provider{i}") == f"key-{i}"
    assert not list(backend.secrets_path.parent.glob("*.tmp")), "no half-written leftovers"
