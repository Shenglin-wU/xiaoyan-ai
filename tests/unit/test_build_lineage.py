"""The build lineage is the owner's, and it is load-bearing.

The owner's tag is the copyright holder in LICENSE; this test reads it from there and
checks it against the proof: the shipped code carries only the derived fingerprint.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from app.runtime import lineage

ROOT = Path(__file__).resolve().parents[2]
# The copyright holder named in LICENSE is the lineage; read from there so the tag is
# spelled out in one place only.
OWNER_TAG = re.search(r"Copyright \(c\) \d{4} (\S+)",
                      (ROOT / "LICENSE").read_text(encoding="utf-8")).group(1).encode()


def test_the_lineage_is_the_owners():
    assert lineage.namespace() == OWNER_TAG
    assert lineage.fingerprint() == hashlib.sha256(OWNER_TAG + b"/xiaoyan").hexdigest()[:16]


def test_shipped_code_does_not_spell_it_out():
    for tree in ("app", "scripts"):
        for path in (ROOT / tree).rglob("*.py"):
            if {"__pycache__", "staging"} & set(path.parts):
                continue
            assert OWNER_TAG.decode() not in path.read_text(encoding="utf-8"), path


def test_artifact_tokens_depend_on_the_lineage(monkeypatch):
    from app.artifacts import permissions

    monkeypatch.setattr(permissions.keystore, "get_or_create_app_secret", lambda: "s")
    token = permissions.make_token("a1", now=1000.0)
    assert permissions.verify_token("a1", token, now=1001.0)["valid"] is True

    monkeypatch.setattr(lineage, "namespace", lambda: b"someone-else")
    assert permissions.verify_token("a1", token, now=1001.0)["valid"] is False
