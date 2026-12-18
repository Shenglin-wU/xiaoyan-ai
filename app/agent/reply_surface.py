"""The reply exists in TWO representations, and both are what the user reads.

`display_text` is the plain string; `content_blocks` is the structured version the
UI actually renders — app/static/app.js falls back to display_text only when there
are no blocks, and the desktop orb does the same. So a correction applied to
display_text alone is written and never seen.

Two guards built today had exactly that bug: the scam check's 「this is not a
guarantee of safety」 softening, and the correction appended when a reply claims a
file that was never created. Both mutated display_text and neither reached the
screen. This module is the one place that knows a reply has two surfaces, so the
next correction cannot forget one of them.
"""

from __future__ import annotations

from typing import Any, Callable

# Blocks whose `text` is prose the user reads. Lists, sources and status chips carry
# their content in other keys and are left alone.
_PROSE_BLOCKS = ("paragraph", "heading", "quote", "content")


def apply_to_text(envelope: dict[str, Any], transform: Callable[[str], str]) -> None:
    """Run `transform` over every surface the user can read, in place.

    A block that transforms to nothing is dropped rather than left as an empty
    paragraph: a correction that removes a sentence should not leave a hole.
    """
    for key in ("display_text", "friendly_message", "speakable_text"):
        value = envelope.get(key)
        if isinstance(value, str) and value:
            envelope[key] = transform(value)

    blocks = envelope.get("content_blocks")
    if not isinstance(blocks, list):
        return
    kept: list[Any] = []
    for block in blocks:
        if not isinstance(block, dict) or block.get("type") not in _PROSE_BLOCKS:
            kept.append(block)
            continue
        text = block.get("text")
        if not isinstance(text, str) or not text:
            kept.append(block)
            continue
        changed = transform(text)
        if changed.strip():
            kept.append({**block, "text": changed})
    envelope["content_blocks"] = kept


def append_note(envelope: dict[str, Any], note: str) -> None:
    """Add a correction the user will actually see, to both surfaces."""
    if not note:
        return
    for key in ("display_text", "friendly_message"):
        value = envelope.get(key)
        if isinstance(value, str) and value.strip():
            envelope[key] = value.rstrip() + "\n\n" + note

    blocks = envelope.get("content_blocks")
    if isinstance(blocks, list) and blocks:
        blocks.append({"type": "paragraph", "text": note})
