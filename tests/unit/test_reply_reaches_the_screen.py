"""A correction the user cannot see has not been made.

The reply exists in two representations. `display_text` is the plain string;
`content_blocks` is what both UIs actually render — app/static/app.js falls back to
display_text only when there are no blocks, and the desktop orb does the same.

Two honesty guards built today mutated display_text alone: the scam check's
「this is not a guarantee」 softening, and the correction appended when a reply claims
a file that was never created. Both were written and neither reached the screen.
"""

from __future__ import annotations

from pathlib import Path

from app.agent import reply_surface


def test_a_transform_reaches_the_rendered_blocks():
    envelope = {
        "display_text": "這封簡訊看起來是安全的。它請您去官網。",
        "content_blocks": [
            {"type": "paragraph", "text": "這封簡訊看起來是安全的。"},
            {"type": "paragraph", "text": "它請您去官網。"},
        ],
    }
    from app.agent import scam_check

    reply_surface.apply_to_text(envelope, scam_check.soften_safety_claim)
    rendered = " ".join(b["text"] for b in envelope["content_blocks"])
    assert "安全的" not in rendered
    assert "不等於" in rendered


def test_non_prose_blocks_are_left_alone():
    """Source lists and status chips carry their content in other keys."""
    envelope = {"display_text": "x", "content_blocks": [
        {"type": "source_list", "items": [{"url": "http://x"}]},
        {"type": "status", "state": "done"},
    ]}
    reply_surface.apply_to_text(envelope, lambda _t: "REPLACED")
    assert envelope["content_blocks"][0]["items"] == [{"url": "http://x"}]
    assert envelope["content_blocks"][1]["state"] == "done"


def test_a_note_is_appended_to_both_surfaces():
    envelope = {"display_text": "答案在這裡。",
                "content_blocks": [{"type": "paragraph", "text": "答案在這裡。"}]}
    reply_surface.append_note(envelope, "（說明：我沒有真的去 ChatGPT 問。）")
    assert "沒有真的去 ChatGPT" in envelope["display_text"]
    assert any("沒有真的去 ChatGPT" in str(b.get("text") or "")
               for b in envelope["content_blocks"])


def test_every_honesty_guard_goes_through_the_shared_surface():
    """Counting the guards pinned the number two, and adding a correct third one -
    the reply that said music was playing when nothing was - broke this test rather
    than any behaviour. What must hold is that no guard writes display_text on its
    own, leaving the blocks (which is what both UIs actually render) unchanged.
    """
    source = Path("app/agent/router.py").read_text(encoding="utf-8")
    assert source.count("_surface.apply_to_text(") >= 2
    assert "_surface.append_note(" in source
    for line in source.splitlines():
        stripped = line.strip()
        if stripped.startswith("envelope[\"display_text\"] =") and "_surface" not in line:
            assert "compose" in line or "composed" in line, (
                "a guard rewrote display_text directly: " + stripped)


def test_the_composition_failure_says_what_it_cost():
    """One exception skips ~100 lines including every honesty correction, and the log
    line used to say only 「skipped」. A NameError there cost four rounds of blind
    debugging."""
    source = Path("app/agent/router.py").read_text(encoding="utf-8")
    assert "were NOT applied" in source
    assert "exc_info=True" in source
