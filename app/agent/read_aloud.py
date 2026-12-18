"""Read-aloud planning — speak the WHOLE reply, every time.

Simple, reliable rule (replaces the old length-gate / 「整篇念嗎」 that kept guessing wrong —
only one sentence, skipped lists, dropped the ending): ALWAYS read the full reply from start
to finish. The structured walk reads paragraphs in full and each list item (by title) so it
flows, and skips link/source/news blocks (a url read aloud is meaningless). The USER controls
how much is heard — speaking (mic barge-in) or saying 「停」 stops it. No truncation, no ask.

Pure + offline-testable.
"""

from __future__ import annotations

import re
from typing import Any, Optional

_SENT_SPLIT = re.compile(r"[。！？!?\n]+")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT.split(text or "") if s.strip()]


def _char_count(text: str) -> int:
    return len(re.sub(r"\s", "", text or ""))


# Block types that are visual/links — never spoken (a url read aloud is meaningless).
_SKIP_BLOCKS = ("source_list", "news_list", "status")
_MAX_LIST_TITLE = 15      # a list item「標題：解釋」counts as a label only if 標題 ≤ this


def _list_item_title(item: Any) -> str:
    """For a list item: if it is「標題：解釋」with a SHORT label, speak only the 標題; a short
    bare item (桃園市 / 基隆市) is spoken whole. Never drops the item."""
    from app.agent import response_composer as rc

    s = rc._strip_for_speech(str(item or "")).strip()
    if not s:
        return ""
    parts = re.split(r"[:：]", s, maxsplit=1)
    head = parts[0].strip()
    if len(parts) == 2 and head and len(head) <= _MAX_LIST_TITLE:
        return head            # 「薪資福利：…長解釋」→ 念「薪資福利」
    return s                   # short bare item or a sentence → speak whole


def _speech_from_blocks(blocks: Optional[list], *, whole_items: bool = False) -> str:
    """STRUCTURED speech: paragraphs/headings/quotes read in full; a list is read as EACH
    item's title (never skipped); link/source/news/status blocks are skipped. Recurses into
    an article content card. The 「清單被語音漏掉」 bug is fixed by always emitting list items."""
    from app.agent import response_composer as rc

    out: list[str] = []

    def walk(bs: Optional[list]) -> None:
        for b in (bs or []):
            if not isinstance(b, dict):
                continue
            t = b.get("type")
            if t in _SKIP_BLOCKS:
                continue
            if t in ("paragraph", "heading", "quote"):
                s = rc._strip_for_speech(b.get("text", "")).strip()
                if s:
                    out.append(s)
            elif t == "list":
                if whole_items:
                    # A briefing's 「天氣：陰，21–28°C」 is the news itself, not a label for it.
                    items = [rc._strip_for_speech(str(i or "")).strip() for i in b.get("items", [])]
                    # An item that ends 「：」 heads the ones after it (「行程與提醒：」) and
                    # runs into them; the rest each end a sentence. 「行程與提醒：。」 was read.
                    said = "".join(x if x.endswith(("：", ":")) else x.rstrip("。") + "。"
                                   for x in items if x)
                    if said:
                        out.append(said)
                    continue
                titles = [x for x in (_list_item_title(i) for i in b.get("items", [])) if x]
                if titles:
                    out.append("、".join(titles) + "。")
            elif t == "content":
                if b.get("blocks"):
                    walk(b["blocks"])
                else:
                    s = rc._strip_for_speech(b.get("text", "")).strip()
                    if s:
                        out.append(s)

    walk(blocks)
    return "\n".join(out).strip()


def whole_speech(blocks: Optional[list]) -> str:
    """Everything in the reply, list items read whole (not just their titles); links
    and sources still skipped. For a reply meant to be heard: a briefing, a routine
    reporting with nobody at the screen."""
    return _speech_from_blocks(blocks, whole_items=True)


def _full(text: str) -> dict:
    text = (text or "").strip()
    return {"mode": "full", "speak_text": text,
            "char_count": _char_count(text), "sentence_count": len(_sentences(text))}


def plan(full_text: str, *, short_text: str = "") -> dict:
    """String-based plan: speak the whole text (no truncation, no ask)."""
    return _full(full_text)


def plan_blocks(blocks: Optional[list], *, short_text: str = "") -> dict:
    """Structured plan (preferred): speak the WHOLE reply — paragraphs in full, each list
    item by title, link/source/news blocks skipped. Returns {mode:'full', speak_text, …}."""
    return _full(_speech_from_blocks(blocks))


# Punctuation and spacing differ between the raw sentence the model streamed and the
# same sentence after the formatter has been over it, so a plain startswith() would
# miss and the opening line would be read out a second time.
_SPEAK_NOISE = re.compile(r"[\s，,。、；;：:！!？?「」『』（）()\[\]…—\-]+")


def continuation_from(speak_text: str, preview: str) -> str:
    """The part of speak_text NOT already spoken as the streamed preview.

    The loop emits a first sentence early so a reply starts out loud instead of after
    a silent pause. Whatever was spoken then must not be spoken again when the full
    text arrives, and the rest must not be dropped either.

    Returns the whole text when the preview is not actually its opening (the turn took
    a different path after the preview went out), and "" when the preview already
    covered everything there was to say.
    """
    full = (speak_text or "").strip()
    said = (preview or "").strip()
    if not full or not said:
        return full
    target = _SPEAK_NOISE.sub("", said)
    if not target:
        return full
    matched, cut = 0, 0
    for index, char in enumerate(full):
        if matched >= len(target):
            break
        if _SPEAK_NOISE.match(char):
            continue
        if char != target[matched]:
            return full
        matched += 1
        cut = index + 1
    if matched < len(target):
        return ""
    trailing = " " + chr(9) + chr(10) + "，,。、；;：:！!？?"
    return full[cut:].lstrip(trailing)

def first_sentence(text: str, *, limit: int = 220) -> str:
    """The first COMPLETE sentence of a partially streamed reply, or "" if none yet.

    The streaming rule used to require whitespace or end-of-string after the sentence
    mark. Chinese does not put a space after a full stop, so mid-stream the rule could
    never fire: it only matched once the whole reply had arrived and its final mark sat
    at the end of the buffer. The early speech this exists for therefore never happened
    in the language the product actually speaks.

    A full-width mark ends a sentence on its own. An ASCII . ! ? still needs whitespace
    or the end after it, so a decimal point or an abbreviation is not mistaken for the
    end of a thought.

    The text is the model's RAW output, so it still carries markdown. It goes through
    the same inline cleanup the final spoken text does — otherwise the preview reads
    「**結果**」 out loud, and worse, no longer matches the cleaned text it is later
    compared against, so the opening line gets spoken a second time.
    """
    from app.agent import response_formatter

    raw = response_formatter._strip_inline_md((text or "").strip())
    if not raw:
        return ""
    window = raw[:limit]
    for index, char in enumerate(window):
        if char in "。！？":
            return window[:index + 1].strip()
        # A line that is over (a lead ending 「：」 before a list, a heading) is said on
        # its own; a line still being written has no break after it yet.
        if char == "\n" and len(window[:index].strip()) >= 4:
            return window[:index].strip()
        if char in ".!?":
            following = window[index + 1:index + 2]
            if not following or following.isspace():
                return window[:index + 1].strip()
    return ""
