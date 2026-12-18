"""Single source of truth for the user's configured assistant wake name."""

from __future__ import annotations

import re

from typing import Any

# Only the name every install starts with. What one owner renamed their assistant to
# is that owner's setting, not a name the product answers to - it belongs in their own
# pronunciation list (add_pronunciation), which is per machine.
DEFAULT_NAME = "小言"
_KNOWN_ALIASES = {
    DEFAULT_NAME: ("小言", "小燕", "小妍", "小嚴", "小研", "曉言", "小顏", "小炎", "曉妍",
                   "xiaoyan", "xiao yan"),
}
_PRONUNCIATION_SETTING = "assistant_name_pronunciations"


def normalize(name: str, default: str = "小言") -> str:
    return (str(name or "").strip() or default)[:40]


def configured_name(default: str = "小言") -> str:
    try:
        from app.db import database

        from app.agent import turn_memo

        # Asked dozens of times a turn (every clause checked for the name): once a turn.
        raw = turn_memo.once("setting", ("assistant_nickname", default),
                             lambda: database.get_setting("assistant_nickname", default))
    except Exception:  # noqa: BLE001
        raw = default
    return normalize(raw, default)


def _pronunciation_map() -> dict[str, list[str]]:
    try:
        from app.db import database

        from app.agent import turn_memo

        raw: Any = turn_memo.once("setting", _PRONUNCIATION_SETTING,
                                  lambda: database.get_setting(_PRONUNCIATION_SETTING, {}))
    except Exception:  # noqa: BLE001
        raw = {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, list[str]] = {}
    for key, values in raw.items():
        if not isinstance(values, (list, tuple)):
            continue
        cleaned = [normalize(value, "") for value in values]
        out[str(key).casefold()] = [value for value in cleaned if value]
    return out


def pronunciations_for(name: str) -> tuple[str, ...]:
    return tuple(_pronunciation_map().get(normalize(name).casefold(), ()))


def add_pronunciation(alias: str, *, name: str = "") -> list[str]:
    """Persist a text pronunciation alias without retaining any voice audio."""
    target = normalize(name or configured_name())
    spoken = normalize(alias, "")
    if not spoken:
        raise ValueError("pronunciation_required")
    if len(spoken) < 2:
        raise ValueError("pronunciation_too_short")
    mapping = _pronunciation_map()
    key = target.casefold()
    values = list(mapping.get(key, ()))
    if spoken.casefold() not in {value.casefold() for value in values}:
        values.append(spoken)
    mapping[key] = values[-12:]
    from app.db import database

    database.set_setting(_PRONUNCIATION_SETTING, mapping)
    return list(mapping[key])


def _spelling_variants(name: str) -> tuple[str, ...]:
    """Ways speech recognition writes the SAME name, derived from the name itself.

    A Latin name comes back spaced or joined ("Fry Day" for Friday is a homophone and
    belongs in the owner's own pronunciation list, but "Fri Day" is just spacing).
    Nothing here is a guess about which name the owner chose.
    """
    out = [name]
    if name.isascii() and name.replace(" ", "").isalpha():
        joined = name.replace(" ", "")
        out.append(joined)
        if " " not in name and len(joined) >= 5:
            out.append(joined[:3] + " " + joined[3:])
    return tuple(dict.fromkeys(v for v in out if v))


def aliases_for(name: str) -> tuple[str, ...]:
    configured = normalize(name)
    known = _KNOWN_ALIASES.get(
        configured,
        _KNOWN_ALIASES.get(configured.lower(), _spelling_variants(configured)),
    )
    return tuple(dict.fromkeys((*known, *pronunciations_for(configured))))


def variants(names: list[str] | tuple[str, ...] | None = None) -> list[str]:
    source = [str(name or "").strip() for name in (names or [configured_name()])]
    out: list[str] = []
    seen: set[str] = set()
    for name in source:
        for alias in aliases_for(name):
            key = alias.casefold()
            if alias and key not in seen:
                seen.add(key)
                out.append(alias)
    return sorted(out, key=len, reverse=True)


# What may come before the name when someone calls it: a greeting or a filler.
LEADING_CALL_RE = re.compile(
    r"^(?:(?:嘿|嗨|哈囉|哈啰|喂|欸|誒|诶|哎|唉|嗯|呃|啊|喔|哦|那|"
    r"(?:hey|hi|hello|ok|okay)(?![A-Za-z]))"
    r"[\s，,、。.!！~～]*)+",
    re.I)
NAME_EDGE = " ，,、。.：:!！?？~～"


def alias_at(text: str, alias: str, at: int) -> bool:
    """Does ``alias`` stand at position ``at`` as a whole word (for a Latin alias)?"""
    piece = text[at:at + len(alias)]
    if not alias or piece.casefold() != alias.casefold():
        return False
    if alias[-1:].isascii() and alias[-1:].isalnum():
        nxt = text[at + len(alias):at + len(alias) + 1]
        if nxt.isascii() and nxt.isalnum():
            return False                  # 「Tonys」 is not 「Tony」 + 「s」
    return True


def after_leading_call(text: str) -> str:
    """The sentence from where a name would stand: past a greeting or a filler."""
    raw = (text or "").strip()
    greeting = LEADING_CALL_RE.match(raw)
    return (raw[greeting.end():] if greeting else raw).lstrip(NAME_EDGE)


def strip_called_name(text: str, names: list[str] | tuple[str, ...] | None = None, *,
                      need_separator: bool = False) -> str:
    """The sentence without the name the owner CALLED - at the start (after a greeting
    such as 嘿 / hey), or said last after a pause (「…，小言」) - never inside the sentence.

    The one copy. Six places each took the name off their own way (survey, 2026-11-11):
    a plain prefix match took 「Fridays」 for the name, one removed the name wherever it
    stood (「幫我查一下小燕子這部劇的演員」 lost 「小燕」), one did not know a greeting may
    come first. `names`: the configured name(s); every taught and sound-alike spelling is
    tried. `need_separator`: for TYPED text - the name counts only when a pause or a space
    follows it (「小顏台北」 with nothing between is left as it is) and something is left.
    """
    raw = (text or "").strip()
    aliases = variants(list(names) if names else None)
    out = raw
    called = False
    for rest in (raw.lstrip(NAME_EDGE), after_leading_call(raw)):
        hit = next((alias for alias in aliases if alias_at(rest, alias, 0)), "")
        if not hit:
            continue
        after = rest[len(hit):]
        if need_separator and not (after[:1] and after[:1] in NAME_EDGE + "\t\r\n\u3000"
                                   and after.strip(NAME_EDGE + "\t\r\n\u3000")):
            return raw
        out = after
        called = True
        break
    # A name said at the end, after a pause: 「幫我查天氣，小言」. Spoken words only: typed,
    # the last word after a comma is often what the sentence is about (「寫一張卡片給我
    # 女兒，小妍」 lost the daughter's name - review, 2026-11-12).
    tail = out.rstrip(NAME_EDGE)
    for alias in (() if need_separator else aliases):
        at = len(tail) - len(alias)
        if at > 0 and tail[at - 1] in NAME_EDGE and alias_at(tail, alias, at):
            out = tail[:at]
            called = True
            break
    if not called:
        return raw                       # nobody was called: the sentence as it came
    if need_separator:
        # Typed text keeps its own lines (several pasted posts after 「小言，」).
        return out.strip(NAME_EDGE + "\t\r\n\u3000")
    return re.sub(r"\s+", " ", out).strip(NAME_EDGE + "\u3000")


def can_be_wake_word(name: str) -> bool:
    """Cheap pre-check: could this name become a spotter keyword at all?

    There are two models — Mandarin and English — so the answer is no longer
    「is it Chinese?」. It once was, which meant a user who named their assistant
    FRIDAY was told the name itself was unusable, when the real gap was that
    nothing fetched the English model. What neither model can hear is a name with
    no pronounceable letters at all, such as 「01」 or 「!!」.

    NOT authoritative — kws_bridge.probe_wake_word is, and it costs a subprocess —
    but this explains the situation without starting one.
    """
    from app.agent import language

    cleaned = normalize(name, default="")
    return bool(language.has_chinese(cleaned) or re.search(r"[A-Za-z]", cleaned))
