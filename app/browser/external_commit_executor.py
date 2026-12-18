"""Generic External Commit Executor (通用化 §三/§四/§五) — the part 小言 was missing:
after the user's final confirmation, actually CLICK the commit button and VERIFY.

Site-agnostic and safe by construction:
  - never clicks unless commit_authorized=True (the per-task final confirmation) AND
    live_commit_authorized=True (the standing / explicit consent to do real external
    actions). Without live consent it runs a DRY RUN (locates the button, stops).
  - finds the commit button generically (candidate_classifier COMMIT_ACTION + the
    commit_action scorer); a disabled / missing button => needs_user_attention.
  - checks the live session first (locked / login / CAPTCHA / 2FA => needs_user_attention).
  - after clicking, verifies via commit_verifier; an unverifiable commit is `partial`,
    never a faked success.

Facebook is just a profile (candidate weighting + wording). The same path serves
Gmail send / LINE send / a back-office form submit. Browser ops are injected through
`ops` so the decision logic is fully unit-testable without a live browser.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Optional

from app.agent import session_readiness as sr
from app.browser import candidate_classifier as cc
from app.browser import commit_action, commit_verifier
from app.browser.site_profiles import GENERIC, SiteProfile

# Results.
BLOCKED = "blocked"
DRY_RUN = "dry_run"
SUCCESS = "success"
PARTIAL = "partial"
NEEDS_USER_ATTENTION = "needs_user_attention"

_KIND_TO_SCORE = {"publish": "publish", "post": "publish", "share": "publish",
                  "send": "submit", "submit": "submit", "search": "submit",
                  "save": "save", "schedule": "schedule"}


class _RealOps:
    """Default live browser ops (UIA/visual, no CDP)."""

    def observe(self, handle: str, profile: SiteProfile) -> dict:
        return _observe(handle, profile)

    def click(self, point) -> None:
        from app.browser import existing_browser_executor as uia
        from app.desktop import input_controller
        try:
            uia.focus  # noqa: B018  (presence check)
        except Exception:  # noqa: BLE001
            pass
        # Only when this task's own browser window is what lies under the point.
        from app.browser import task_binding

        bound = task_binding.get(task_binding.task_key())
        input_controller.click_screen(int(point[0]), int(point[1]),
                                      expect_window=bound.identity.hwnd if bound is not None else None)

    def authorize_press(self, handle: str, cand: dict, content: str) -> dict:
        """The same check as every other outward press (app/safety/action_authorization):
        this task's window, the platform, the account on the page, the draft and every
        other field. The owner's 「發布」 names no account and no window, so the first one
        only produces the question that names them; the press needs the go-ahead that
        follows it, for exactly what the question said."""
        from app.browser import runtime_router as rr
        from app.browser import task_binding
        from app.safety import action_authorization as aa

        task = task_binding.task_key()
        if not task_binding.mark_consequential(task, "publish"):
            return {"ok": False, "reason": "browser_in_use_by_another_task",
                    "message": "瀏覽器正被另一件有對外動作的工作使用，我沒有按發布。"}
        elements = rr._controls_read_again(handle) or []          # noqa: SLF001
        ctx = rr.authorization_context(elements, None, handle=str(handle))
        label = " ".join(str(cand.get("label") or cand.get("name") or "").split())
        attended = rr._attended()                                 # noqa: SLF001
        request = task_binding.request_no(task)
        if aa.usable(task, aa.PUBLISH) is None and aa.accept_offer(task, ctx, request, button=label,
                                                                    content=content) is None:
            try:
                from app.agent import turn_context

                said = turn_context.owner_text() or ""
            except Exception:  # noqa: BLE001
                said = ""
            decided = aa.decide(ctx, aa.PUBLISH, attended=attended, owner_text=said, button=label, content=content)
            if decided.get("state") == aa.REFUSE:
                return {"ok": False, "reason": decided.get("reason") or "account_not_verified",
                        "message": decided.get("message") or "沒辦法確認要用哪個帳號發，我沒有按。"}
            if decided.get("state") == aa.ASK:
                # 「發布」 named no account and no window: nothing is pressed on it. The owner
                # is shown what WOULD go out; their next go-ahead is for exactly that
                # (P0b: a generic yes authorizes nothing unnamed).
                asked = aa.offer(task, decided["proposal"], request)
                return {"ok": False, "reason": "needs_named_confirmation",
                        "message": f"發出去之前先跟你確認：{asked}。內容和帳號都對的話，再說一次「發布」我就按。"}
            aa.grant(task, decided["proposal"], source="booked_job", ttl_s=aa.UNATTENDED_TTL_S)
        verdict = aa.revalidate(ctx, aa.PUBLISH, attended=attended, button=label, content=content)
        if verdict.get("ok"):
            verdict["task"] = task
        return verdict

    def confirm_target(self, handle: str, cand: dict) -> bool:
        """The publish button found a moment ago is still what lies at its point."""
        from app.browser import point_check

        return bool(point_check.still_there(handle, cand).get("ok"))

    def session_interactive(self) -> bool:
        from app.runtime import session_state
        return session_state.is_interactive()

    def ensure_handle(self, handle: Optional[str]) -> Optional[str]:
        if handle:
            return handle
        from app.browser import runtime_router as rr
        win = rr._ensure_normal_window()  # noqa: SLF001
        return win.get("handle") if win.get("ok") else None


def _read_operable(handle: str, *, goal: str = "") -> list[dict]:
    # Unified perception (通用 Agent 核心 §一/§五): observe through the Perception Hub
    # (UIA → Vision) so every feature sees the same normalised candidate pool.
    from app.browser import perception_hub
    obs = perception_hub.observe(handle, goal=goal)
    out = []
    for i, e in enumerate(obs.get("elements", []) or []):
        b = e.get("bounds")
        is_dom = e.get("source") == "dom"
        out.append({"candidate_id": e.get("ref") or f"c{i}", "role": e.get("role", ""),
                    "label": e.get("label", ""), "bounds": b,
                    "clickable_point": e.get("clickable_point") or (None if is_dom else _center(b)),
                    "enabled": e.get("enabled", True), "source": e.get("source", "uia")})
    return out


from app.browser.bounds import center as _center  # noqa: E402


def _observe(handle: str, profile: SiteProfile) -> dict[str, Any]:
    raw = _read_operable(handle)
    classified = cc.classify_pool(raw, profile=profile)
    # carry enabled through from raw by candidate_id
    enabled_by_id = {r["candidate_id"]: r.get("enabled", True) for r in raw}
    for c in classified:
        c["enabled"] = enabled_by_id.get(c["candidate_id"], True)
    return {
        "classified": classified,
        "elements": [{"label": c["label"]} for c in classified],
        "composer_dialog_visible": cc.find_editable(classified) is not None,
        "commit_visible": cc.has_commit_action(classified),
        "url": "", "title": "",
    }


def best_commit_candidate(obs: dict, profile: SiteProfile) -> dict | None:
    """Pick the best commit button from a classified observation, with the §三 schema."""
    profile = profile or GENERIC
    action_type = _KIND_TO_SCORE.get(profile.commit_kind, "publish")
    best = None
    for c in obs.get("classified") or []:
        if c.get("semantic_type") != cc.COMMIT_ACTION:
            continue
        label = c.get("label", "")
        score = commit_action.score_commit_candidate(
            label, c.get("role", ""), enabled=c.get("enabled", True),
            visible=True, action_type=action_type)
        # the classifier already proved it's a commit control; never below 0.7.
        conf = max(score, 0.7) if c.get("enabled", True) else min(score, 0.4)
        rec = {"candidate_id": c.get("candidate_id"), "label": label,
               "semantic_type": cc.COMMIT_ACTION, "risk": "high",
               "bounds": c.get("bounds"), "clickable_point": c.get("clickable_point"),
               "source": c.get("source", ""), "enabled": bool(c.get("enabled", True)),
               "confidence": round(conf, 3)}
        if best is None or rec["confidence"] > best["confidence"]:
            best = rec
    return best


def commit(*, content: str, profile: Optional[SiteProfile] = None,
           handle: Optional[str] = None, commit_authorized: bool = False,
           live_commit_authorized: bool = False, expected_text: Optional[str] = None,
           ops: Any = None) -> dict[str, Any]:
    """Execute (or dry-run) a high-risk external commit. Returns
    {result, reason, evidence, clicked, dry_run, commit_button, action_label, ...}."""
    profile = profile or GENERIC
    expected = expected_text if expected_text is not None else content
    rec: dict[str, Any] = {"result": PARTIAL, "reason": "", "evidence": [],
                           "clicked": False, "dry_run": False, "commit_button": None,
                           "action_label": profile.commit_action_label,
                           "commit_kind": profile.commit_kind, "intent": "external_commit",
                           "platform": profile.platform}

    # Safety gate 1: never click without the per-task final confirmation.
    if not commit_authorized:
        rec["result"] = BLOCKED; rec["reason"] = "commit_not_authorized"
        return rec

    ops = ops or _RealOps()
    handle = ops.ensure_handle(handle) if hasattr(ops, "ensure_handle") else handle
    if handle is None:
        rec["result"] = NEEDS_USER_ATTENTION; rec["reason"] = sr.BROWSER_LOCKED
        return rec

    obs = ops.observe(handle, profile)
    cand = best_commit_candidate(obs, profile)
    rec["commit_button"] = cand

    ready = sr.precommit_check(elements=obs.get("elements"),
                               commit_button_enabled=bool(cand and cand["enabled"]),
                               desktop_interactive=ops.session_interactive())
    if not ready["ready"]:
        rec["result"] = NEEDS_USER_ATTENTION; rec["reason"] = ready["reason"]
        return rec
    if cand is None:
        rec["result"] = NEEDS_USER_ATTENTION; rec["reason"] = sr.COMMIT_BUTTON_DISABLED
        return rec
    same_name = [c for c in obs.get("classified") or [] if c.get("semantic_type") == cc.COMMIT_ACTION
                 and " ".join(str(c.get("label") or "").split()) == " ".join(str(cand.get("label") or "").split())]
    if len(same_name) > 1:
        # Two publish buttons of one name: which one is not known, and an outward action
        # is never pressed on a guess (UIA identity fix, 2026-11-28).
        rec["result"] = NEEDS_USER_ATTENTION; rec["reason"] = "commit_button_ambiguous"
        return rec

    # Safety gate 2: real external action requires live consent — else DRY RUN.
    if not live_commit_authorized:
        rec["result"] = DRY_RUN; rec["dry_run"] = True
        rec["reason"] = "live_commit_not_authorized"
        return rec

    # Right before the press: this task's window, the account on the page, the draft
    # (P0 audit, 2026-11-30). A stand-in `ops` without the check is a test's own.
    authorize = getattr(ops, "authorize_press", None)
    allowed = authorize(handle, cand, content) if authorize is not None else None
    if allowed is not None and not allowed.get("ok"):
        rec["result"] = NEEDS_USER_ATTENTION
        rec["reason"] = str(allowed.get("reason") or "not_authorized")
        rec["message"] = str(allowed.get("message") or "")
        return rec
    if allowed and allowed.get("authorization"):
        from app.safety import action_authorization as _aa

        _aa.spend(str(allowed.get("task") or ""), str(allowed["authorization"]), content=content)

    if cand.get("source") == "dom" and str(cand.get("candidate_id", "")).startswith("dom:"):
        try:
            from app.browser import dom_action_executor as dae
            clicked = dae.click(cand["candidate_id"]).get("success")
        except Exception:  # noqa: BLE001
            clicked = False
        if not clicked:
            rec["result"] = NEEDS_USER_ATTENTION; rec["reason"] = sr.COMMIT_BUTTON_DISABLED
            return rec
    elif cand.get("clickable_point"):
        # The button was found on a read; the mouse lands on what is there NOW. Clicked only
        # when it is still that button (UIA identity fix, 2026-11-28).
        confirm = getattr(ops, "confirm_target", None)
        if confirm is not None and not confirm(handle, cand):
            rec["result"] = NEEDS_USER_ATTENTION; rec["reason"] = "commit_button_not_confirmed"
            return rec
        ops.click(cand["clickable_point"])
    else:
        rec["result"] = NEEDS_USER_ATTENTION; rec["reason"] = sr.COMMIT_BUTTON_DISABLED
        return rec

    before = obs
    v = {"result": PARTIAL, "evidence": [], "reason": sr.COMMIT_VERIFICATION_FAILED}
    after = {}
    for delay in (1.2, 1.0, 1.0, 1.5, 2.0):
        time.sleep(delay)
        after = ops.observe(handle, profile)
        v = commit_verifier.verify(before, after, expected_text=expected, profile=profile)
        if v.get("result") in (SUCCESS, NEEDS_USER_ATTENTION):
            break
    rec["clicked"] = True
    rec["result"] = v["result"]
    rec["evidence"] = v["evidence"]
    rec["reason"] = v["reason"]
    return rec
