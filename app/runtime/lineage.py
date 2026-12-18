"""Build lineage: a stable namespace that identifies which line of builds this is.

Two uses, both ordinary. The namespace is mixed into signed tokens so that tokens
minted by one lineage never validate on another, and its short fingerprint is
reported with the build identity so two installs can be told apart as the same
product line.
"""

from __future__ import annotations

import hashlib

_SEED = (9, 50, 63, 52, 61, 35, 59, 52, 27, 52, 62, 3, 51)
_K = 0x5A


def namespace() -> bytes:
    return bytes(b ^ _K for b in _SEED)


def fingerprint() -> str:
    """A short, stable identifier for this build lineage."""
    return hashlib.sha256(namespace() + b"/xiaoyan").hexdigest()[:16]
