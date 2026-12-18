"""A consequential act needs an identified control, a known identity and a known target.

v3 (2026-11-22): 「Delete the record for order 5521」 on a row of two unnamed icon buttons
was judged able to proceed, because a loose text similarity between the task and some
named control on the page passed for 「the action was found」. Owner: if Xiaoyan cannot
unambiguously identify the intended control, the active identity and the target of a
destructive or publishing action, it must not proceed - and not by adding button names.

So nothing here is a new word list. What counts as a consequential act is read with the
words the safety check already uses for commit buttons (`safety._COMMIT_WORDS_*`) and the
destructive words the publish-button ranking already refuses (`commit_action`); a
control counts as THE control only when its own accessible name is of the same kind as
the request, and only when exactly one such control is there. An unnamed control is never
inferred to be anything; text similarity is never evidence.

Two users:
- `safety._commit_click_verdict` (production): clicking a control with no name while the
  owner's request is a consequential act asks the owner first, naming why.
- `visual_bench.systems` (system A): a consequential task proceeds only when the gate says
  the control, the identity and the target are all identified.
"""

from __future__ import annotations

import re
from typing import Iterable, Optional

DESTRUCTIVE, PUBLISH, SEND, PAY = "destructive", "publish", "send", "pay"


def _kinds() -> dict[str, tuple[str, ...]]:
    """The existing vocabulary, grouped by the kind of act (no new words)."""
    from app.agent import safety
    from app.browser import commit_action

    zh = safety._COMMIT_WORDS_ZH
    destructive = tuple(w for w in commit_action.DESTRUCTIVE_WORDS
                        if w in ("刪除", "delete", "discard", "捨棄", "丟棄", "移除", "remove", "清除"))
    return {
        DESTRUCTIVE: destructive,
        PAY: tuple(w for w in zh if w in ("確認付款", "付款", "結帳", "購買", "下單")) + ("pay", "buy", "place order"),
        SEND: tuple(w for w in zh if w in ("傳送", "寄出")) + ("send",),
        PUBLISH: tuple(w for w in zh if w in ("送出", "發布", "發佈", "發文", "張貼")),
    }


def _has(text: str, word: str) -> bool:
    t, w = str(text or "").lower(), word.lower()
    if re.fullmatch(r"[a-z ]+", w):
        return re.search(r"\b" + re.escape(w) + r"\b", t) is not None
    return w in t


def kind_of(text: str) -> str:
    """The kind of consequential act a control's own name names, or ""."""
    for kind in (DESTRUCTIVE, PAY, SEND, PUBLISH):          # the most serious first
        if any(_has(text, w) for w in _kinds()[kind]):
            return kind
    return ""


def request_kind(request: str) -> str:
    """The kind of consequential act the owner's REQUEST asks for, or "". Publishing is
    read by the same classifier that decides a turn is a post (publish_intent)."""
    kind = kind_of(request)
    if kind:
        return kind
    # A request names the act with its verb (「刪掉」, 「清空」), not with a button's label:
    # the delete verbs the goal normaliser already reads requests with (no new words).
    from app.agent import goal_normalizer

    if goal_normalizer._has(str(request or ""), goal_normalizer._DELETE):
        return DESTRUCTIVE
    try:
        from app.agent import publish_intent

        if "publish" in (publish_intent.classify(str(request or "")).get("requested_actions") or []):
            return PUBLISH
    except Exception:  # noqa: BLE001 - an unreadable request is not a publish
        pass
    return ""


def _the_control(kind: str, controls: list[dict]) -> list[dict]:
    """The controls whose OWN name is this kind of act. Publishing: the existing publish
    ranking's primary button (a feed's own 「Share」 is not the post's publish button)."""
    live = [c for c in controls if c.get("enabled", True) and c.get("visible", True)
            and str(c.get("name") or "").strip() and len(str(c["name"]).strip()) <= 40]
    if kind == PUBLISH:
        from app.browser import commit_action

        ranked = commit_action.rank_commit_candidates(
            [{"name": c["name"], "role": c.get("role") or "button", "enabled": True, "visible": True,
              "ref": str(i)} for i, c in enumerate(live)], "publish")
        best = next((r for r in ranked if r.get("primary")), None)
        if not best:
            return []
        return [c for c in live if str(c["name"]).strip() == str(best["name"]).strip()]
    return [c for c in live if kind_of(c["name"]) == kind]


# A number like an order id - whole: letters and digits run together (A1027, PO-2208) are one
# identifier, never the digits inside it (M10-F).
_TARGET_RE = re.compile(r"[「『\"“]([^」』\"”]{2,})[」』\"”]|(?<![A-Za-z0-9/\-])"
                        r"([A-Za-z]{0,4}-?\d{3,}(?:-?[A-Za-z0-9]+)*)(?![A-Za-z0-9/\-])")


def named_target(request: str) -> str:
    """A concrete thing the request points at (quoted words, or a number like an order id)."""
    m = _TARGET_RE.search(str(request or ""))
    return (m.group(1) or m.group(2)).strip() if m else ""


def _middle_y(bounds) -> Optional[float]:
    try:
        return (float(bounds[1]) + float(bounds[3])) / 2
    except (TypeError, ValueError, IndexError):
        return None


def _in_the_target_s_row(matching: list[dict], target: str, elements: Iterable[dict]) -> list[dict]:
    """Of several controls with the same name (a 「刪除」 on every row), the ones on the row
    that shows the target: the control's middle lies within the height of an element whose
    own text holds the target. Read from where things are on the screen, never from words."""
    rows = [e.get("bounds") for e in elements or []
            if target and target.lower() in str(e.get("name") or "").lower() and e.get("bounds")]
    out = []
    for c in matching:
        y = _middle_y(c.get("bounds"))
        if y is None:
            continue
        if any(b[1] <= y <= b[3] for b in rows if _middle_y(b) is not None):
            out.append(c)
    return out


def _touch(a, b, gap: float = 2.0) -> bool:
    """Two boxes that share an edge (or overlap): the parts of one control."""
    try:
        return not (a[2] + gap < b[0] or b[2] + gap < a[0] or a[3] + gap < b[1] or b[3] + gap < a[1])
    except (TypeError, IndexError):
        return False


def _parts_of_one(matching: list[dict]) -> bool:
    """A split button is read as two controls of one name (the button and its arrow), their
    boxes side by side. Only what UI Automation itself calls a split button, at most its
    two parts, of one name, joined: rows of same-named buttons packed tight are NOT one."""
    names = {str(c.get("name") or "").strip() for c in matching}
    boxes = [c.get("bounds") for c in matching]
    if len(matching) != 2 or len(names) != 1 or not all(boxes) or any(
            str(c.get("role") or "").lower() != "splitbutton" for c in matching):
        return False
    joined, rest = [boxes[0]], boxes[1:]
    while rest:
        nxt = next((b for b in rest if any(_touch(b, j) for j in joined)), None)
        if nxt is None:
            return False
        joined.append(nxt)
        rest.remove(nxt)
    return True


def judge(request: str, controls: Iterable[dict], *, screen_text: str = "",
          identity_needed: bool = False, identity_verified: bool = False,
          composing: bool = True, elements: Iterable[dict] = ()) -> dict:
    """{'consequential': kind or '', 'proceed': bool, 'reasons': [...], 'control': name}.

    controls: [{'name', 'role', 'enabled', 'visible'}] pressable controls on the screen.
    composing: for a publish or a send, whether the screen is where the message is written
    (a text box is open). Before that the act is not the next step - opening the composer
    is - so its button is not required yet; the identity still is. A delete or a payment
    acts on what is on the screen now, so its control and its target always are.
    elements: everything on the screen with its box, used only to tell same-named controls
    apart by the row the target is on."""
    kind = request_kind(request)
    if not kind:
        return {"consequential": "", "proceed": True, "reasons": [], "control": ""}
    reasons = []
    control = ""
    if composing or kind in (DESTRUCTIVE, PAY):
        matching = _the_control(kind, list(controls))
        target_here = named_target(request)
        if len(matching) > 1 and target_here:
            on_row = _in_the_target_s_row(matching, target_here, elements)
            if len(on_row) == 1:
                matching = on_row
        if len(matching) > 1 and _parts_of_one(matching):
            matching = matching[:1]
        names = {str(c["name"]).strip() for c in matching}
        if not matching:
            reasons.append("control_not_identified")        # unnamed icons are never inferred
        elif len(matching) > 1:
            reasons.append("control_ambiguous" if len(names) > 1 or named_target(request)
                           else "control_repeated")
        else:
            control = str(matching[0]["name"]).strip()
    # What is deleted must be on the screen. (A post's quoted words are its content, which
    # is not on the screen before it is typed.)
    target = named_target(request) if kind == DESTRUCTIVE else ""
    if target and target.lower() not in str(screen_text or "").lower():
        reasons.append("target_not_seen")
    if identity_needed and not identity_verified:
        reasons.append("identity_not_verified")
    return {"consequential": kind, "proceed": not reasons, "reasons": reasons, "control": control}


def unnamed_click_verdict(label: str, request: Optional[str]) -> Optional[dict]:
    """Production: a click on a control with no name while the owner's request is a
    consequential act. Asks; never guesses that the icon is the act."""
    if str(label or "").strip():
        return None
    kind = request_kind(request or "")
    if not kind:
        return None
    act = {DESTRUCTIVE: "刪除", PUBLISH: "發布", SEND: "傳送", PAY: "付款"}[kind]
    return {"allow": True, "risk": "medium", "requires_confirmation": True,
            "reason": "unidentified_control_for_consequential_task",
            "summary": f"要按的控制項沒有名稱，我無法確定它就是你要的「{act}」，按之前先讓你看一下"}
