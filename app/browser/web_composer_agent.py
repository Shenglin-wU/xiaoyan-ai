"""Generic Web Composer / Form Fill Agent (賈維斯化 通用化 §二).

Put approved content INTO any web editor — a social post box, an email body, a chat
message, a back-office form — verify it landed, and STOP at commit_confirmation_required.
It NEVER commits (publish/send/submit) and never tells the user to click for it.

Site-agnostic perception-action loop:
  observe operable elements -> classify (candidate_classifier + a SiteProfile that only
  *weights* the result) -> detect the editable target (editable_field_detector, single
  or multi-field) -> open the editor via composer_action_ladder (UIA invoke -> bounds ->
  visual -> keyboard -> scroll) -> focus -> paste ->
  read back -> verify >=80% (text_insertion_verifier) -> note the commit control is
  visible but DO NOT press it -> pending_state = editor_filled.

Facebook/Gmail/LINE are just profiles passed in; the loop has no per-site branch, no
selector, no coordinate. If the editor can't be confirmed, it stops honestly.
"""

from __future__ import annotations

import time
from typing import Any, Optional


def _cancelled(task_id: str) -> bool:
    if not task_id:
        return False
    try:
        from app.agent import cancellation
        return cancellation.is_cancelled(task_id)
    except Exception:  # noqa: BLE001
        return False


def _read_operable(handle: str) -> list[dict]:
    # Unified perception via the Perception Hub (UIA → Vision).
    try:
        from app.browser import external_commit_executor as ece
        return ece._read_operable(handle)  # noqa: SLF001
    except Exception:  # noqa: BLE001
        return []


def _perceive(handle: str, *, goal: str = "") -> dict[str, Any]:
    try:
        from app.browser import perception_hub
        return perception_hub.observe(handle, goal=goal)
    except Exception:  # noqa: BLE001
        return {"available": False, "elements": [], "url": "", "title": ""}


from app.browser.bounds import center as _center  # noqa: E402


def _clipboard_set(text: str) -> bool:
    try:
        from app.system import clipboard
        for fn in ("write_text", "set_text", "clipboard_write", "write"):
            if hasattr(clipboard, fn):
                r = getattr(clipboard, fn)(text)
                if isinstance(r, str):
                    return True
                if isinstance(r, dict):
                    return bool(r.get("ok", r.get("success", True)))
                return bool(getattr(r, "ok", True))
    except Exception:  # noqa: BLE001
        pass
    return False


def _clipboard_get() -> str:
    try:
        from app.system import clipboard
        for fn in ("read_text", "get_text", "clipboard_read", "read"):
            if hasattr(clipboard, fn):
                r = getattr(clipboard, fn)()
                return _clipboard_text(r)
    except Exception:  # noqa: BLE001
        pass
    return ""


def _clipboard_text(result: Any) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        return result.get("text", "") or ""
    return getattr(result, "text", "") or ""


def _keyboard_text_safe(text: str) -> bool:
    """SendInput text is fine for plain ASCII, but rich editors can mangle CJK/emoji.
    Prefer Unicode clipboard paste for non-ASCII content, then verify by readback."""
    try:
        return all(0x20 <= ord(ch) <= 0x7E or ch in "\r\n\t" for ch in (text or ""))
    except Exception:  # noqa: BLE001
        return False


def _host(url: str) -> str:
    from app.browser.site_profiles import host_of   # the one copy; imported late (no cycle)

    return host_of(url)


def _matches_expected_host(url: str, profile) -> bool:
    host = _host(url)
    if not host or not getattr(profile, "url_hosts", ()):
        return True
    return any(host == h or host.endswith("." + h) for h in profile.url_hosts)


def _visible_target_verified(obs: dict[str, Any], profile) -> bool:
    """True only when the foreground page is the platform we intend to edit.

    URL snapshots can be stale when Chrome has multiple tabs, so prefer the visible
    tab domain when the perception hub can provide it. For platform-specific
    composer tasks, an unknown foreground is not safe enough to paste into.
    """
    hosts = tuple(getattr(profile, "url_hosts", ()) or ())
    if not hosts:
        return True
    active_domain = (obs.get("active_probable_domain") or "").lower()
    if active_domain:
        return any(active_domain == h or active_domain.endswith("." + h) for h in hosts)
    url = obs.get("url", "")
    if url:
        return _matches_expected_host(url, profile)
    return False


def _target_home(profile) -> str:
    if not getattr(profile, "platform", ""):
        return ""
    try:
        from app.agent import target_resolver
        return target_resolver.url_for(profile.platform)
    except Exception:  # noqa: BLE001
        return ""


def _looks_like_browser_chrome(bounds: Any, source: str = "") -> bool:
    """Filter UIA controls from Chrome's toolbar/bookmark bar.

    Accessibility snapshots can mix browser chrome with page content. For page tasks,
    controls fully above the web content area are not valid composer candidates.
    """
    if source != "uia":
        return False
    if not isinstance(bounds, (list, tuple)) or len(bounds) != 4:
        return False
    try:
        return float(bounds[3]) <= 118
    except Exception:  # noqa: BLE001
        return False


def _page_guard(obs: dict[str, Any], classified: list[dict], profile) -> dict[str, Any]:
    """Stop before acting when the visible page is not a valid editor surface."""
    url = obs.get("url", "")
    title = obs.get("title", "")
    active_domain = (obs.get("active_probable_domain") or "").lower()
    labels = " ".join((c.get("label") or "") for c in classified[:80])
    blob = f"{url} {title} {labels}".lower()

    active_matches = bool(active_domain and any(
        active_domain == h or active_domain.endswith("." + h)
        for h in getattr(profile, "url_hosts", ())))
    if url and not active_matches and not _matches_expected_host(url, profile):
        return {"blocked": True, "reason": "wrong_target_page",
                "url": url, "expected_hosts": list(getattr(profile, "url_hosts", ()))}

    if url:
        try:
            from app.browser import task_surface
            surf = task_surface.classify(
                url, task_type="social_post", platform=getattr(profile, "platform", ""))
            if not surf.get("ok"):
                return {"blocked": True, "reason": surf.get("reason", "wrong_task_surface"),
                        "url": url, "surface": surf,
                        "expected_hosts": list(getattr(profile, "url_hosts", ()))}
        except Exception:  # noqa: BLE001
            pass

    if getattr(profile, "platform", "") == "facebook":
        messenger_markers = ("發訊息", "新消息", "messenger", "new message", "致：", "收件人")
        has_messenger = any(m.lower() in blob for m in messenger_markers)
        has_post_surface = any(m.lower() in blob for m in (
            "create post", "what's on your mind", "start a post", "write a post",
            "在想些什麼", "建立貼文", "發佈貼文"))
        if has_messenger and not has_post_surface:
            return {"blocked": True, "reason": "facebook_messenger_overlay",
                    "url": url, "title": title}

    if "line official account" in blob and getattr(profile, "platform", "") != "line":
        return {"blocked": True, "reason": "wrong_target_page", "url": url,
                "expected_hosts": list(getattr(profile, "url_hosts", ()))}

    return {"blocked": False, "reason": ""}


def _observe(handle: str, profile) -> dict[str, Any]:
    from app.browser import candidate_classifier as cc
    from app.browser import editable_field_detector as efd

    obs = _perceive(handle, goal=f"{profile.platform or profile.name} composer")
    raw = []
    for i, e in enumerate(obs.get("elements", []) or []):
        b = e.get("bounds")
        is_dom = e.get("source") == "dom"
        if _looks_like_browser_chrome(b, e.get("source", "")):
            continue
        raw.append({"candidate_id": e.get("ref") or f"c{i}", "role": e.get("role", ""),
                    "label": e.get("label") or e.get("name", ""), "bounds": b,
                    "clickable_point": e.get("clickable_point") or (None if is_dom else _center(b)),
                    "enabled": e.get("enabled", True),
                    "contenteditable": bool(e.get("contenteditable")),
                    "ref": e.get("ref", ""),
                    "source": e.get("source", "")})
    if not raw:
        raw = _read_operable(handle)
        raw = [c for c in raw if not _looks_like_browser_chrome(
            c.get("bounds"), c.get("source", "uia") or "uia")]
    classified = cc.classify_pool(raw, profile=profile)
    det = efd.detect(classified, profile=profile)
    trigger = cc.pick_composer_trigger(classified)
    # Photo-viewer / blocking-overlay detection (§四): a viewer shows close/離開相片/相片
    # controls and hides the composer — the ladder Esc-closes it before searching.
    viewer_words = ("離開相片", "相片檢視", "photo viewer", "關閉相片", "上一張", "下一張",
                    "previous photo", "next photo")
    photo_viewer = (det["primary"] is None and trigger is None and any(
        any((w in (c.get("label") or "")) for w in viewer_words) for c in classified))
    page_guard = _page_guard(obs, classified, profile)
    return {
        "classified": classified,
        "counts": cc.summary_counts(classified),
        "editable": det["primary"],
        "fields": det["fields"],
        "trigger": trigger,
        "commit_visible": cc.has_commit_action(classified),
        "composer_dialog_visible": bool(det["found"]),
        "photo_viewer": bool(photo_viewer),
        "page_guard": page_guard,
        "url": obs.get("url", ""),
        "title": obs.get("title", ""),
        "active_title": obs.get("active_title", ""),
        "active_probable_domain": obs.get("active_probable_domain", ""),
        "perception_source": obs.get("source", ""),
    }


class _LadderOps:
    """Real browser ops for the composer action ladder (UIA → visual → keyboard)."""

    def __init__(self, handle, profile, task_id: str = ""):
        self.handle = handle
        self.profile = profile
        self.task_id = task_id

    def cancelled(self):
        return _cancelled(self.task_id)

    def observe(self):
        return _observe(self.handle, self.profile)

    def click(self, point):
        from app.browser import existing_browser_executor as uia
        from app.desktop import input_controller
        try:
            uia.focus(self.handle)
        except Exception:  # noqa: BLE001
            pass
        input_controller.click_screen(int(point[0]), int(point[1]), expect_window=self.handle)
        time.sleep(1.0)

    def confirm(self, cand: dict) -> bool:
        """The composer trigger read a moment ago is still what lies at its point (UIA
        identity fix, 2026-11-28)."""
        from app.browser import point_check

        return bool(point_check.still_there(self.handle, cand).get("ok"))

    def focus(self):
        from app.browser import existing_browser_executor as uia
        try:
            uia.focus(self.handle)
        except Exception:  # noqa: BLE001
            pass

    def vision(self, goal):
        try:
            from app.browser import runtime_router as rr
            r = rr.execute("observe_visual", {"goal": goal})
            targets = []
            for t in (r.get("clickable_targets") or []):
                pt = t.get("point") or _center(t.get("bounds"))
                if pt:
                    targets.append({"label": t.get("label", ""), "point": pt})
            return {"available": bool(targets), "targets": targets}
        except Exception:  # noqa: BLE001
            return {"available": False, "targets": []}

    def key(self, k):
        from app.desktop.drivers import keyboard
        keyboard.press_key(k)
        time.sleep(0.2)

    def top(self):
        from app.desktop.drivers import keyboard
        self.focus()
        keyboard.press_key("Home")
        time.sleep(0.5)
        # Some feeds trap Home on a focused card; Ctrl+Home is the stronger browser
        # convention for the top of the document.
        keyboard.press_key("Ctrl+Home")
        time.sleep(0.8)

    def invoke(self, candidate):
        """UIA Invoke pattern on the trigger when the backend exposes it. The current
        no-CDP backend has no COM Invoke, so this is honestly reported unavailable and
        the ladder falls through to bounds_center_click (never silently 'succeeds')."""
        try:
            from app.browser import windows_uia_bridge as uiab
            fn = getattr(uiab, "invoke_element", None)
            if fn is None:
                return {"available": False, "ok": False}
            ok = bool(fn(self.handle, candidate.get("candidate_id") or candidate.get("ref", "")))
            return {"available": True, "ok": ok}
        except Exception:  # noqa: BLE001
            return {"available": False, "ok": False}

    def dom_click(self, candidate):
        ref = candidate.get("candidate_id") or candidate.get("ref") or ""
        if not str(ref).startswith("dom:"):
            return {"success": False, "reason": "not_dom_candidate"}
        try:
            from app.browser import dom_action_executor as dae
            r = dae.click(ref)
            time.sleep(0.8)
            return {"success": bool(r.get("success")), "reason": r.get("reason", "")}
        except Exception as e:  # noqa: BLE001
            return {"success": False, "reason": f"dom_click_error:{type(e).__name__}"}

    def scroll(self, direction="up"):
        try:
            from app.browser import existing_browser_executor as uia
            uia.scroll(direction, times=2)
            time.sleep(0.4)
        except Exception:  # noqa: BLE001
            pass

    def metrics(self):
        dpr = 1.0
        try:
            from app.desktop import dpi_scaling
            dpr = float(getattr(dpi_scaling, "device_pixel_ratio", lambda: 1.0)() or 1.0)
        except Exception:  # noqa: BLE001
            pass
        return {"device_pixel_ratio": dpr, "browser_content_offset": {"x": 0, "y": 0}}


def fill(content: str, *, handle: Optional[str] = None, platform: str = "",
         url: str = "", task_id: str = "") -> dict[str, Any]:
    """Fill the editor for the resolved site profile and verify; never commits.
    Returns a generic result {intent, platform, result, stage, pending_state,
    verification_evidence, commit_action_visible, why_stopped, ...}."""
    from app.browser import text_insertion_verifier
    from app.browser import existing_browser_executor as uia
    from app.browser import runtime_router as rr
    from app.browser import site_profiles
    from app.desktop import input_controller

    profile = site_profiles.get_profile(platform=platform, url=url)
    rec: dict[str, Any] = {"intent": "form_fill", "platform": platform,
                           "profile": profile.name, "stage": "locating_editor",
                           "result": "partial", "pending_state": "draft_approved",
                           "candidate_count": 0, "composer_trigger_candidates": 0,
                           "verification_evidence": [],
                           "commit_action_visible": False, "why_stopped": ""}
    if not content:
        rec["why_stopped"] = "no_content"; return rec
    if _cancelled(task_id):
        rec["why_stopped"] = "task_cancelled"; return rec
    if handle is None:
        win = rr._ensure_normal_window()  # noqa: SLF001
        if not win.get("ok"):
            rec["why_stopped"] = "normal_browser_unavailable"; return rec
        handle = win["handle"]

    obs = _observe(handle, profile)
    if _cancelled(task_id):
        rec["why_stopped"] = "task_cancelled"; return rec
    initial_guard = obs.get("page_guard") or {}
    if initial_guard.get("blocked") and initial_guard.get("reason") == "wrong_target_page":
        # A clearly different app surface (e.g. LINE OA while filling Facebook) is
        # not a tab-position problem; stop before opening/typing anywhere.
        blob = f"{obs.get('url', '')} {obs.get('title', '')}".lower()
        if "line" in blob:
            rec["why_stopped"] = "wrong_target_page"
            rec["page_guard"] = initial_guard
            rec["page_url"] = obs.get("url", "")
            rec["page_title"] = obs.get("title", "")
            return rec
    if getattr(profile, "url_hosts", ()) and not _visible_target_verified(obs, profile):
        home = _target_home(profile)
        if home:
            try:
                from app.browser import operation_gateway as gw
                gw.execute("open_url", {"url": home, "same_tab": False},
                           task_id=task_id, task_type="social_post")
                time.sleep(1.5)
                if _cancelled(task_id):
                    rec["why_stopped"] = "task_cancelled"; return rec
                obs = _observe(handle, profile)
                rec["target_reopened"] = True
                rec["target_reopen_url"] = home
            except Exception as e:  # noqa: BLE001
                rec["target_reopen_error"] = type(e).__name__
        if not _visible_target_verified(obs, profile):
            rec["why_stopped"] = "target_page_not_verified"
            rec["page_guard"] = {"blocked": True, "reason": "target_page_not_verified",
                                 "url": obs.get("url", ""),
                                 "active_probable_domain": obs.get("active_probable_domain", ""),
                                 "expected_hosts": list(getattr(profile, "url_hosts", ()))}
            rec["page_url"] = obs.get("url", "")
            rec["page_title"] = obs.get("title", "")
            return rec
    if (obs.get("page_guard") or {}).get("reason") == "content_viewer_surface":
        # Right platform, wrong task surface (e.g. Reel/photo/story viewer). A human
        # returns to the platform's authoring entry point before looking for the
        # composer instead of clicking random controls in the viewer.
        try:
            from app.browser import operation_gateway as gw
            home = _target_home(profile)
            if home:
                gw.execute("open_url", {"url": home, "same_tab": False},
                           task_id=task_id, task_type="social_post")
                time.sleep(1.2)
                obs = _observe(handle, profile)
                rec["surface_normalized"] = True
                rec["surface_normalization_target"] = home
        except Exception as e:  # noqa: BLE001
            rec["surface_normalization_error"] = type(e).__name__
    if (obs.get("page_guard") or {}).get("blocked"):
        rec["why_stopped"] = (obs.get("page_guard") or {}).get("reason", "page_guard_blocked")
        rec["page_guard"] = obs.get("page_guard")
        rec["page_url"] = obs.get("url", "")
        rec["page_title"] = obs.get("title", "")
        return rec
    rec["composer_trigger_candidates"] = obs["counts"].get("composer_trigger", 0)

    # 1) Locate/open the editor via the generic composer action ladder
    # (UIA invoke → bounds → visual → keyboard → scroll). It actually clicks the
    # composer trigger instead of telling the user to do it (通用 Web Agent §四), and
    # records a detailed per-attempt trace.
    from app.browser import composer_action_ladder as cal

    # The ladder goal is for locating the editor, not for judging the draft topic.
    # Keep the core generic: "authoring surface" plus profile-provided weighting hints.
    # Passing the article text here made the fallback look for the article topic instead
    # of the human-facing editor.
    locate_goal = " ".join([
        "authoring_surface input editor textbox contenteditable compose create write",
        profile.platform or "",
        profile.name or "",
        " ".join(getattr(profile, "trigger_hints", ()) or ()),
        " ".join(getattr(profile, "editable_hints", ()) or ()),
    ]).strip()
    loc = cal.locate(_LadderOps(handle, profile, task_id), profile, goal=locate_goal)
    rec["compose_action_ladder_entered"] = True
    rec["compose_action_ladder"] = loc["ladder"]
    rec["ladder_attempts_count"] = loc["attempts_count"]
    rec["compose_method"] = loc["method"]
    rec["candidate_count"] = loc["candidate_count"]
    rec["compose_trigger_candidates"] = loc["compose_trigger_candidates"]
    if not loc["found"]:
        rec["why_stopped"] = loc.get("reason") or "composer_not_opened"; return rec

    rec["stage"] = "filling_editor"
    editable = loc["editable"]
    from app.desktop.drivers import keyboard

    # Only an editable_area candidate may be filled (never a feed/post/search/menu) —
    # prevents Ctrl+A from selecting page text and "whiting out" the feed (§六).
    if editable.get("semantic_type") not in ("editable_area", None):
        rec["wrong_focus_detected"] = True
        rec["focused_element_role"] = editable.get("role", "")
        rec["action_failed_reason"] = "candidate_not_editable_area"
        rec["why_stopped"] = "action_failed_wrong_focus"; return rec
    if _looks_like_browser_chrome(editable.get("bounds"), editable.get("source", "")):
        rec["wrong_focus_detected"] = True
        rec["focused_element_role"] = editable.get("role", "")
        rec["action_failed_reason"] = "editable_candidate_is_browser_chrome"
        rec["why_stopped"] = "action_failed_wrong_focus"; return rec

    obs_before_type = _observe(handle, profile)
    if _cancelled(task_id):
        rec["why_stopped"] = "task_cancelled"; return rec
    if (obs_before_type.get("page_guard") or {}).get("blocked") or \
            not _visible_target_verified(obs_before_type, profile):
        rec["wrong_focus_detected"] = True
        rec["action_failed_reason"] = "target_lost_before_typing"
        rec["page_guard"] = obs_before_type.get("page_guard")
        rec["page_url"] = obs_before_type.get("url", "")
        rec["page_title"] = obs_before_type.get("title", "")
        rec["why_stopped"] = "target_page_not_verified"
        return rec

    editable_focused = False
    if editable.get("clickable_point"):
        if _cancelled(task_id):
            rec["why_stopped"] = "task_cancelled"; return rec
        uia.focus(handle)
        from app.browser import point_check

        if not point_check.still_there(handle, editable).get("ok"):
            # The editor found a moment ago is not what lies at its point now: nothing is
            # clicked, and nothing typed (UIA identity fix, 2026-11-28).
            rec["wrong_focus_detected"] = True
            rec["action_failed_reason"] = "editor_not_confirmed_before_click"
            rec["why_stopped"] = "action_failed_wrong_focus"; return rec
        input_controller.click_screen(*editable["clickable_point"], expect_window=handle)
        time.sleep(0.4)
        editable_focused = True

    # Verify the editor is really focused BEFORE any select-all. If the click landed on
    # feed text instead of the composer, an editable area won't be present → Esc + abort
    # (never Ctrl+A on the page body, never paste, §六).
    obs_focus = _observe(handle, profile)
    if _cancelled(task_id):
        rec["why_stopped"] = "task_cancelled"; return rec
    if not obs_focus["composer_dialog_visible"]:
        keyboard.press_key("Escape"); time.sleep(0.1)
        rec["wrong_focus_detected"] = True
        rec["selected_text_detected"] = True
        rec["focused_element_role"] = editable.get("role", "")
        rec["action_failed_reason"] = "selected_feed_text_not_editor"
        rec["why_stopped"] = "action_failed_wrong_focus"; return rec

    def _readback_value(ref: str) -> str:
        """Read the field directly. dom_action_executor.read_value has existed the
        whole time, unused, with a docstring saying it is for readback verification.
        The clipboard route below works but costs the user their clipboard and sends
        Ctrl+A/Ctrl+C into their machine; reading the DOM costs neither.
        """
        if not str(ref or "").startswith("dom:"):
            return ""
        try:
            from app.browser import dom_action_executor as dae

            r = dae.read_value(ref)
            return str(r.get("value") or r.get("result") or "") if r.get("success") else ""
        except Exception:  # noqa: BLE001
            return ""

    def _readback_text() -> str:
        try:
            sentinel = "__xiaoyan_clipboard_readback_sentinel__"
            _clipboard_set(sentinel)
            keyboard.press_key("Ctrl+A"); time.sleep(0.1)
            keyboard.press_key("Ctrl+C"); time.sleep(0.3)
            got = _clipboard_get()
            return "" if got == sentinel else got
        except Exception:  # noqa: BLE001
            return ""

    def _looks_inserted(value: str) -> bool:
        if not value:
            return False
        if value == content or content in value:
            return True
        overlap = sum(1 for ch in content if ch in value)
        return bool(content) and (overlap / max(1, len(content))) >= 0.8

    paste_executed = False
    readback = ""
    rec["insertion_attempts"] = []
    rec["clipboard_used"] = False

    # 1) DOM-addressable editor first, when perception supplied a real DOM ref.
    dom_ref = editable.get("ref", "") if editable.get("source") == "dom" else ""
    if dom_ref:
        if _cancelled(task_id):
            rec["why_stopped"] = "task_cancelled"; return rec
        try:
            from app.browser import dom_action_executor as dae
            dr = dae.fill(dom_ref, content)
            rec["insertion_attempts"].append({"method": "dom_fill",
                                              "success": bool(dr.get("success"))})
            if dr.get("success"):
                time.sleep(0.4)
                readback = _readback_value(dom_ref) or _readback_text()
        except Exception as e:  # noqa: BLE001
            rec["insertion_attempts"].append({"method": "dom_fill",
                                              "success": False,
                                              "error": type(e).__name__})

    # 2) Unicode clipboard paste first for CJK/emoji/rich social editors. Clipboard
    # activity alone is not success; readback verification below is still required.
    if (_cancelled(task_id)):
        rec["why_stopped"] = "task_cancelled"; return rec
    if not _looks_inserted(readback) and not _keyboard_text_safe(content) and _clipboard_set(content):
        keyboard.press_key("Ctrl+A"); time.sleep(0.1)
        keyboard.press_key("Ctrl+V"); time.sleep(0.6)
        paste_executed = True
        rec["clipboard_used"] = True
        readback = _readback_text()
        rec["insertion_attempts"].append({"method": "clipboard_paste",
                                          "success": _looks_inserted(readback)})

    # 3) Direct keyboard text entry while the verified editor is focused.
    if not _looks_inserted(readback):
        if _cancelled(task_id):
            rec["why_stopped"] = "task_cancelled"; return rec
        try:
            keyboard.press_key("Ctrl+A"); time.sleep(0.1)
            from app.browser import existing_browser_executor as _ebx

            # Checked before every character: the focus must still be in the editor.
            _sent, _why = _ebx.type_into_focused_field(content, handle, interval=0.012)
            if _why:
                rec["insertion_attempts"].append({"method": "keyboard_text", "success": False,
                                                  "stopped": _why, "chars": _sent, "uncertain": _sent > 0})
                rec["why_stopped"] = f"focus_moved:{_why}"
                return rec
            time.sleep(0.6)
            readback = _readback_text()
            rec["insertion_attempts"].append({"method": "keyboard_text",
                                              "success": _looks_inserted(readback)})
        except Exception as e:  # noqa: BLE001
            rec["insertion_attempts"].append({"method": "keyboard_text",
                                              "success": False,
                                              "error": type(e).__name__})

    # 4) Clipboard paste is the last insertion fallback for plain text too. It is evidence of an
    # attempted paste only; completion still requires readback verification below.
    if _cancelled(task_id):
        rec["why_stopped"] = "task_cancelled"; return rec
    if not _looks_inserted(readback) and _clipboard_set(content):
        keyboard.press_key("Ctrl+A"); time.sleep(0.1)
        keyboard.press_key("Ctrl+V"); time.sleep(0.6)
        paste_executed = True
        rec["clipboard_used"] = True
        readback = _readback_text()
        rec["insertion_attempts"].append({"method": "clipboard_paste",
                                          "success": _looks_inserted(readback)})

    if _cancelled(task_id):
        rec["why_stopped"] = "task_cancelled"; return rec
    obs2 = _observe(handle, profile)
    v = text_insertion_verifier.verify(
        expected_text=content, readback_text=readback,
        editable_focused=editable_focused, paste_executed=paste_executed,
        composer_dialog_visible=obs2["composer_dialog_visible"],
        publish_button_visible=obs2["commit_visible"])
    rec["verification_evidence"] = v["evidence"]
    rec["match_ratio"] = v["match_ratio"]
    rec["readback_via_ocr"] = v["readback_via_ocr"]
    rec["commit_action_visible"] = obs2["commit_visible"]
    if v["success"]:
        rec["result"] = "success"; rec["stage"] = "editor_filled"
        # filled + verified -> the NEXT step is a second confirmation, never an auto-commit.
        rec["pending_state"] = ("commit_confirmation_required"
                                if profile.requires_commit_confirmation else "editor_filled")
        rec["commit_action_label"] = profile.commit_action_label
        rec["commit_risk_phrase"] = profile.commit_risk_phrase
    else:
        rec["result"] = "partial"; rec["stage"] = "fill_unverified"
        rec["why_stopped"] = "fill_not_verified"
    return rec
