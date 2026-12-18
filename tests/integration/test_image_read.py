"""Real vision read of an image file (needs a vision-capable provider key).

Drives the `read_image` tool through the executor on a locally-generated PNG and asserts a
real, non-empty description came back from the vision model — then records the manifest so
the tool can be exposed. Skips honestly when no vision provider is configured (the tool then
stays unexposed by its capability gate, which is the correct behaviour).
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest

from app import paths
from app.agent import executor
from app.browser import vision_observer
from app.tools import manifest

pytestmark = pytest.mark.skipif(not vision_observer.available().get("available"),
                                reason="needs a vision-capable provider key")


def _make_png(path: Path, w: int = 96, h: int = 96, rgb=(30, 90, 200)) -> None:
    def _chunk(typ: bytes, data: bytes) -> bytes:
        body = typ + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)   # 8-bit truecolor RGB
    row = b"\x00" + bytes(rgb) * w
    idat = zlib.compress(row * h)
    path.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b""))


def test_read_image_describes_a_real_image_and_records_manifest():
    paths.UPLOADS_PATH.mkdir(parents=True, exist_ok=True)
    img = paths.UPLOADS_PATH / "solid_test.png"        # inside an allowed (uploads) root
    _make_png(img)

    r = executor.run_tool("read_image", {"path": str(img)}, confirmed=False)
    assert r.success and r.verified, f"read_image not verified: {r.error_type} / {r.summary}"
    # A real model description came back (non-trivial text), not a fabricated stub.
    assert isinstance(r.summary, str) and len(r.summary.strip()) >= 3
    assert "vision_read" in r.verification_evidence
    # image bytes never leak into the tool result
    assert "image_base64" not in (r.data or {}) and "bytes" not in (r.data or {})

    manifest.record([{"tool_name": "read_image",
                      "test_name": "test_read_image_describes_a_real_image_and_records_manifest",
                      "passed": True}])


def test_read_image_rejects_a_missing_file_honestly():
    r = executor.run_tool("read_image", {"path": "C:/no/such/image_xyz.png"}, confirmed=False)
    assert not r.success and r.error_type == "file_not_found"


def test_read_image_rejects_a_non_image_honestly():
    paths.UPLOADS_PATH.mkdir(parents=True, exist_ok=True)
    f = paths.UPLOADS_PATH / "notes_test.txt"          # in an allowed root → reaches the type check
    f.write_text("hello", encoding="utf-8")
    r = executor.run_tool("read_image", {"path": str(f)}, confirmed=False)
    assert not r.success and r.error_type == "not_an_image"


def test_read_image_rejects_a_path_outside_allowed_roots(tmp_path):
    # An image OUTSIDE uploads/artifacts/workspaces must be refused — bytes go to an
    # external vision model, so the boundary is hard even on a direct executor call.
    img = tmp_path / "outside.png"
    _make_png(img)
    r = executor.run_tool("read_image", {"path": str(img)}, confirmed=False)
    assert not r.success and r.error_type == "path_not_allowed"
