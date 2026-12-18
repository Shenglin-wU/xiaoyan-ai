"""「打開張志明的對話」 right after 「開啟LINE」 opens that LINE chat.

The owner said it by voice; recognition wrote 「章智明」, and the sentence was
taken for a FILE named 「章智明的對話」 and searched for on disk. With LINE in
play (named in the sentence, opened in the last few turns, or in front), a
「X 的對話 / 聊天室」 is a chat with X:

1. LINE is brought up and read (visible names only - no history, no database);
2. names are compared by SOUND, not by character, because a voice-typed name is
   usually a homophone (章智明 / 張志明: zhang-zhi-ming either way, with the
   Taiwanese zh/z, sh/s, eng/en merges);
3. a name not on screen is looked up with LINE's own search box - by the whole
   name, then by each character, since a misheard character finds nothing;
4. one clear match is opened and checked; several or none are said plainly.

Opening a chat only reads what LINE already shows; nothing is typed into a
chat and nothing is sent.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

_OPEN_CHAT_RE = re.compile(
    r"(?:幫我|請|麻煩)?(?:找到?並?)?(?:打開|開啟|點開|進入|切到|找到?|開)\s*"
    r"(?:和|跟|與)?\s*(?P<contact>[^\s，。,.!?！？]{1,12}?)\s*(?:的|之)?\s*"
    r"(?:LINE|line|賴)?\s*(?:對話|聊天室|聊天|訊息)(?:框|視窗|紀錄)?(?:吧|一下)?$",
    re.I)
_PRONOUNS = {"他", "她", "對方", "這個", "那個", "這位", "那位", "剛剛", "最新", "目前"}
_LINE_WORD_RE = re.compile(r"line|賴", re.I)
MATCH_AT = 0.72
MARGIN = 0.08

# Taiwanese Mandarin merges these, and voice typing follows the speaker.
_INITIALS = (("zh", "z"), ("ch", "c"), ("sh", "s"))
_FINALS = (("ing", "in"), ("eng", "en"), ("ang", "an"))


def contact_in(message: str) -> str | None:
    m = _OPEN_CHAT_RE.search((message or "").strip())
    if not m:
        return None
    contact = re.sub(r"(?:line|賴)$", "", m.group("contact"), flags=re.I).strip("的 ")
    if not contact or contact in _PRONOUNS:
        return None
    return contact


def _syllables(text: str) -> list[str]:
    from pypinyin import Style, lazy_pinyin

    out = []
    for syl in lazy_pinyin(text, style=Style.NORMAL, errors="default"):
        s = syl.lower()
        for a, b in _INITIALS:
            if s.startswith(a):
                s = b + s[len(a):]
                break
        for a, b in _FINALS:
            if s.endswith(a):
                s = s[: -len(a)] + b
                break
        out.append(s)
    return out


def sound_similarity(heard: str, name: str) -> float:
    """1.0 = sounds the same (tones and Taiwanese mergers ignored)."""
    a, b = _syllables(heard), _syllables(name)
    if not a or not b:
        return 0.0
    if name == heard:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def best_match(heard: str, names: list[str]) -> tuple[str | None, list[tuple[float, str]]]:
    """The one name that sounds like `heard`, or None with the ranked candidates."""
    scored = sorted(((sound_similarity(heard, n), n) for n in set(names) if n), reverse=True)
    scored = [x for x in scored if x[0] >= MATCH_AT]
    if not scored:
        return None, []
    if len(scored) > 1 and scored[0][0] - scored[1][0] < MARGIN:
        return None, scored[:4]
    return scored[0][1], scored[:4]


def _line_in_play(message: str, conversation_id: str) -> bool:
    if _LINE_WORD_RE.search(message or ""):
        return True
    try:
        from app.db import database

        recent = database.recent_messages(conversation_id, 6)
        if any(_LINE_WORD_RE.search(str(m.get("content") or "")) for m in recent[-6:]):
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.agent import direct_local_tasks as dlt

        return dlt._active_window_is_line()
    except Exception:  # noqa: BLE001
        return False


def _names(snapshot) -> tuple[dict, list[dict]]:
    data = (snapshot.data or {}) if snapshot is not None else {}
    return data, [e for e in (data.get("elements") or []) if (e or {}).get("name")]


def _element_named(elements: list[dict], name: str) -> dict | None:
    hits = [e for e in elements if str(e.get("name") or "").strip() == name]
    return hits[0] if len(hits) == 1 else None


def _search_box(elements: list[dict]) -> dict | None:
    for e in elements:
        kind = str(e.get("control_type") or e.get("role") or "").lower()
        label = str(e.get("name") or "")
        if "edit" in kind and ("搜尋" in label or "search" in label.lower()):
            return e
    edits = [e for e in elements if "edit" in str(e.get("control_type") or "").lower()]
    return edits[0] if len(edits) == 1 else None


def _env(status, text, steps, reason, **meta):
    from app.agent import progress

    return {"status": getattr(progress, status), "friendly_message": text, "steps": steps,
            "confirmation": None, "context_update": {},
            "meta": {"reason": reason, "tool_loop": False, **meta}}


def handle(message: str, conversation_id: str = "") -> dict | None:
    heard = contact_in(message)
    if not heard or not _line_in_play(message, conversation_id):
        return None
    from app.agent import direct_local_tasks as dlt
    from app.tools import registry

    opened, snap, ready_tool = dlt._open_line_then_snapshot(160)
    steps = [{"tool": ready_tool, "success": bool(opened and opened.success)}]
    if not opened or not opened.success or snap is None or not snap.success:
        return _env("FAILED", f"我沒能打開 LINE，所以還找不到「{heard}」的對話。", steps,
                    "line_open_chat_failed")
    data, elements = _names(snap)
    if not dlt._window_is_line(data.get("window") or {}):
        return _env("NEEDS_USER_ATTENTION", "LINE 沒有出現在最前面，請把 LINE 切到前景後再說一次。",
                    steps, "line_open_chat_not_front")

    def visible_names(elems):
        return [str(e.get("name") or "").strip() for e in elems
                if not dlt._LINE_UI_TEXT_RE.search(str(e.get("name") or ""))
                and str(e.get("name") or "").strip() not in dlt._LINE_UI_TEXT_EXACT]

    name, ranked = best_match(heard, visible_names(elements))
    tried = [heard]
    if name is None and not ranked:
        box = _search_box(elements)
        queries = [heard] + [ch for ch in dict.fromkeys(heard) if ch.strip()]
        for query in queries[:4]:
            if box is None:
                break
            registry.dispatch("desktop_click", {"target_ref": str(box.get("ref") or ""),
                                                "revision": data.get("revision")})
            registry.dispatch("desktop_press_key", {"key": "ctrl+a"})
            typed = registry.dispatch("desktop_type_text", {"text": query})
            steps.append({"tool": "desktop_type_text", "success": typed.success, "query": query})
            if query not in tried:
                tried.append(query)
            snap = registry.dispatch("desktop_snapshot", {"max_controls": 160})
            if snap is None or not snap.success:
                break
            data, elements = _names(snap)
            name, ranked = best_match(heard, visible_names(elements))
            if name or ranked:
                break
            box = _search_box(elements) or box
    if name is None:
        if ranked:
            options = "、".join(f"「{n}」" for _, n in ranked)
            return _env("NEEDS_USER_ATTENTION",
                        f"LINE 裡有幾位名字聽起來都像「{heard}」：{options}。要打開哪一位？",
                        steps, "line_open_chat_ambiguous", candidates=[n for _, n in ranked])
        return _env("NEEDS_USER_ATTENTION",
                    f"我在 LINE 裡找不到名字聽起來像「{heard}」的聯絡人。可以再說一次名字，或打字給我嗎？",
                    steps, "line_open_chat_not_found", tried=tried)
    target = _element_named(elements, name)
    if target is None:
        return _env("NEEDS_USER_ATTENTION",
                    f"我看到「{name}」，但畫面上有不只一個同名的位置，請直接點一下那個聊天室。",
                    steps, "line_open_chat_not_unique")
    clicked = registry.dispatch("desktop_click", {"target_ref": str(target.get("ref") or ""),
                                                  "revision": data.get("revision")})
    steps.append({"tool": "desktop_click", "success": clicked.success, "verified": clicked.verified})
    if not clicked.success:
        return _env("FAILED", f"找到「{name}」了，但點不開這個聊天室。", steps,
                    "line_open_chat_click_failed")
    after = registry.dispatch("desktop_snapshot", {"max_controls": 80})
    after_data, after_elements = _names(after)
    title = str((after_data.get("window") or {}).get("title") or "")
    verified = name in title or any(str(e.get("name") or "").strip() == name for e in after_elements)
    note = f"（你說的是「{heard}」，我照發音對到這位）" if name != heard else ""
    text = (f"已打開和「{name}」的 LINE 對話{note}。" if verified
            else f"我點了「{name}」，但還沒確認聊天室有打開，請看一下 LINE 畫面{note}。")
    return _env("DONE", text, steps, "line_open_chat", contact=name, heard=heard,
                verified=verified)
