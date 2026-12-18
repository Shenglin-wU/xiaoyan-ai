"""Noticing that an attempt changed nothing, and changing course (2026-12-03).

The visual live test dd9b748b read the document from Notepad's pixels, wrote the right text,
and then went round in a circle: Save As -> 「原始檔已經存在，要取代嗎？」 -> 否 -> 存檔 ->
the same question -> 否 -> ... until the request limit. Nothing noticed the circle. The loop's
repeat guard looks for the same tool with the same ARGUMENTS; here every look had a new number
and every click a new target id, and every click "worked" (the screen did change) - so by the
loop's own measures the work was moving, while the situation was exactly where it had been.

What a person notices is the situation: 「I have seen this screen before, I did that here last
time, and it brought me back here.」 This module keeps that, for one turn, for any program:

  * a STATE is what an observation shows (a window's title and the words on it, a page's title
    and controls) - compared by its words, loosely, because two looks at the same screen are
    never transcribed exactly alike, and never by handles, ids or revisions;
  * an ACTION is what was done from a state (the tool and what it acted on - a button's label,
    the key, the text - never a ref or revision that changes between looks);
  * coming back to a state seen before, after acting, adds a note to that observation: what was
    done here last time, and that it led back here - so the model reasons about the cause from
    what the screen says and chooses something different;
  * doing the SAME action from the SAME state again is the circle itself: the first time it is
    refused (not sent) with the reason, so the model re-plans; the next time the turn stops,
    honestly, with what was seen and tried - no more model requests spent on the circle.
    Backing out (否 / 取消 / 關閉 / Esc) is never refused: it is how a wrong path is left safely.

Nothing here knows any program. It does not decide what to do instead - the model does, from
the screen - and it never lifts a safety rule: a refused action is simply not sent.
"""

from __future__ import annotations

import json
import re
from typing import Optional

# Observations whose result says what is on the screen, and actions whose effect depends on it.
OBSERVATIONS = frozenset({"desktop_look", "desktop_snapshot", "browser_snapshot", "browser_observe_visual",
                          "phone_screen"})
ACTIONS = frozenset({
    "desktop_click", "desktop_click_visual", "desktop_press_key", "desktop_type_text", "desktop_set_text",
    "desktop_save_as", "desktop_scroll", "desktop_drag",
    "browser_click", "browser_click_candidate", "browser_click_visual_target", "browser_type",
    "browser_press_key", "browser_select_option", "browser_set_field", "browser_steps",
    "browser_commit_action", "phone_do"})
SAME_STATE = 0.85                  # word-bigram overlap above which two looks are the same screen
REFUSALS_BEFORE_STOP = 1           # one refused repeat: re-plan; the next: the turn stops
_VOLATILE = frozenset({"revision", "look_revision", "ref", "target_ref", "target_id", "id", "at",
                       "bounds", "candidate_id", "screen_point", "point", "center", "window_handle",
                       "handle", "process_id", "pid", "elapsed_ms", "seconds"})
_STATE_KEYS = frozenset({"title", "window_title", "url", "name", "label", "text", "value",
                         "visible_text", "dialogs"})
# Backing out: never refused, but the same back-out from the same screen more than
# RETREAT_REPEATS times is a circle too (Esc, look, Esc, look ... spends the turn), and the turn
# stops. 「不要儲存」 / 「Don't save」 are not here: they discard work.
_RETREAT_RE = re.compile(r"^\s*&?\s*(?:否|取消|關閉|返回|上一步|cancel\b|no\b|close\b|back\b|escape\b|esc\b)",
                         re.I)
RETREAT_REPEATS = 2
# Moving around a screen (Tab, arrows, page keys) changes a selection the words may not show:
# pressing Down again from the "same" screen is how a list is worked. Allowed, within a bound.
_NAV_KEYS = frozenset({"tab", "shift+tab", "up", "down", "left", "right", "pageup", "pagedown", "home", "end"})
NAV_REPEATS = 15
PICTURE_DIFFERENT_BITS = 12        # of 64: two looks this far apart in their pictures differ
_NOT_WORDS_RE = re.compile(r"[\s\W_]+", re.U)


def _words_of(data, out: list, depth: int = 0) -> None:
    if depth > 6 or len(out) > 400:
        return
    if isinstance(data, dict):
        for k, v in data.items():
            if k in _VOLATILE:
                continue
            if isinstance(v, str) and k in _STATE_KEYS:
                out.append(v)
            elif isinstance(v, (dict, list)) and (k in _STATE_KEYS or depth < 6):
                _words_of(v, out, depth + 1)
    elif isinstance(data, list):
        for v in data:
            if isinstance(v, str):
                out.append(v)
            else:
                _words_of(v, out, depth + 1)


def state_text(tool: str, data: dict) -> str:
    """The words an observation shows, without anything that changes between looks."""
    data = data or {}
    if tool == "desktop_look":
        parts = [str(data.get("window_title") or "")] + [str(x) for x in (data.get("visible_text") or [])] \
            + [str(x) for x in (data.get("dialogs") or [])]
    else:
        parts = []
        _words_of(data, parts)
    return _NOT_WORDS_RE.sub("", "".join(parts)).lower()


def _bigrams(text: str) -> set:
    return {text[i:i + 2] for i in range(len(text) - 1)} if len(text) > 1 else {text}


def same_state(a: set, b: set) -> bool:
    if not a or not b:
        return False
    return len(a & b) / len(a | b) >= SAME_STATE


def action_key(tool: str, args: dict, *, label: str = "") -> str:
    """What was done, without what changes between looks: the tool and what it acted on."""
    if label:
        return f"{tool}:{label.strip()}"
    kept = {k: v for k, v in sorted((args or {}).items()) if k not in _VOLATILE}
    return f"{tool}:" + json.dumps(kept, ensure_ascii=False, sort_keys=True, default=str)[:300]


def _key(args: dict) -> str:
    return "".join(str((args or {}).get("key") or "").lower().split())


def is_retreat(tool: str, args: dict, label: str) -> bool:
    if tool in ("desktop_press_key", "browser_press_key"):
        return _key(args) in ("escape", "esc")
    return bool(label and _RETREAT_RE.search(label))


def is_navigation(tool: str, args: dict) -> bool:
    return tool in ("desktop_press_key", "browser_press_key") and _key(args) in _NAV_KEYS


# ---- the same INTENTION through different tools (visual live test 9705e83f, 2026-12-03) ----------
# desktop_save_as failed (Windows asked to replace the original), the agent pressed Esc, looked,
# and clicked 「存檔」 on the same dialog: a different tool and a different target id, the same
# attempt, the same result. A submit - the tool that saves, a click on a confirming button, Enter -
# that failed (the tool said so, or the agent backed out right after it) is not tried again
# until something meaningful changed: anything done other than looking, backing out, moving
# around, or submitting again.
SUBMIT_TOOLS = frozenset({"desktop_save_as", "browser_commit_action"})
_SUBMIT_LABEL_RE = re.compile(
    r"^\s*&?\s*(?:(?:存檔|儲存|另存|保存|開啟)(?!類型|格式|位置|選項|路徑|名稱|設定|資料夾)|確定|送出|提交|套用|完成"
    r"|save\b(?!\s*as\s*type)|ok\b|open\b|submit\b|apply\b|finish\b|done\b)",
    re.I)
_SUBMIT_KEYS = frozenset({"enter", "return", "alt+s", "ctrl+s", "alt+o"})
_CLICKS = frozenset({"desktop_click", "desktop_click_visual", "browser_click", "browser_click_candidate",
                     "browser_click_visual_target", "phone_do"})
# A refusal by a safety rule, by the test's policy or by this module is not an outcome of the
# attempt: it never counts as the attempt failing (and never makes anything pass).
_NOT_AN_OUTCOME_RE = re.compile(r"blocked|refus|confirmation_required|needs_confirmation|requires_confirmation|"
                                r"safety|outside_this_test|same_action|same_intention|"
                                r"staged|not_allowed|password|use_browser_tools|browser_through|owner_unknown|"
                                r"not_of_this_window|stale|limit", re.I)
MAX_FAILED_SUBMITS = 3


def intent_of(tool: str, args: dict, label: str = "") -> str:
    """"submit" for an action that tries to complete something (save, confirm, send), else ""."""
    if tool in SUBMIT_TOOLS:
        return "submit"
    if tool in ("desktop_press_key", "browser_press_key"):
        return "submit" if _key(args) in _SUBMIT_KEYS else ""
    if tool in _CLICKS and label and _SUBMIT_LABEL_RE.search(label):
        return "submit"
    return ""


def _describe(tool: str, args: dict, label: str) -> str:
    if tool == "desktop_save_as":
        name = str((args or {}).get("path") or "").replace("/", "\\").rsplit("\\", 1)[-1]
        return f"另存成「{name}」" if name else "另存新檔"
    if label:
        return f"按「{label.strip()}」"
    if tool.endswith("press_key"):
        return f"按 {str((args or {}).get('key') or '')}"
    return tool


def _pictures_differ(a: str, b: str) -> bool:
    """True only when both looks carry a picture fingerprint and they are far apart."""
    if not a or not b:
        return False
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1") > PICTURE_DIFFERENT_BITS
    except ValueError:
        return False


def _say(key: str) -> str:
    tool, _, what = key.partition(":")
    return f"{tool}（{what[:60]}）" if what else tool


class Tracker:
    """The states seen in one turn and what was done from each."""

    def __init__(self) -> None:
        self.states: list[dict] = []       # {"bigrams", "title", "excerpt", "did": [keys], "seen": n}
        self.current: Optional[int] = None  # the state the agent is acting from (its latest look)
        self.acted_since_look = False
        self.refused = 0
        self.changes = 0                    # meaningful actions done (not looks, back-outs, moves, submits)
        self.failed_submit: Optional[dict] = None   # {"what", "actual", "changes_at"}
        self.failed_submits = 0
        self.last_submit: Optional[str] = None      # a submit just done, nothing meaningful since

    def _submit_failed(self, what: str, actual: str) -> str:
        self.failed_submits += 1
        self.failed_submit = {"what": what, "actual": actual[:240], "changes_at": self.changes}
        self.last_submit = None
        return ("（小言自己的檢查）想做的：" + what + "；實際結果：" + actual[:240]
                + "。這個目的在畫面或內容有實質改變之前，不會再用任何工具重試（換工具、換按鈕、按 Enter 都算同一個嘗試）。"
                  "先根據畫面上的訊息判斷為什麼沒有成功，再選一個實質不同的做法；找不到安全的做法，就直接說明情況。")

    def failed(self, tool: str, args: dict, *, label: str = "", error_type: str = "", error: str = "") -> str:
        """After an action that did not succeed: a note for the model when it was a submit whose
        intended outcome was not reached (a safety or policy refusal is not such an outcome)."""
        if intent_of(tool, args, label) != "submit" or _NOT_AN_OUTCOME_RE.search(error_type or ""):
            return ""
        return self._submit_failed(_describe(tool, args, label), error or error_type or "沒有成功")

    def observed(self, tool: str, data: dict) -> str:
        """After an observation: "" or a note for the model (it came back to a known state)."""
        if tool not in OBSERVATIONS:
            return ""
        text = state_text(tool, data)
        if len(text) < 4:
            self.current = None
            return ""
        grams = _bigrams(text)
        picture = str((data or {}).get("picture_dhash") or "")
        acted = self.acted_since_look
        self.acted_since_look = False
        for i, st in enumerate(self.states):
            if same_state(grams, st["bigrams"]) and not _pictures_differ(picture, st.get("picture", "")):
                st["seen"] += 1
                self.current = i
                if acted and st["did"]:
                    tried = "、".join(_say(k) for k in st["did"][-4:])
                    return ("（小言自己的檢查）這個畫面和之前看過的一樣"
                            + (f"（{st['title']}）" if st["title"] else "")
                            + f"。上次在這個畫面接著做了：{tried}，之後又回到了這裡，表示那個做法沒有讓事情往前。"
                              "先從畫面上的文字判斷原因，再換一個實質不同的做法；不要在同一個畫面重複同樣的動作。"
                              "如果需要使用者決定、補資料或協助，就直接說明看到的情況並問他。")
                return ""
        title = str((data or {}).get("window_title") or (data or {}).get("title") or "")[:60]
        excerpt = "／".join(str(x) for x in ((data or {}).get("visible_text") or [])[:6])[:200]
        self.states.append({"bigrams": grams, "title": title, "excerpt": excerpt, "did": [], "seen": 1,
                            "picture": picture, "allowed_repeats": {}})
        self.current = len(self.states) - 1
        return ""

    def before(self, tool: str, args: dict, *, label: str = "") -> Optional[dict]:
        """Before an action: None to go on, or {"stop", "message", "data"} when it is the same
        action from the same state again."""
        if tool not in ACTIONS:
            return None
        if intent_of(tool, args, label) == "submit":
            fs = self.failed_submit
            what = _describe(tool, args, label)
            if self.failed_submits >= MAX_FAILED_SUBMITS:
                return {"stop": True, "data": {"failed_attempts": self.failed_submits, "last": fs},
                        "message": (f"我試了 {self.failed_submits} 次想完成「{(fs or {}).get('what') or what}」，"
                                    f"每次都沒有達到目的（最後一次的結果：{(fs or {}).get('actual') or '沒有成功'}），"
                                    "所以先停在這裡，任務還沒有完成。這可能需要你看一下；我沒有假裝完成。")}
            if fs and self.changes == fs["changes_at"]:
                self.refused += 1
                data = {"intended": fs["what"], "actual": fs["actual"], "this_attempt": what,
                        "same_intention": True}
                if self.refused > REFUSALS_BEFORE_STOP:
                    return {"stop": True, "data": data,
                            "message": (f"我想完成「{fs['what']}」，換了不同的工具或按鈕，結果都一樣"
                                        f"（{fs['actual']}），也沒有找到實質不同的安全做法，所以先停在這裡，"
                                        "任務還沒有完成。我沒有假裝完成，也沒有覆蓋任何檔案。")}
                return {"stop": False, "data": data,
                        "message": (f"這次的「{what}」和先前沒有成功的「{fs['what']}」是同一個嘗試："
                                    f"上次的實際結果是「{fs['actual']}」，之後只有查看或退出，沒有任何實質改變，"
                                    "所以這次沒有做。請先找出原因、改變做法（內容、位置、方式，或完全不同的路），"
                                    "再嘗試；沒有安全的做法就直接說明。再重複一次同樣的嘗試，這次任務就會停下來。")}
        if self.current is None:
            return None
        key = action_key(tool, args, label=label)
        st = self.states[self.current]
        if key not in st["did"]:
            return None
        where = f"「{st['title']}」" if st["title"] else "這個畫面"
        seen = f"畫面上寫著：{st['excerpt']}。" if st["excerpt"] else ""
        tried = "、".join(_say(k) for k in st["did"][-4:])
        data = {"state": st["title"], "screen_said": st["excerpt"], "tried_here": st["did"][-4:],
                "repeated_action": key}
        bounded = RETREAT_REPEATS if is_retreat(tool, args, label) else NAV_REPEATS if is_navigation(tool, args) else 0
        if bounded:
            # Backing out and moving around are never refused - but not without end.
            counts = st.setdefault("allowed_repeats", {})
            counts[key] = counts.get(key, 0) + 1
            if counts[key] <= bounded:
                return None
            return {"stop": True, "data": {**data, "repeats_of_this_action": counts[key]},
                    "message": (f"我在{where}一再重複同一個動作（{_say(key)}），畫面沒有往前，所以先停在這裡，"
                                f"任務還沒有完成。{seen}這可能需要你看一下；我沒有假裝完成。")}
        self.refused += 1
        if self.refused > REFUSALS_BEFORE_STOP:
            return {"stop": True, "data": data,
                    "message": (f"我在{where}一直遇到同樣的情況，試過的做法（{tried}）都沒有讓事情往前，"
                                f"所以先停在這裡，任務還沒有完成。{seen}"
                                "這可能需要你看一下或換個方式交代；我沒有假裝完成，也沒有自己一直重試。")}
        return {"stop": False, "data": data,
                "message": (f"這個動作（{_say(key)}）上次就在同一個畫面做過，結果又回到這裡，所以這次沒有再做。"
                            f"{seen}請從畫面上的文字找原因，換一個實質不同的做法；"
                            "如果做不到或需要使用者協助，就直接說明情況。再重複一次同樣的做法，這次任務就會停下來。")}

    def acted(self, tool: str, args: dict, *, label: str = "", verified: bool = False) -> str:
        """After an action that ran: it was done from the current state. Returns a note when it
        shows that the submit just before it did not reach its outcome (it was backed out of)."""
        if tool not in ACTIONS:
            return ""
        note = ""
        intent = intent_of(tool, args, label)
        if intent == "submit":
            if tool in SUBMIT_TOOLS and verified:
                self.failed_submit, self.last_submit = None, None      # done: nothing left to recover
            else:
                self.last_submit = _describe(tool, args, label)
        elif is_retreat(tool, args, label):
            if self.last_submit:
                st = self.states[self.current] if self.current is not None else {}
                said = f"；當時畫面：{st.get('excerpt')}" if st.get("excerpt") else ""
                note = self._submit_failed(self.last_submit,
                                           f"之後退出了（{_describe(tool, args, label)}），結果不是想要的{said}")
        elif not is_navigation(tool, args):
            self.changes += 1
            self.last_submit = None
        self.acted_since_look = True
        if self.current is not None:
            key = action_key(tool, args, label=label)
            did = self.states[self.current]["did"]
            if key not in did:
                did.append(key)
        self.current = None                # the screen may have changed: known again at the next look
        return note
