"""Composer action ladder (通用 Web Agent §四) — generically LOCATE and open a page's
editor by trying real click methods in order, emitting a detailed per-attempt trace so
the "查看執行過程" panel shows actual attempts (not just "found 40 candidates").

Methods, in order (each verified by re-observing for an editable area):
  1. already_open       — an editable area is already present.
  2. uia_invoke         — UIA Invoke pattern on the compose trigger (if the backend
                          exposes it).
  3. bounds_center_click— click the trigger's bounds centre (DPI/offset-corrected).
  4. visual_text_click  — vision finds the trigger text → coordinate-click it.
  5. keyboard_focus     — Tab through focusables until an editable becomes present.
  6. scroll_reobserve   — small scroll to top + re-observe, then one more candidate pass.

Stop conditions (§4.3): max_ladder_attempts=8; never repeat the same (candidate, method);
on exhaustion return found=False with the full ladder — the caller reports partial and
keeps the draft, NEVER "you click it yourself". Site-agnostic; ops injected.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from app.browser.site_profiles import GENERIC, SiteProfile

ALREADY_OPEN = "already_open"
ESC_CLOSE = "esc_close_viewer"
PHOTO_VIEWER_GUARD = "photo_viewer_guard"
DOM_CLICK = "dom_click"
UIA_INVOKE = "uia_invoke"
BOUNDS_CENTER_CLICK = "bounds_center_click"
VISUAL_TEXT_CLICK = "visual_text_click"
KEYBOARD_FOCUS = "keyboard_focus"
TOP_REOBSERVE = "top_reobserve"
SCROLL_REOBSERVE = "scroll_reobserve"

MAX_LADDER_ATTEMPTS = 8
MAX_TAB_STEPS = 12

_VISUAL_TRIGGER_WORDS = ("在想什麼", "想些什麼", "建立貼文", "撰寫", "compose", "create post",
                         "what's on your mind", "what’s on your mind", "start a post",
                         "write", "新訊息", "輸入訊息", "發佈", "post")


def _trigger_words(profile: SiteProfile) -> tuple:
    return _VISUAL_TRIGGER_WORDS + tuple(profile.trigger_hints)


def _match(label: str, words) -> bool:
    s = label or ""
    low = s.lower()
    return any((w in s) or (w.lower() in low) for w in words)


def _center(bounds):
    if isinstance(bounds, (list, tuple)) and len(bounds) == 4 and bounds[2] > bounds[0]:
        return [int((bounds[0] + bounds[2]) / 2), int((bounds[1] + bounds[3]) / 2)]
    return None


def _bounds_dict(bounds):
    if isinstance(bounds, (list, tuple)) and len(bounds) == 4:
        return {"x": int(bounds[0]), "y": int(bounds[1]),
                "width": int(bounds[2] - bounds[0]), "height": int(bounds[3] - bounds[1])}
    return {"x": 0, "y": 0, "width": 0, "height": 0}


def _focused_dialog_editable(new_obs: dict, cand: Optional[dict]) -> Optional[dict]:
    """Some rich editors open a composer dialog and immediately focus the editor, but
    do not expose the focused contenteditable node through UIA/DOM. If a low-risk
    composer trigger opened a dialog, allow the caller to try keyboard insertion
    against the focused editor. This is still verified later by readback; it is not
    treated as published or completed on its own."""
    if not new_obs.get("composer_dialog_visible"):
        return None
    if cand and cand.get("semantic_type") != "composer_trigger":
        return None
    return {"candidate_id": "focused_dialog_editor", "role": "textbox",
            "label": "focused editor", "bounds": None, "clickable_point": None,
            "semantic_type": "editable_area", "source": "focused_dialog"}


def locate(ops: Any, profile: Optional[SiteProfile] = None, *, goal: str = "",
           is_cancelled: Optional[Callable[[], bool]] = None) -> dict[str, Any]:
    """Try the ladder. Returns {found, editable, method, ladder, attempts_count,
    candidate_count, compose_trigger_candidates}."""
    profile = profile or GENERIC
    is_cancelled = is_cancelled or getattr(ops, "cancelled", lambda: False)
    ladder: list[dict] = []
    tried: set = set()
    metrics = ops.metrics() if hasattr(ops, "metrics") else {}
    dpr = float(metrics.get("device_pixel_ratio", 1.0) or 1.0)
    offset = metrics.get("browser_content_offset", {"x": 0, "y": 0})

    def observe() -> dict:
        return ops.observe() or {}

    def record(cand, method, click_xy, effect, dialog, editable, why=""):
        ladder.append({
            "attempt_no": len(ladder) + 1,
            "candidate_text": (cand or {}).get("label", ""),
            "candidate_role": (cand or {}).get("role", ""),
            "candidate_semantic_type": (cand or {}).get("semantic_type", ""),
            "candidate_bounds": _bounds_dict((cand or {}).get("bounds")),
            "click_method": method,
            "click_coordinates": {"x": (click_xy or [0, 0])[0], "y": (click_xy or [0, 0])[1]},
            "device_pixel_ratio": dpr,
            "browser_content_offset": offset,
            "click_effect": effect,
            "dialog_opened": bool(dialog),
            "editable_area_found": bool(editable),
            "why_failed": why,
        })

    obs = observe()
    classified = obs.get("classified") or []
    trigger_cands = [c for c in classified if c.get("semantic_type") == "composer_trigger"]
    base = {"candidate_count": len(classified),
            "compose_trigger_candidates": [
                {"text": c.get("label", ""), "role": c.get("role", ""),
                "semantic_type": c.get("semantic_type", "")} for c in trigger_cands[:8]]}

    def cancelled_result():
        return {"found": False, "editable": None, "method": "",
                "reason": "task_cancelled", "cancelled": True,
                "ladder": ladder, "attempts_count": len(ladder), **base}

    if is_cancelled():
        return cancelled_result()

    if obs.get("editable"):
        record(obs.get("editable"), ALREADY_OPEN, None, "editable_present", False, True)
        return {"found": True, "editable": obs["editable"], "method": ALREADY_OPEN,
                "ladder": ladder, "attempts_count": len(ladder), **base}

    # Page-viewer guard: do not press Escape or click an X to leave photo/reel viewers.
    # On social sites those controls often close the current page/view, which is the
    # real-machine bug this guard prevents. The caller should navigate/reuse a safe
    # platform entry point instead of closing anything.
    if obs.get("photo_viewer") and not obs.get("trigger") and hasattr(ops, "key"):
        record(None, PHOTO_VIEWER_GUARD, None, "blocked_close_risk", False, False,
               "photo_or_reel_viewer_close_forbidden")
        return {"found": False, "editable": None, "method": "",
                "reason": "photo_or_reel_viewer_close_forbidden",
                "ladder": ladder, "attempts_count": len(ladder), **base}

    # If the composer trigger is simply above the current viewport, go to the top
    # before expensive/ambiguous fallbacks. This mirrors the human move on feeds.
    if not obs.get("trigger") and not obs.get("editable") and callable(getattr(ops, "top", None)):
        if is_cancelled():
            return cancelled_result()
        ops.top()
        new = observe()
        record(None, TOP_REOBSERVE, None,
               "focus_changed" if new.get("trigger") else "no_change",
               False, new.get("editable") is not None,
               "" if new.get("trigger") or new.get("editable") else "top_no_trigger")
        if new.get("editable"):
            return {"found": True, "editable": new["editable"], "method": TOP_REOBSERVE,
                    "ladder": ladder, "attempts_count": len(ladder), **base}
        obs = new

    def click_and_check(cand, method, point) -> bool:
        if is_cancelled():
            return False, obs
        before_dialog = obs.get("composer_dialog_visible")
        confirm = getattr(ops, "confirm", None)
        if method == BOUNDS_CENTER_CLICK and confirm is not None and not confirm(cand):
            # Not what lies at its point any more (UIA identity fix, 2026-11-28): not clicked.
            record(cand, method, point, "not_confirmed", False, False, "target_not_confirmed")
            return False, obs
        ops.click(point)
        new = observe()
        editable = new.get("editable")
        dialog = new.get("composer_dialog_visible") and not before_dialog
        if editable is None:
            editable = _focused_dialog_editable(new, cand)
            if editable is not None:
                new["editable"] = editable
        effect = ("dialog_opened" if dialog else
                  "focus_changed" if editable else "no_change")
        record(cand, method, point, effect, dialog, editable is not None,
               "" if editable else "no_editable_after_click")
        return editable is not None, new

    scrolled = False
    while len(ladder) < MAX_LADDER_ATTEMPTS:
        if is_cancelled():
            return cancelled_result()
        trig = obs.get("trigger")
        # 1b) DOM click for DOM-origin candidates. DOM bounds are viewport coordinates,
        # so never coordinate-click them as screen pixels.
        if trig and trig.get("source") == "dom" and hasattr(ops, "dom_click") \
                and (trig.get("candidate_id"), DOM_CLICK) not in tried:
            tried.add((trig.get("candidate_id"), DOM_CLICK))
            if is_cancelled():
                return cancelled_result()
            res = ops.dom_click(trig)
            new = observe()
            ed = new.get("editable")
            dialog = new.get("composer_dialog_visible") and not obs.get("composer_dialog_visible")
            if ed is None:
                ed = _focused_dialog_editable(new, trig)
                if ed is not None:
                    new["editable"] = ed
            ok = bool(res.get("success")) if isinstance(res, dict) else bool(res)
            fail_reason = res.get("reason", "dom_click_failed") if isinstance(res, dict) else "dom_click_failed"
            record(trig, DOM_CLICK, None,
                   "dialog_opened" if dialog else ("focus_changed" if ed else "no_change"),
                   dialog, ed is not None,
                   "" if ed else ("dom_click_no_effect" if ok else fail_reason))
            if ed:
                return {"found": True, "editable": ed, "method": DOM_CLICK,
                        "ladder": ladder, "attempts_count": len(ladder), **base}
            obs = new
        # 2) UIA invoke (if the backend exposes an invoke op).
        if trig and hasattr(ops, "invoke") and (trig.get("candidate_id"), UIA_INVOKE) not in tried:
            tried.add((trig.get("candidate_id"), UIA_INVOKE))
            if is_cancelled():
                return cancelled_result()
            res = ops.invoke(trig)
            avail = res.get("available", True) if isinstance(res, dict) else bool(res)
            new = observe()
            ed = new.get("editable")
            if ed is None:
                ed = _focused_dialog_editable(new, trig)
                if ed is not None:
                    new["editable"] = ed
            why = ("" if ed else ("invoke_unavailable" if not avail else "uia_invoke_no_effect"))
            record(trig, UIA_INVOKE, _center(trig.get("bounds")),
                   "focus_changed" if ed else "no_change", new.get("composer_dialog_visible"),
                   ed is not None, why)
            if ed:
                return {"found": True, "editable": ed, "method": UIA_INVOKE,
                        "ladder": ladder, "attempts_count": len(ladder), **base}
            obs = new
        # 3) bounds center click.
        if trig and trig.get("clickable_point") and (trig.get("candidate_id"), BOUNDS_CENTER_CLICK) not in tried:
            tried.add((trig.get("candidate_id"), BOUNDS_CENTER_CLICK))
            found, obs = click_and_check(trig, BOUNDS_CENTER_CLICK, trig["clickable_point"])
            if found:
                return {"found": True, "editable": obs["editable"], "method": BOUNDS_CENTER_CLICK,
                        "ladder": ladder, "attempts_count": len(ladder), **base}
        # 4) visual text click.
        if hasattr(ops, "vision") and ("__visual__", VISUAL_TEXT_CLICK) not in tried:
            tried.add(("__visual__", VISUAL_TEXT_CLICK))
            v = ops.vision(goal) or {}
            target = next((t for t in (v.get("targets") or [])
                           if t.get("point") and _match(t.get("label", ""), _trigger_words(profile))), None)
            if target:
                cand = {"label": target.get("label", ""), "role": "visual",
                        "semantic_type": "composer_trigger", "bounds": target.get("bounds")}
                found, obs = click_and_check(cand, VISUAL_TEXT_CLICK, target["point"])
                if found:
                    return {"found": True, "editable": obs["editable"], "method": VISUAL_TEXT_CLICK,
                            "ladder": ladder, "attempts_count": len(ladder), **base}
            else:
                record(None, VISUAL_TEXT_CLICK, None, "no_change", False, False, "no_visual_target")
        # 5) keyboard focus ladder (one attempt; Tab internally).
        if hasattr(ops, "key") and ("__keyboard__", KEYBOARD_FOCUS) not in tried:
            tried.add(("__keyboard__", KEYBOARD_FOCUS))
            if hasattr(ops, "focus"):
                ops.focus()
            found_kb = False
            for _ in range(MAX_TAB_STEPS):
                if is_cancelled():
                    return cancelled_result()
                ops.key("Tab")
                new = observe()
                if new.get("editable"):
                    obs = new; found_kb = True; break
                # a focused compose trigger is a button — Space activates it to open the
                # composer (Enter avoided to not submit a form by accident).
                ops.key("Space")
                new = observe()
                if new.get("editable"):
                    obs = new; found_kb = True; break
            record(None, KEYBOARD_FOCUS, None, "focus_changed" if found_kb else "no_change",
                   False, found_kb, "" if found_kb else "keyboard_no_editable")
            if found_kb:
                return {"found": True, "editable": obs["editable"], "method": KEYBOARD_FOCUS,
                        "ladder": ladder, "attempts_count": len(ladder), **base}
        # 6) scroll + reobserve once, then allow another candidate pass.
        if hasattr(ops, "scroll") and not scrolled:
            if is_cancelled():
                return cancelled_result()
            scrolled = True
            ops.scroll("up")
            obs = observe()
            record(None, SCROLL_REOBSERVE, None,
                   "no_change" if not obs.get("trigger") else "focus_changed",
                   False, obs.get("editable") is not None, "")
            if obs.get("editable"):
                return {"found": True, "editable": obs["editable"], "method": SCROLL_REOBSERVE,
                        "ladder": ladder, "attempts_count": len(ladder), **base}
            # reset the tried trigger so the post-scroll trigger can be clicked again
            t2 = obs.get("trigger")
            if t2:
                tried.discard((t2.get("candidate_id"), BOUNDS_CENTER_CLICK))
                continue
        break

    return {"found": False, "editable": None, "method": "", "ladder": ladder,
            "attempts_count": len(ladder), **base}
