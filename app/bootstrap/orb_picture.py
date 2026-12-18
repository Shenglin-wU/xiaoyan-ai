"""The 小言 ball as the startup window shows it: the real ball's rest animation.

Owner, 2026-11-20: 「啟動時的小言球 改成現在的形象」. The ball is drawn with PIL and
numpy (app/orb/render.py), which the launcher cannot use - it runs before any package is
installed. So the ball draws its own rest loop, in its own colour, into a small file in
the data folder (app/orb/launcher_picture.py), and the launcher plays those frames. An
installer carries one drawn at build time for the very first start.

File: MAGIC, a little-endian u32 length, JSON metadata, then zlib-compressed frames of
premultiplied BGRA (w * h * 4 bytes each). Standard library only.
"""
from __future__ import annotations

import json
import os
import struct
import zlib
from pathlib import Path

MAGIC = b"XYORB1"
PICTURE_LOGICAL = 104          # the picture's side in the window, before the screen's scale
LOOP_S = 12.0                  # the real ball's rest loop (render.IDLE_PERIOD)
DEFAULT_FILE = Path(__file__).with_name("orb_default.bin")


def file_name(size: int) -> str:
    return f"launcher_orb_{size}.bin"


def size_for(scale: float) -> int:
    return max(48, int(round(PICTURE_LOGICAL * max(1.0, scale))))


def write(path: Path, frames: list[bytes], size: int, **meta) -> Path:
    path = Path(path)
    head = dict(meta, w=size, h=size, n=len(frames))
    blob = json.dumps(head).encode("utf-8")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(MAGIC + struct.pack("<I", len(blob)) + blob + zlib.compress(b"".join(frames), 6))
    os.replace(tmp, path)
    return path


def read_meta(path: Path) -> dict | None:
    try:
        with open(path, "rb") as f:
            if f.read(len(MAGIC)) != MAGIC:
                return None
            (n,) = struct.unpack("<I", f.read(4))
            return json.loads(f.read(n).decode("utf-8"))
    except (OSError, ValueError, struct.error):
        return None


def read(path: Path) -> tuple[dict, list[bytes]] | None:
    try:
        data = Path(path).read_bytes()
        if not data.startswith(MAGIC):
            return None
        (n,) = struct.unpack_from("<I", data, len(MAGIC))
        start = len(MAGIC) + 4
        meta = json.loads(data[start:start + n].decode("utf-8"))
        raw = zlib.decompress(data[start + n:])
        w, h, count = int(meta["w"]), int(meta["h"]), int(meta["n"])
        step = w * h * 4
        if count <= 0 or len(raw) != step * count:
            return None
        return meta, [raw[i * step:(i + 1) * step] for i in range(count)]
    except (OSError, ValueError, KeyError, struct.error, zlib.error):
        return None


def resample(frame: bytes, src: int, dst: int) -> bytes:
    """Nearest-neighbour resize of a square frame (only for a screen scale the file was
    not drawn for, until the ball draws one at the right size)."""
    if src == dst:
        return frame
    cols = [min(src - 1, int((x + 0.5) * src / dst)) * 4 for x in range(dst)]
    out = bytearray()
    for y in range(dst):
        sy = min(src - 1, int((y + 0.5) * src / dst))
        row = frame[sy * src * 4:(sy + 1) * src * 4]
        out += b"".join(row[c:c + 4] for c in cols)
    return bytes(out)


def composite(frame: bytes, under: list[tuple[int, int, int]]) -> bytes:
    """Lay a premultiplied square frame over the opaque card under it; `under` is the
    card's colour (B, G, R) on each row (the card is a light gradient top to bottom)."""
    size = len(under)
    stride = size * 4
    out = bytearray(frame)
    tables: dict[int, bytes] = {}

    def table(c: int) -> bytes:
        t = tables.get(c)
        if t is None:
            t = tables[c] = bytes((c * (255 - a) + 127) // 255 for a in range(256))
        return t

    for y, bgr in enumerate(under):
        row = frame[y * stride:(y + 1) * stride]
        alpha = row[3::4]
        for k in range(3):
            out[y * stride + k:(y + 1) * stride:4] = bytes(map(int.__add__, row[k::4], alpha.translate(table(bgr[k]))))
        out[y * stride + 3:(y + 1) * stride:4] = bytes((255,)) * size
    return bytes(out)


def find(size: int, data_root: Path | None) -> tuple[list[bytes], dict] | None:
    """Frames for a picture `size` pixels wide: the ball's own drawing in the data folder
    at that size first, then any size it drew, then the installer's. The frames are
    returned as stored; the caller resizes them (one at a time, off the window's way)."""
    candidates: list[Path] = []
    if data_root:
        root = Path(data_root)
        candidates.append(root / file_name(size))
        try:
            candidates += sorted(root.glob("launcher_orb_*.bin"), reverse=True)
        except OSError:
            pass
    candidates.append(DEFAULT_FILE)
    for path in candidates:
        if not path.is_file():
            continue
        got = read(path)
        if not got:
            continue
        meta, frames = got
        return frames, meta          # meta["w"] may differ from `size`: see resample()
    return None
