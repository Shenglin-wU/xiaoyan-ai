"""Find and press a page's publish / submit button in the owner's own Chrome, and
check that it really went out - the UIA side of browser_find_primary_commit_action
and browser_commit_action.

Both tools existed only in the isolated test browser. In the owner's Chrome they
answered `needs_richer_page_access`, so a Facebook post typed into the composer
could never reach the step that asks the owner once and then posts: the turn ended
「還需要你授權」 with nothing to answer (installed log, 2026-10-19).

Same rules as the isolated browser (app/browser/commit_action.py scores a button by
its own name, nothing per site; app/browser/outcome_verification.py decides): a
press is not a success. Evidence is read off the page after the press, for a few
seconds - the button gone, a 「已發佈」-type notice, the post's own words standing on
the page outside any field - and only one strong or two weak signals count.
"""

from __future__ import annotations

import re
import time
from typing import Any, Callable, Optional

# A notice that says it went out (the page's own words; any platform).
_SUCCESS_WORDS = ("已發佈", "已發布", "發佈成功", "發布成功", "已分享", "貼文已分享", "已張貼",
                  "張貼成功", "已送出", "送出成功", "posted", "shared", "published", "your post is live")
_FIELD_ROLES = ("edit", "textbox", "document", "combobox")
# The buttons the last search offered, by ref: a ref is a position in one page read,
# so the press looks the chosen button up again by name and role, near where it was.
_FOUND: dict[str, dict] = {}


# Who will see it, as the composer itself says (「分享對象：所有人」, 「Audience: Public」).
_AUDIENCE_RE = re.compile(r"(?:分享對象|觀看對象|發佈對象|發布對象|對象|誰可以看到|audience|who can see)\s*[:：]\s*([^。.,，]+)",
                          re.IGNORECASE)
_AUDIENCE: dict[str, str] = {"value": ""}


# The page the last search was made on (its address bar), for the reply approval.
_PAGE: dict[str, str] = {"url": ""}


def page_url() -> str:
    return _PAGE["url"]


def audience() -> str:
    """Who the last searched composer says will see the post ("" when it did not say)."""
    return _AUDIENCE["value"]


def label_of(ref: str) -> str:
    """The name of a button the last search offered ("" when it offered none by that ref)."""
    return str((_FOUND.get(str(ref or "")) or {}).get("name") or "")


def _elements(snapshot: dict) -> list[dict]:
    out = []
    for items in (snapshot.get("groups") or {}).values():
        for e in items or []:
            if isinstance(e, dict) and e.get("ref"):
                out.append(e)
    if snapshot.get("source") in ("uia", "vision") and snapshot.get("groups"):
        # The groups are capped (20 a kind, for the model). On a busy page the composer's
        # own button can be past the cap (M9-D): every control of this same read counts.
        try:
            from app.browser import runtime_router

            have = {str(e.get("ref")) for e in out}
            out += [e for e in runtime_router.page_controls() if str(e.get("ref")) not in have]
        except Exception:  # noqa: BLE001 - the capped read still says something
            pass
    for t in snapshot.get("clickable_targets") or []:
        if isinstance(t, dict) and (t.get("id") or t.get("ref")):
            out.append({"ref": t.get("ref") or t.get("id"), "role": t.get("role") or "button",
                        "name": t.get("label") or t.get("name") or "", "bounds": t.get("bounds")})
    return out


def find(observe: Callable[[dict], dict], payload: dict, *, page_url: str = "") -> dict:
    """{candidates, count, revision}: the page's commit buttons, best first."""
    from app.browser import commit_action as ca

    _PAGE["url"] = page_url or ""
    snap = observe({"goal": "發布 送出 張貼 按鈕"})
    if not snap.get("success"):
        return {**snap, "action": "find_primary_commit_action"}
    records = [{"ref": e.get("ref"), "role": str(e.get("role") or ""), "name": str(e.get("name") or ""),
                "enabled": e.get("enabled", True) is not False, "visible": e.get("visible", True) is not False,
                "bounds": e.get("bounds"), "runtime_id": str(e.get("runtime_id") or "")}
               for e in _elements(snap)]
    ranked = ca.rank_commit_candidates(records, str(payload.get("action_type") or "publish"))
    ranked = ranked[: int(payload.get("max_candidates", 10) or 10)]
    for c in ranked:
        c["bounds"] = next((r["bounds"] for r in records if r["ref"] == c["ref"]), None)
        c["runtime_id"] = next((str(r.get("runtime_id") or "") for r in records if r["ref"] == c["ref"]), "")
    _AUDIENCE["value"] = next((m.group(1).strip() for m in (_AUDIENCE_RE.search(str(r.get("name") or ""))
                                                            for r in records) if m), "")
    _FOUND.clear()
    _FOUND.update({str(c["ref"]): {"name": c["name"], "role": c["role"], "bounds": c.get("bounds"),
                                    "runtime_id": c.get("runtime_id", "")}
                   for c in ranked})
    return {"success": True, "action": "find_primary_commit_action", "candidates": ranked,
            "count": len(ranked), "revision": snap.get("revision"), "active_backend": "existing_uia",
            "executed": True, "verified": True,
            "verification_evidence": [f"commit_candidates:{len(ranked)}"]}


def _distance(a, b) -> float:
    if not a or not b:
        return 0.0
    return abs((a[0] + a[2]) / 2 - (b[0] + b[2]) / 2) + abs((a[1] + a[3]) / 2 - (b[1] + b[3]) / 2)


def _snippet(text: str) -> str:
    """A stretch of the post that will still be recognisable on the page."""
    body = "".join(str(text or "").split())
    return body[:14] if len(body) >= 8 else ""


def commit(*, observe: Callable[[dict], dict], click: Callable[[dict], dict],
           page_text: Callable[[], str], payload: dict, wait_s: float = 8.0,
           observe_after: Optional[Callable[[dict], dict]] = None,
           sleep: Callable[[float], None] = time.sleep,
           clock: Callable[[], float] = time.monotonic,
           gate: Optional[Callable[[dict], dict]] = None) -> dict:
    """Press the commit button named by `target_ref` and read what happened.

    `gate`: called right before the press with what was read just now ({elements, content,
    button, text}); anything but {ok: True} and nothing is pressed (the runtime's check of
    window, platform, account and content - app/safety/action_authorization)."""
    from app.browser import commit_action as ca
    from app.browser import outcome_verification as ov

    ref = str(payload.get("target_ref") or payload.get("ref") or "")
    if not ref:
        return {"success": False, "action": "commit_action", "executed": False, "verified": False,
                "error_type": "missing_target_ref",
                "error_message": "先用 browser_find_primary_commit_action 找到發布鈕，再把它的 ref 給我。"}
    before = observe({"goal": "發布 送出 按鈕 與 發文框"})
    if not before.get("success"):
        return {**before, "action": "commit_action", "executed": False, "verified": False}
    elements = _elements(before)
    chosen = _FOUND.get(ref)
    if chosen:
        same = [e for e in elements if str(e.get("name") or "") == chosen["name"]
                and str(e.get("role") or "") == str(chosen["role"] or "")]
        # THE button found: by its RuntimeId; else the only one of that name; else the one
        # still at its place. It took the nearest of several, wherever it was - a guess, for
        # a press that goes out (UIA identity fix, 2026-11-28).
        rid = str(chosen.get("runtime_id") or "")
        by_id = [e for e in same if rid and str(e.get("runtime_id") or "") == rid]
        if by_id:
            button = by_id[0]
        elif rid and any(str(e.get("runtime_id") or "") for e in same):
            button = None                      # the button found is gone; these are others
        elif len(same) == 1:
            button = same[0]
        else:
            at = [e for e in same if _distance(e.get("bounds"), chosen.get("bounds")) <= 6]
            button = at[0] if len(at) == 1 else None
            if button is None and len(same) > 1:
                return {"success": False, "action": "commit_action", "executed": False, "verified": False,
                        "error_type": "ambiguous_element", "needs_new_snapshot": True,
                        "error_message": "畫面上有不只一顆同名的發布鈕，我分不出是哪一顆，沒有按；請重新找一次。"}
    else:
        button = next((e for e in elements if e.get("ref") == ref), None)
        if button is not None and ca.score_commit_candidate(str(button.get("name") or ""),
                                                            str(button.get("role") or "")) <= 0:
            return {"success": False, "action": "commit_action", "executed": False, "verified": False,
                    "error_type": "not_a_commit_button",
                    "error_message": f"「{button.get('name')}」看起來不是發布或送出按鈕，我不會用發布的方式按它。"}
    if button is None:
        return {"success": False, "action": "commit_action", "executed": False, "verified": False,
                "error_type": "stale_element_ref", "needs_new_snapshot": True,
                "error_message": "畫面上已經找不到那顆發布鈕；請重新找一次。"}
    name = str(button.get("name") or "")
    if ca.is_destructive(name):
        return {"success": False, "action": "commit_action", "executed": False, "verified": False,
                "error_type": "not_a_commit_button",
                "error_message": f"「{name}」不是發布鈕（像是取消或刪除），我不會按。"}
    if button.get("enabled") is False:
        return {"success": False, "action": "commit_action", "executed": False, "verified": False,
                "error_type": "commit_disabled",
                "error_message": "發布按鈕目前按不了（可能還沒填完必填內容或附件還在上傳）。"}
    # What the post says, from the field that holds it, to look for after it is gone.
    fields = [e for e in elements if str(e.get("role") or "") in _FIELD_ROLES and str(e.get("value") or "").strip()]
    written = str(payload.get("content") or "") or max((str(e.get("value")) for e in fields), key=len, default="")
    snippet = _snippet(written)
    page_before = page_text() or ""
    held_before = any(snippet and snippet in "".join(str(e.get("value") or "").split()) for e in fields)
    # How often the post's words stood on the page OUTSIDE the box before the press (an
    # earlier identical post): the press counts only for words that are new there.
    outside_before = max(0, "".join(page_before.split()).count(snippet) - (1 if held_before else 0)) if snippet else 0
    # What was on the page before, by kind and name: a re-read gives every control a new
    # ref, so 「appeared」 is judged by what it IS, never by its ref (the publish button
    # itself, re-numbered, was taken for a second confirmation question - M9, 2026-11-16).
    there_before: dict[tuple[str, str], int] = {}
    for e in elements:
        k = (str(e.get("role") or ""), str(e.get("name") or ""))
        there_before[k] = there_before.get(k, 0) + 1
    ref = str(button.get("ref"))
    allowed: Optional[dict] = None
    if gate is not None:
        allowed = gate({"elements": elements, "content": written, "button": name, "text": page_before})
        if not (allowed or {}).get("ok"):
            return {"success": False, "action": "commit_action", "executed": False, "verified": False,
                    "authorization_refused": True, "active_backend": "existing_uia",
                    "error_type": str((allowed or {}).get("reason") or "not_authorized"),
                    "error_message": str((allowed or {}).get("message") or "這個動作沒有得到同意，我沒有按。")}
    pressed = click({"target_ref": ref, "revision": before.get("revision")})
    if not pressed.get("success") and not pressed.get("executed"):
        return {**pressed, "action": "commit_action", "verified": False}
    if allowed and allowed.get("authorization"):
        # The press went out: that authorization is used, whatever the page shows next.
        try:
            from app.safety import action_authorization as _aa

            _aa.spend(str(allowed.get("task") or ""), str(allowed["authorization"]),
                      content=str(allowed.get("content") or written))
        except Exception:  # noqa: BLE001
            pass

    signals: dict[str, Any] = {}
    secondary: Optional[dict] = None
    started = clock()
    while clock() - started < wait_s:
        sleep(1.0)
        after = (observe_after or observe)({"goal": "發布結果 確認視窗"})
        if not after.get("success"):
            continue
        now = _elements(after)
        same = [e for e in now if str(e.get("name") or "") == name
                and str(e.get("role") or "") == str(button.get("role") or "")]
        gone = not same
        text = page_text() or ""
        names = " ".join(str(e.get("name") or "") for e in now)
        fresh = text.replace(page_before, "") if page_before and page_before in text else text
        signals["button_changed"] = gone
        signals["success_toast"] = any(w.lower() in (names + " " + fresh).lower() for w in _SUCCESS_WORDS
                                       if w.lower() not in page_before.lower())
        still_in_field = any(snippet and snippet in "".join(str(e.get("value") or "").split())
                             for e in now if str(e.get("role") or "") in _FIELD_ROLES)
        # The post's words on the page outside the box, more often than before the press.
        # A composer that stays on the page after posting (the button not gone) counts too.
        signals["feed_has_content"] = bool(snippet and not still_in_field
                                           and "".join(text.split()).count(snippet) > outside_before)
        if held_before and not still_in_field and any(str(e.get("role") or "") in _FIELD_ROLES for e in now):
            signals["editor_cleared"] = True
        if not gone:
            # A second question from the platform (who sees it, are you sure) - named,
            # never pressed here: it may be a choice the owner did not make.
            seen: dict[tuple[str, str], int] = {}
            appeared = []
            for e in now:
                k = (str(e.get("role") or ""), str(e.get("name") or ""))
                seen[k] = seen.get(k, 0) + 1
                if seen[k] > there_before.get(k, 0):
                    appeared.append(e)
            ask = next((e for e in appeared if ca.score_commit_candidate(
                str(e.get("name") or ""), str(e.get("role") or "")) > 0 or "確認" in str(e.get("name") or "")),
                None)
            if ask is not None:
                secondary = {"name": ask.get("name"), "ref": ask.get("ref")}
        verdict = ov.classify_publish_evidence(signals)
        if verdict["verified"] or secondary:
            break
    verdict = ov.classify_publish_evidence(signals)
    if secondary and not verdict["verified"]:
        return {"success": False, "action": "commit_action", "executed": True, "verified": False,
                "state": "secondary_confirmation_required", "secondary": secondary,
                "verification_evidence": [], "active_backend": "existing_uia"}
    return {"success": bool(verdict["verified"]), "action": "commit_action", "executed": True,
            "verified": bool(verdict["verified"]), "outcome": verdict["outcome"],
            "strength": verdict["strength"], "verification_evidence": verdict["evidence"],
            "post_url": verdict["post_url"], "content_id": verdict["content_id"],
            "pressed": name, "active_backend": "existing_uia",
            **({} if verdict["verified"] else {
                "error_type": "publication_unverified",
                "error_message": "按下去了，但還沒看到發出去的證據（按鈕還在、也沒有成功提示）。"})}
