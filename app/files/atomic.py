"""Small state files written whole or not at all.

A plain write_text truncates first and writes after: a restart, a crash or a power cut in
between left video_edits.json half written, load() then read it as empty, and the next
save replaced every remembered edit with one. Written to a temporary file beside it and
swapped in with os.replace, which Windows performs as one step.
"""

from __future__ import annotations

import os
import secrets
import time
from pathlib import Path

# On Windows another handle on the target (an antivirus scan, a reader) refuses the swap
# for a moment. The artifact index retried; the other writers each rolled their own and
# did not, and three of them used ONE fixed temporary name, so two writers at once wrote
# into each other's file (survey, 2026-11-11).
SWAP_TRIES = 5


def write_text(path: Path, content: str, *, encoding: str = "utf-8") -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp-" + secrets.token_hex(4))
    try:
        temporary.write_text(content, encoding=encoding)
        for attempt in range(SWAP_TRIES):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == SWAP_TRIES - 1:
                    raise
                time.sleep(0.05 * (attempt + 1))
    finally:
        temporary.unlink(missing_ok=True)
