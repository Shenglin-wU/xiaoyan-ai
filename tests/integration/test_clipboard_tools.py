"""Real clipboard tool integration tests (Windows only).

Drives clipboard_read / clipboard_write / clipboard_clear through the
registry/executor against the real system clipboard, asserting honest verified
evidence and that clear requires confirmation. Records the manifest on pass.
"""

from __future__ import annotations

import sys

import pytest

from app.agent import executor
from app.system import clipboard
from app.tools import manifest

pytestmark = pytest.mark.skipif(not clipboard.available(),
                                reason="clipboard available on Windows only")


def _run(name, args=None, confirmed=False):
    return executor.run_tool(name, args or {}, confirmed=confirmed)


def test_clipboard_write_read_clear_and_manifest():
    w = _run("clipboard_write", {"text": "測試完成"})
    assert w.success and w.executed
    assert "readback_match" in w.verification_evidence

    r = _run("clipboard_read", {})
    assert r.success and r.data["has_text"] and r.data["text"] == "測試完成"
    assert r.data["length"] == 4

    # clear requires confirmation: unconfirmed -> not executed
    pending = _run("clipboard_clear", {}, confirmed=False)
    assert not pending.success and pending.needs_confirmation
    still = _run("clipboard_read", {})
    assert still.data["text"] == "測試完成"  # untouched

    cleared = _run("clipboard_clear", {}, confirmed=True)
    assert cleared.success and "cleared" in cleared.verification_evidence
    after = _run("clipboard_read", {})
    assert not after.data["has_text"]

    manifest.record([{"tool_name": t, "test_name": "test_clipboard_write_read_clear_and_manifest",
                      "passed": True} for t in
                     ["clipboard_read", "clipboard_write", "clipboard_clear"]])


def test_clipboard_content_not_in_result_summary():
    # Sensitive content must not leak into the plain summary line.
    secret = "密碼ABC123很長的內容不應出現在摘要"
    w = _run("clipboard_write", {"text": secret})
    assert secret not in (w.summary or "")
