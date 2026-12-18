"""A long page job does not carry every page it ever read.

Measured on the installed copy (2026-11-10, 「幫我建立粉專」): 48 model rounds in one turn,
each request larger than the last - 18,700 input tokens at the start, 44,300 at the end.
Every page read added about 1,400 tokens and stayed in the conversation for the rest of
the turn, although only the newest read can be acted on: a ref from an older read is
refused as stale (the page has changed since).

So the reads before the newest few are replaced, in place, by one line saying they were
read and are out of date. What was DONE - every click, every typed field, every answer a
tool gave - stays word for word; only the lists of controls of pages that no longer look
like that go. The request's prefix (system prompt, tools, the conversation before the
first read) is untouched, so the provider's prompt cache still covers it.

Pure: it knows the three message shapes the providers keep (Gemini functionResponse
parts, OpenAI-style tool messages, Claude tool_result blocks) and nothing else.
"""

from __future__ import annotations

import json
from typing import Any

# Tools whose result is a picture of a page or window AS IT WAS: lists of controls with
# refs that only that read can use. A page's TEXT (browser_read_page, web_fetch) is not
# here - what a page said is still true of what was read, and answers are written from it.
PAGE_READS = frozenset({"browser_snapshot", "desktop_snapshot", "browser_inspect_form",
                        "browser_find_candidates", "browser_observe_visual", "phone_screen",
                        "desktop_look"})
KEEP_NEWEST = 2
STUB_NOTE = "（較早的畫面讀取：內容已過期並省略。要操作請看最新一次的讀取；需要就再讀一次。）"
_STUB = {"success": True, "stale": True, "summary": STUB_NOTE}
_MARK = '"stale": true'


def _is_stub(value: Any) -> bool:
    if isinstance(value, dict):
        return bool(value.get("stale")) and value.get("summary") == STUB_NOTE
    return isinstance(value, str) and STUB_NOTE in value and _MARK in value


def _call_names(messages: list) -> dict[str, str]:
    """call id -> tool name, from the assistant turns (OpenAI and Claude shapes)."""
    names: dict[str, str] = {}
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        for call in m.get("tool_calls") or []:
            if isinstance(call, dict):
                fn = call.get("function") or {}
                names[str(call.get("id") or "")] = str(fn.get("name") or call.get("name") or "")
        content = m.get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    names[str(block.get("id") or "")] = str(block.get("name") or "")
    return names


# Reads of the same thing are counted together: the newest two of the BROWSER page are
# kept whichever tool read it, and a window on the desktop or the phone's screen has its
# own two - a desktop read between two page reads pushed the page's own out.
_SURFACE = {"desktop_snapshot": "desktop", "phone_screen": "phone"}


def _failed(value: Any) -> bool:
    """A read that did not work: a short refusal, not a page. It is left as it is (its
    reason is what the model needs) and is not one of 「the newest reads」."""
    if isinstance(value, dict):
        return value.get("success") is False
    if isinstance(value, list):                                 # Claude: blocks of text
        value = " ".join(str(b.get("text") or "") for b in value if isinstance(b, dict))
    if isinstance(value, str):
        head = value[:300].replace(" ", "").lower()
        return '"success":false' in head
    return False


def _last_results_message(messages: list) -> int:
    """Index of the newest message that carries tool results: the round the model has not
    answered yet. Nothing in it is ever replaced - the model has not seen it."""
    names = _call_names(messages)
    for at in range(len(messages or []) - 1, -1, -1):
        m = messages[at]
        if not isinstance(m, dict):
            continue
        if any(isinstance(part, dict) and part.get("functionResponse") for part in m.get("parts") or []):
            return at
        if m.get("role") == "tool" and str(m.get("tool_call_id") or "") in names:
            return at
        content = m.get("content")
        if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result"
                                             for b in content):
            return at
    return -1


PAGE_AFTER_KEY = "page_after"
PAGE_AFTER_NOTE = "（這是當時動作後的頁面，已過期並省略；要操作請看最新一次的頁面。）"


def _page_after_holder(value: Any):
    """(the dict that holds a result's `page_after`, the parsed whole) - or (None, None).
    The page as it was after an action rides inside that action's result (tools/browser
    `_then_the_page`): under `data`, in a dict (Gemini) or a JSON string (OpenAI, Claude)."""
    whole = value
    if isinstance(value, list):                                 # Claude: blocks of text
        return None, None
    if isinstance(value, str):
        if PAGE_AFTER_KEY not in value:
            return None, None
        try:
            whole = json.loads(value)
        except ValueError:
            return None, None
    if not isinstance(whole, dict):
        return None, None
    for holder in (whole.get("data"), whole):
        if isinstance(holder, dict) and isinstance(holder.get(PAGE_AFTER_KEY), dict):
            return holder, whole
    return None, None


def _all_results(messages: list) -> list[tuple[int, str, dict, str]]:
    """Every tool result, oldest first, as (index of its message, tool name, holder, key)."""
    names = _call_names(messages)
    found: list[tuple[int, str, dict, str]] = []
    for at, m in enumerate(messages or []):
        if not isinstance(m, dict):
            continue
        for part in m.get("parts") or []:                       # Gemini
            fr = part.get("functionResponse") if isinstance(part, dict) else None
            if isinstance(fr, dict):
                found.append((at, str(fr.get("name") or ""), fr, "response"))
        if m.get("role") == "tool":                             # OpenAI-style
            found.append((at, names.get(str(m.get("tool_call_id") or ""), ""), m, "content"))
        content = m.get("content")
        if isinstance(content, list):                           # Claude
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    inner = block.get("content")
                    if isinstance(inner, list) and len(inner) == 1 and isinstance(inner[0], dict) \
                            and isinstance(inner[0].get("text"), str):
                        found.append((at, names.get(str(block.get("tool_use_id") or ""), ""), inner[0], "text"))
                    else:
                        found.append((at, names.get(str(block.get("tool_use_id") or ""), ""), block, "content"))
    return found


def stub_old_page_reads(messages: list, *, keep: int = KEEP_NEWEST, tools=PAGE_READS) -> int:
    """Replace all but the newest `keep` page reads with a one-line note. Returns how many
    were replaced this time (0 when there is nothing old enough, or it is already done).

    「The newest」 is counted per surface, among reads that worked, and never reaches into
    the round the model has not seen yet (review, 2026-11-11: three reads asked for in one
    round lost the first before the model read it; a failed read used up a place and its
    note said it had succeeded).

    The page that comes back WITH an action's result (`page_after`) is a read of the
    browser page like any other: it counts among the newest, and an old one is taken out
    of its result - the action's own outcome stays word for word."""
    unseen = _last_results_message(messages)
    kept: dict[str, int] = {}
    done = 0
    for at, name, holder, key in reversed(_all_results(messages)):
        value = holder.get(key)
        if name in tools:
            if _is_stub(value) or _failed(value):
                continue
            surface = _SURFACE.get(name, "browser")
            if at == unseen or kept.get(surface, 0) < keep:
                kept[surface] = kept.get(surface, 0) + 1
                continue
            holder[key] = dict(_STUB) if isinstance(value, dict) else json.dumps(_STUB, ensure_ascii=False)
            done += 1
            continue
        inside, whole = _page_after_holder(value)
        if inside is None:
            continue
        if at == unseen or kept.get("browser", 0) < keep:
            kept["browser"] = kept.get("browser", 0) + 1
            continue
        inside[PAGE_AFTER_KEY] = PAGE_AFTER_NOTE
        if isinstance(value, str):
            holder[key] = json.dumps(whole, ensure_ascii=False)
        done += 1
    return done
