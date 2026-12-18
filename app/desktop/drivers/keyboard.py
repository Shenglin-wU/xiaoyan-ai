"""Keyboard driver via Win32 SendInput (ctypes).

Sends Unicode text (KEYEVENTF_UNICODE — works for Chinese without an IME) and
named keys / common shortcuts (Enter, Escape, Tab, Ctrl+C/V/S, Alt+Tab …).
"""

from __future__ import annotations

import sys
import time

_AVAILABLE = sys.platform == "win32"

# Typing used to have a 「human」 rhythm (random gaps, longer at punctuation, occasional
# 「thinking」 pauses) to lower the chance of being judged a bot. Removed 2026-11-16 (owner,
# M9-B): 小言 does not disguise automation. A caller may ask for a FIXED interval per
# character when the page reacts to every key (type-ahead lists) - for reliability only.

INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
# The arrow / Home / End / PgUp / PgDn / Insert / Delete keys of a real keyboard are EXTENDED
# keys; sent without that flag they are the number pad's keys, and with NumLock on Windows
# turns them into digits (2026-12-07, measured in an isolated field: ↓ arrived as 「2」, keycode
# 50, and Facebook's category search read 「軟體2」).
_EXTENDED_VK = frozenset({0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E})

def available() -> bool:
    return _AVAILABLE


def _structs():
    import ctypes
    from ctypes import wintypes

    ULONG_PTR = ctypes.c_size_t

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                    ("dwExtraInfo", ULONG_PTR)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                    ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class _IUNION(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _IUNION)]

    u = ctypes.windll.user32
    u.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    u.SendInput.restype = wintypes.UINT
    return ctypes, INPUT, KEYBDINPUT, u


def _key_event(ctypes, INPUT, KEYBDINPUT, vk=0, scan=0, flags=0):
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    from app.runtime.input_gate import OWN_INPUT_TAG

    inp.u.ki = KEYBDINPUT(vk, scan, flags, 0, OWN_INPUT_TAG)      # labelled as 小言's own
    return inp


def _front_is(u, window: int) -> bool:
    fg = u.GetForegroundWindow()
    return bool(fg) and (int(fg) == window or int(u.GetAncestor(fg, 2) or 0) == window)


def send_text(text: str, *, interval: float = 0.0, window: int | str | None = None) -> int:
    """Type a Unicode string into the focused control. Returns chars sent.

    `interval`: a fixed pause after each character (seconds) for pages that handle every
    key as it comes; the same every time, never randomised.

    With `window`, typing stops the moment another window comes to the front: the owner
    clicking into their own chat while text is typed must not receive the rest of it."""
    return send_text_guarded(text, interval=interval, window=window)[0]


def send_text_guarded(text: str, *, interval: float = 0.0, window: int | str | None = None,
                      guard=None) -> tuple[int, str]:
    """`send_text` with a check before EVERY character: `guard()` returns "" while the text
    may go on, else why it may not (2026-11-30, G5: the page moved the focus to another field
    after three characters and the rest of the text went there). Returns (chars sent, why it
    stopped - "" when it typed all of it). Stopped part way, the text is uncertain."""
    if not _AVAILABLE or not text:
        return 0, ""
    from app.runtime import input_gate

    ctypes, INPUT, KEYBDINPUT, u = _structs()
    target = int(window) if window not in (None, "") else 0
    sent = 0
    stopped = ""
    chars = text.replace("\r\n", "\n")
    try:
        for ch in chars:
            if target and not _front_is(u, target):
                stopped = "another_window_in_front"
                break
            if guard is not None:
                try:
                    why = str(guard() or "")
                except Exception as exc:  # noqa: BLE001 - not knowing stops the typing
                    why = f"guard_failed:{type(exc).__name__}"
                if why:
                    stopped = why
                    break
            if ch == "\n":
                # A line break as a character does nothing in a browser; as plain Enter it
                # sends a chat message. Shift+Enter is a new line everywhere.
                press_key("shift+enter")
                sent += 1
                continue
            code = ord(ch)
            # A character outside the basic plane (most emoji: 🏠 U+1F3E0) goes as its two
            # UTF-16 halves; it used to be skipped without a word (2026-12-13).
            units = ([code] if code <= 0xFFFF else
                     [0xD800 + ((code - 0x10000) >> 10), 0xDC00 + ((code - 0x10000) & 0x3FF)])
            events = [_key_event(ctypes, INPUT, KEYBDINPUT, 0, c, KEYEVENTF_UNICODE) for c in units]
            events += [_key_event(ctypes, INPUT, KEYBDINPUT, 0, c, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)
                       for c in units]
            arr = (INPUT * len(events))(*events)
            whole = len(events)
            # One character = one gated input: the owner's first key stops the rest of the
            # text (app/runtime/input_gate).
            input_gate.dispatch("key_text", f"char {sent + 1}/{len(chars)}",
                                lambda arr=arr, k=whole: u.SendInput(k, arr, ctypes.sizeof(INPUT)),
                                sent_ok=lambda n, k=whole: True if n == k else (None if 0 < n < k else False))
            sent += 1
            if interval > 0:
                time.sleep(float(interval))
            elif sent % 50 == 0:
                time.sleep(0.005)
    except input_gate.OwnerInterrupt:
        input_gate.sequence_cut("type_text", f"{len(chars)} characters", sent, len(chars))
        raise
    if stopped:
        input_gate.sequence_cut("type_text", f"{len(chars)} characters", sent, len(chars))
    return sent, stopped


# --- key combos: ONE parser, shared by the safety guards and this driver -------------
# The guards used to compare the typed string against a list while this driver
# silently dropped every part it did not know, so 「alt+f4+zz」 was not 「alt+f4」 to the
# guard but pressed Alt+F4, and 「shift+ctrl+w」 walked past a list that only had
# 「ctrl+shift+w」. A combo is now parsed once into (modifiers, key); anything with an
# unknown part or two non-modifier keys is refused before a key goes down.
MODIFIER_ORDER = ("ctrl", "alt", "shift", "win", "meta")
_MOD_ALIASES = {
    "ctrl": "ctrl", "control": "ctrl", "ctl": "ctrl",
    "alt": "alt", "option": "alt",
    "shift": "shift",
    "win": "win", "windows": "win", "lwin": "win", "rwin": "win", "super": "win",
    "meta": "meta", "cmd": "meta", "command": "meta",
}
_KEY_ALIASES = {
    "return": "enter", "esc": "escape", "del": "delete", "ins": "insert",
    "arrowup": "up", "arrowdown": "down", "arrowleft": "left", "arrowright": "right",
    "pgup": "pageup", "pgdn": "pagedown", "pgdown": "pagedown",
    "prtsc": "printscreen", "prtscn": "printscreen", "prtscr": "printscreen",
    "printscr": "printscreen", "print": "printscreen", "snapshot": "printscreen",
    "spacebar": "space", "bksp": "backspace", "apps": "contextmenu",
    "plus": "+", "equal": "=", "equals": "=", "minus": "-", "comma": ",",
    "period": ".", "slash": "/", "backslash": "\\", "semicolon": ";", "quote": "'",
    "backquote": "`", "bracketleft": "[", "bracketright": "]",
    "mute": "volumemute", "audiovolumemute": "volumemute",
    "audiovolumedown": "volumedown", "audiovolumeup": "volumeup",
    "playpause": "mediaplaypause", "mediaprevious": "mediaprev",
    "mediaprevioustrack": "mediaprev", "medianexttrack": "medianext",
}
_NAMED_VK = {
    "enter": 0x0D, "escape": 0x1B, "tab": 0x09, "space": 0x20, "backspace": 0x08,
    "delete": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23, "up": 0x26,
    "down": 0x28, "left": 0x25, "right": 0x27, "pageup": 0x21, "pagedown": 0x22,
    "capslock": 0x14, "numlock": 0x90, "scrolllock": 0x91, "pause": 0x13,
    "printscreen": 0x2C, "contextmenu": 0x5D,
    # Media keys. 「Volume_Mute」 was refused as an unknown key while the machine was muted.
    "volumemute": 0xAD, "volumedown": 0xAE, "volumeup": 0xAF, "medianext": 0xB0,
    "mediaprev": 0xB1, "mediastop": 0xB2, "mediaplaypause": 0xB3,
    **{f"f{i}": 0x6F + i for i in range(1, 25)},
}
_MOD_VK = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "meta": 0x5B}
# Printable single characters (US layout virtual keys).
_CHAR_VK = {
    **{c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"},
    ";": 0xBA, "=": 0xBB, "+": 0xBB, ",": 0xBC, "-": 0xBD, "_": 0xBD, ".": 0xBE,
    "/": 0xBF, "`": 0xC0, "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
}
# Name -> VK lookup, for callers that ask for one key's code by name.
_VK = {**_CHAR_VK, **_NAMED_VK, **_MOD_VK,
       **{alias: _NAMED_VK[c] for alias, c in _KEY_ALIASES.items() if c in _NAMED_VK},
       "control": 0x11, "volume_mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF}


class KeyCombo:
    """A parsed key combo: a set of modifiers plus exactly one key."""

    __slots__ = ("modifiers", "key")

    def __init__(self, modifiers, key: str) -> None:
        self.modifiers = frozenset(modifiers)
        self.key = key

    @property
    def text(self) -> str:
        mods = [m for m in MODIFIER_ORDER if m in self.modifiers]
        return "+".join(mods + [self.key])

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"KeyCombo({self.text!r})"


def _tokens(raw: str) -> list[str] | None:
    if raw in ("+", "-"):
        return [raw]
    sep = "+" if "+" in raw else ("-" if "-" in raw else "")
    if not sep:
        return [raw]
    tail: list[str] = []
    if raw.endswith(sep + sep):          # 「ctrl++」 / 「ctrl--」: the key IS the separator
        raw, tail = raw[:-2], [sep]
    parts = [p.strip() for p in raw.split(sep)] + tail
    if any(not p for p in parts):        # 「ctrl++w」, a leading or trailing separator
        return None
    return parts


def _key_name(token: str) -> str:
    name = token.strip().lower()
    if len(name) > 1:
        name = name.replace(" ", "").replace("_", "")
    return _KEY_ALIASES.get(name, name)


def parse_combo(key: str) -> KeyCombo | None:
    """'Ctrl+S' / 'shift+ctrl+w' / 'Enter' -> KeyCombo, or None when any part is
    unknown or more than one non-modifier key is named. Pure; no I/O."""
    raw = str(key or "").strip()
    if not raw:
        return None
    tokens = _tokens(raw)
    if not tokens:
        return None
    mods: list[str] = []
    keys: list[str] = []
    for tok in tokens:
        low = tok.strip().lower()
        if low in _MOD_ALIASES:
            mods.append(_MOD_ALIASES[low])
            continue
        name = _key_name(tok)
        if name not in _NAMED_VK and name not in _CHAR_VK:
            return None
        keys.append(name)
    if len(keys) > 1:
        return None
    if not keys:
        # Only modifiers (Win on its own opens Start, Ctrl+Shift switches layout):
        # the last one named is the key being pressed.
        last = mods.pop()
        return KeyCombo(set(mods) - {last}, last)
    return KeyCombo(set(mods), keys[0])


def _combo_vks(combo: KeyCombo) -> list[int]:
    vks = [_MOD_VK[m] for m in MODIFIER_ORDER if m in combo.modifiers]
    key = combo.key
    vk = _MOD_VK.get(key) or _NAMED_VK.get(key) or _CHAR_VK.get(key)
    if key in ("+", "_") and "shift" not in combo.modifiers:
        vks.insert(0, _MOD_VK["shift"])  # '+' is Shift+'=', '_' is Shift+'-'
    vks.append(vk)
    return vks


def _parse_combo(key: str) -> list[int]:
    """Parse a combo into the VK codes to press, or [] when it is not a valid combo."""
    combo = parse_combo(key)
    return _combo_vks(combo) if combo is not None else []


def _extended(vk: int) -> int:
    return KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED_VK else 0


def press_key(key: str) -> bool:
    """Press a named key or shortcut combo (modifiers held, then released).
    An unknown part, or two non-modifier keys, presses NOTHING and returns False."""
    if not _AVAILABLE or not key:
        return False
    vks = _parse_combo(key)
    if not vks:
        return False
    ctypes, INPUT, KEYBDINPUT, u = _structs()
    events = []
    for vk in vks:                                   # press down in order
        events.append(_key_event(ctypes, INPUT, KEYBDINPUT, vk, 0, _extended(vk)))
    for vk in reversed(vks):                         # release in reverse
        events.append(_key_event(ctypes, INPUT, KEYBDINPUT, vk, 0, _extended(vk) | KEYEVENTF_KEYUP))
    arr = (INPUT * len(events))(*events)
    from app.runtime import input_gate

    # The whole combination goes out as ONE batch, or not at all (a modifier never stays down).
    n = input_gate.dispatch("key_press", str(key), lambda: u.SendInput(len(events), arr, ctypes.sizeof(INPUT)),
                            sent_ok=lambda got: True if got == len(events) else (None if got else False))
    return n == len(events)
