"""Perception Hub (通用 Agent 核心 §一/§五) — the ONE place 小言 "sees" a web page. Every
feature observes through here instead of each calling its own reader, so perception is
unified: Windows UIA / accessibility FIRST, then Vision, normalised into a single
candidate pool with a `perception_sources` trace. Site-agnostic.

observe(handle, goal) -> {available, source, perception_sources, vision_used,
vision_reason, elements:[{ref, role, label, bounds, clickable_point, source}]}.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from app.browser import tab_matcher


_SOURCE_CONFIDENCE = {"dom": 0.9, "uia": 0.84, "vision": 0.68}
_ROLE_FAMILIES = {
    "button": "action", "menuitem": "action", "submit": "action", "tab": "action",
    "textbox": "input", "edit": "input", "searchbox": "input", "input": "input",
    "combobox": "choice", "listbox": "choice", "select": "choice",
    "link": "link", "video": "link", "video_result": "link",
    "dialog": "dialog", "alertdialog": "dialog", "document": "document",
}


from app.browser.bounds import center as _center  # noqa: E402


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _normalise(value: str) -> str:
    return re.sub(r"[^0-9a-z\u3400-\u9fff]+", "", (value or "").casefold())


def _goal_terms(goal: str) -> set[str]:
    """Small local relevance signal; it never replaces model intent understanding."""
    raw = (goal or "").casefold()
    terms = {_normalise(x) for x in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", raw)}
    terms.discard("")
    # Chinese commands often arrive as one long token. Bigrams let labels such as
    # 「建立貼文」match「幫我建立一篇貼文」without a site-specific phrase table.
    for token in tuple(terms):
        if re.fullmatch(r"[\u3400-\u9fff]+", token) and len(token) > 2:
            terms.update(token[i:i + 2] for i in range(len(token) - 1))
    return terms


def _goal_match(element: dict, terms: set[str]) -> float:
    if not terms:
        return 1.0
    label = _normalise(element.get("label") or element.get("name") or "")
    if not label:
        return 0.0
    hits = sum(1 for term in terms if term and (term in label or label in term))
    return _clamp(hits / max(1, min(len(terms), 4)))


def _role_family(role: str) -> str:
    norm = (role or "").strip().lower()
    return _ROLE_FAMILIES.get(norm, norm or "unknown")


def _iou(a, b) -> float:
    if not (isinstance(a, (list, tuple)) and isinstance(b, (list, tuple))
            and len(a) == len(b) == 4):
        return 0.0
    left, top = max(a[0], b[0]), max(a[1], b[1])
    right, bottom = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, right - left) * max(0, bottom - top)
    area_a = max(0, a[2] - a[0]) * max(0, a[3] - a[1])
    area_b = max(0, b[2] - b[0]) * max(0, b[3] - b[1])
    union = area_a + area_b - inter
    return float(inter / union) if union else 0.0


def _same_target(a: dict, b: dict) -> bool:
    if a.get("source") == b.get("source"):
        return False
    la = _normalise(a.get("label") or a.get("name") or "")
    lb = _normalise(b.get("label") or b.get("name") or "")
    same_role = _role_family(a.get("role", "")) == _role_family(b.get("role", ""))
    label_match = bool(la and lb and (la == lb or (min(len(la), len(lb)) >= 4
                                                   and (la in lb or lb in la))))
    space_a = a.get("coordinate_space")
    space_b = b.get("coordinate_space")
    comparable_bounds = bool(space_a and space_a == space_b)
    return (same_role and label_match) or (
        comparable_bounds and _iou(a.get("bounds"), b.get("bounds")) >= 0.58)


def _annotate_fusion(elements: list[dict], goal: str) -> tuple[list[dict], dict]:
    """Annotate, rather than collapse, candidates so source-specific refs stay valid."""
    terms = _goal_terms(goal)
    annotated = [dict(e) for e in elements]
    conflicts: list[dict] = []
    for i, element in enumerate(annotated):
        source = element.get("source") or "unknown"
        native = element.get("confidence")
        base = _SOURCE_CONFIDENCE.get(source, 0.55)
        if native is not None:
            try:
                base = (base + _clamp(float(native))) / 2
            except (TypeError, ValueError):
                pass
        supporters: set[str] = set()
        for j, other in enumerate(annotated):
            if i == j or not _same_target(element, other):
                continue
            supporters.add(other.get("source") or "unknown")
            la = _normalise(element.get("label") or element.get("name") or "")
            lb = _normalise(other.get("label") or other.get("name") or "")
            same_space = (element.get("coordinate_space")
                          and element.get("coordinate_space") == other.get("coordinate_space"))
            if (same_space and _iou(element.get("bounds"), other.get("bounds")) >= 0.58
                    and la and lb and la != lb and la not in lb and lb not in la):
                conflicts.append({"refs": [element.get("ref"), other.get("ref")],
                                  "sources": [source, other.get("source")],
                                  "reason": "overlap_label_disagreement"})
        match = _goal_match(element, terms)
        corroboration = min(0.12, 0.06 * len(supporters))
        element["goal_match"] = round(match, 3)
        element["supporting_sources"] = sorted(supporters)
        element["perception_confidence"] = round(_clamp(base + corroboration), 3)

    # The same disagreement is discovered from both directions; make diagnostics stable.
    unique_conflicts: list[dict] = []
    seen = set()
    for conflict in conflicts:
        key = tuple(sorted(str(x) for x in conflict["refs"]))
        if key not in seen:
            seen.add(key)
            unique_conflicts.append(conflict)

    best_conf = max((e["perception_confidence"] for e in annotated), default=0.0)
    best_goal = max((e["goal_match"] for e in annotated), default=0.0)
    sources = {e.get("source") for e in annotated if e.get("source")}
    overall = best_conf + min(0.1, 0.05 * max(0, len(sources) - 1))
    if terms and best_goal < 0.25:
        overall -= 0.14
    if unique_conflicts:
        overall -= min(0.24, 0.08 * len(unique_conflicts))
    overall = _clamp(overall)
    decision = "ready" if overall >= 0.72 and not unique_conflicts else (
        "cautious" if overall >= 0.5 else "retry")
    return annotated, {
        "confidence": round(overall, 3),
        "decision": decision,
        "goal_coverage": round(best_goal, 3),
        "conflicts": unique_conflicts,
        "needs_fallback": decision != "ready",
    }


def _active_surface(handle: str) -> dict[str, str]:
    """Best-effort visible browser surface from UIA/tab strip.

    CDP can expose a real DOM page that is not the foreground tab. For human-operation
    tasks, the visible tab/window is authoritative.
    """
    out = {"active_title": "", "active_probable_domain": "", "active_url": ""}
    if not handle:
        return out
    # The browser states the URL in its own address bar. Everything here used to
    # guess the page's identity from the window title, which named six sites, matched
    # 「Google」 in every Chrome title suffix, and could never match a Chinese page
    # title to a latin domain - so a task on the right page was refused as 「not
    # foreground」. Read the address bar first; it is exact.
    try:
        from app.browser import windows_uia_bridge as ub

        bar = ub.address_bar_url(handle)
        if bar.get("ok") and bar.get("url"):
            out["active_url"] = bar["url"]
            from urllib.parse import urlparse

            host = (urlparse(bar["url"]).hostname or "").lower()
            if host:
                out["active_probable_domain"] = host
    except Exception:  # noqa: BLE001 - perception must degrade, never raise
        pass
    try:
        from app.browser import tab_strip_reader
        tabs = (tab_strip_reader.read_tabs(handle) or {}).get("tabs", []) or []
        active = next((t for t in tabs if t.get("selected")), None) or (tabs[0] if tabs else None)
        # A tab record with no title answers nothing. Taking it as the answer discarded
        # a perfectly good window title, left active_title empty, and every web task
        # stopped at target_not_foreground because no visible surface could be named.
        if active and (active.get("title") or "").strip():
            out["active_title"] = active.get("title", "") or ""
            # A guess from the title must not overwrite the address bar's answer.
            out["active_probable_domain"] = (out["active_probable_domain"]
                                             or active.get("probable_domain", "") or "")
            return out
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.desktop.drivers import windows_uia as win
        title = (win.window_info(int(handle)) or {}).get("title", "")
        out["active_title"] = title or ""
    except Exception:  # noqa: BLE001
        pass
    return out


def _same_site(a: str, b: str) -> bool:
    if not a or not b:
        return False
    return tab_matcher._registrable(a) == tab_matcher._registrable(b)  # noqa: SLF001


def _uia_elements_useful(elements: list[dict], goal: str = "") -> bool:
    if not elements:
        return False
    useful_roles = {"textbox", "edit", "searchbox", "combobox", "link", "dialog", "document"}
    if any((e.get("role") or "").lower() in useful_roles for e in elements):
        return True
    labels = " ".join((e.get("label") or "") for e in elements).lower()
    useful_words = ("在想", "想些什麼", "建立貼文", "撰寫", "create post",
                    "what's on your mind", "compose", "send", "post", "publish",
                    "搜尋", "查詢", "search", "送出", "提交", "確認", "確定",
                    "儲存", "保存", "登入", "繼續", "下一步", "下載", "上傳",
                    "submit", "confirm", "save", "login", "continue", "download", "upload")
    if any(w.lower() in labels for w in useful_words):
        return True
    return len(elements) >= 5


def _from_uia(handle: str, *, goal: str = "") -> tuple[Optional[list[dict]], dict]:
    try:
        from app.browser import browser_accessibility_reader as acc
        page = acc.read_page(handle)
        if not page.get("available"):
            return None, page
        out = []
        for i, e in enumerate(page.get("elements", []) or []):
            if e.get("visible", True) is False:
                continue
            b = e.get("bounds")
            enabled = e.get("enabled", True)
            # `name` AND `label`: the bridge says name, the fusion says label, and the
            # functions that decide whether a ref still means the same control read name -
            # with only label here they compared "" with "" (UIA identity fix, 2026-11-28).
            # The RuntimeId is which control it is; password / value / suggests were dropped
            # here too, so a password field reached the fill path unmarked.
            name = e.get("name", "")
            node = {"ref": e.get("ref") or f"u{i}", "role": e.get("role", ""),
                    "name": name, "label": name, "bounds": b,
                    "clickable_point": e.get("clickable_point") if enabled else None,
                    "enabled": enabled, "visible": True, "source": "uia",
                    "automation_id": e.get("automation_id", ""),
                    "runtime_id": e.get("runtime_id", ""),
                    "keyboard_focusable": e.get("keyboard_focusable", False),
                    "scope": e.get("scope", "web_content"),
                    "coordinate_space": "screen"}
            for key in ("password", "value", "suggests", "checked", "heading_level"):
                if key in e:
                    node[key] = e[key]
            out.append(node)
        return (out if _uia_elements_useful(out, goal) else None), page
    except Exception:  # noqa: BLE001
        return None, {"available": False, "reason": "uia_error"}


def _from_vision(goal: str, handle: str = "") -> tuple[Optional[list[dict]], str, dict]:
    try:
        from app.browser import page_visual_observer as pvo
        obs = pvo.observe(goal, handle=handle)
        if not obs.get("available"):
            return None, obs.get("reason", "vision_unavailable"), obs
        cap = obs.get("capture", {})
        out = []
        for i, t in enumerate(obs.get("clickable_targets", []) or []):
            b = t.get("bounds")
            pt = t.get("point") or _center(b)
            # The point in the picture -> the point on the screen. (This asked a mapper
            # that never existed, so the point stayed in the picture's own pixels: right
            # only for a window at the screen's corner, and 1,900 pixels off for a browser
            # on a left-hand monitor - live, 2026-11-12.)
            try:
                from app.browser.vision import geometry

                pt = list(geometry.map_point(pt, cap) or pt) if pt else pt
            except Exception:  # noqa: BLE001
                pass
            out.append({"ref": t.get("id") or f"v{i}", "role": t.get("role", "visual"),
                        "label": t.get("label", ""), "bounds": b,
                        "clickable_point": pt, "source": "vision",
                        "confidence": t.get("confidence"),
                        "coordinate_space": "screenshot"})
        return (out or None), "", obs
    except Exception as e:  # noqa: BLE001
        return None, f"vision_error:{type(e).__name__}", {"available": False}


def _merge_elements(primary: list[dict], secondary: list[dict]) -> list[dict]:
    """Keep all perception layers usable.

    DOM often has the best semantics/ref for form filling, while UIA/Vision often has
    the reliable screen point for human-like operation. Do not let the first available
    layer hide the others.
    """
    merged = list(primary or [])
    seen = {(e.get("source"), e.get("ref")) for e in merged if e.get("ref")}
    for e in secondary or []:
        key = (e.get("source"), e.get("ref"))
        if e.get("ref") and key in seen:
            continue
        merged.append(e)
        if e.get("ref"):
            seen.add(key)
    return merged


def _has_action_point(elements: list[dict]) -> bool:
    return any(bool(e.get("clickable_point")) for e in elements or [])


_CLICKABLE_ROLES = {"button", "link", "menuitem", "tab", "tabitem", "image", "splitbutton", "hyperlink"}


def _nameless_controls(elements: list[dict]) -> bool:
    """Buttons / links accessibility sees but cannot name (icon-only controls): the model
    cannot choose among them, so they need a look - with numbered boxes, the look names
    each one at its own place (2026-10-22). A heading sharing a word with the goal made
    the page read as covered while four icon buttons stayed nameless."""
    clickable = [e for e in elements or [] if str(e.get("role") or "").lower() in _CLICKABLE_ROLES]
    nameless = [e for e in clickable if not str(e.get("name") or e.get("label") or "").strip()]
    return len(nameless) >= 2 and len(nameless) * 4 >= len(clickable)


# Vision must be clearly better to be chosen over UIA, not merely ahead.
#
# Measured on the real ChatGPT page: UIA mapped 106 controls, every one with real
# bounds, including the prompt box (edit, 「與 ChatGPT 對話」). Vision found ONE
# target. The score is a max over elements, so coverage counts for nothing and the
# single vision target won 0.645 to 0.588 - and _observe_page then skips the UIA
# branch entirely. The model was handed one guessed rectangle instead of the page,
# which is why a live run pressed keys and took screenshots and never found the
# box to type in.
#
# A UIA element is a real control with real bounds; a vision target is a rectangle
# inferred from pixels. Acting on the first is exact, so it wins a near tie.
_VISION_OVER_UIA_MARGIN = 0.15


def _preferred_source(action_source_scores: dict) -> str:
    """Which source to act through, given each one's best actionable element."""
    if not action_source_scores:
        return ""
    best = max(action_source_scores, key=action_source_scores.get)
    if best != "vision":
        return best
    uia = action_source_scores.get("uia")
    if uia is None:
        return "vision"
    return "vision" if action_source_scores["vision"] - uia >= _VISION_OVER_UIA_MARGIN else "uia"


def observe(handle: str, *, goal: str = "", want_vision: bool = True,
            include_internal: bool = False, force_vision: bool = False) -> dict[str, Any]:
    """Unified observation in the correct priority for in-page tasks:
    DOM/CDP → UIA → Vision. Reports per-layer candidate counts + which layer served,
    so the trace shows whether DOM, UIA or Vision failed (§二)."""
    sources: list[str] = []
    elements: list[dict] = []
    dom_reason = ""
    page_url = ""
    page_title = ""
    selected_text_length = 0
    surface = _active_surface(handle)
    active_domain = surface.get("active_probable_domain", "")

    # 1) DOM / CDP first (read the page skeleton, not the screen).
    try:
        from app.browser import dom_reader
        dom = dom_reader.read(handle, goal=goal)
    except Exception:  # noqa: BLE001
        dom = {"available": False, "elements": [], "reason": "dom_error"}
    dom_count = len(dom.get("elements") or [])
    dom_reason = dom.get("reason", "")
    dom_url_domain = tab_matcher.domain_of(dom.get("url", ""))
    dom_matches_visible = not (active_domain and dom_url_domain
                               and not _same_site(active_domain, dom_url_domain))
    if dom.get("available") and dom_count and not dom_matches_visible:
        dom_reason = "dom_page_not_foreground"
        dom = {**dom, "available": False, "elements": []}
        dom_count = 0
    if dom.get("available") and dom_count:
        elements = dom["elements"]; sources.append("dom")
        page_url = dom.get("url", ""); page_title = dom.get("title", "")
        selected_text_length = dom.get("selected_text_length", 0)

    # 2) UIA / accessibility.
    uia_elems, uia_snapshot = _from_uia(handle, goal=goal)
    uia_elems = uia_elems or []
    uia_count = len(uia_elems)
    if uia_elems:
        elements = _merge_elements(elements, uia_elems)
        sources.append("uia")

    # 3) Vision last.
    vision_used = False
    vision_reason = ""
    vision_count = 0
    pre_fused, pre_quality = _annotate_fusion(elements, goal)
    needs_vision = (not elements or not _has_action_point(elements)
                    or (bool(goal.strip()) and pre_quality["goal_coverage"] < 0.25)
                    or _nameless_controls(elements))
    vision_observation: dict = {"available": False}
    if want_vision and (needs_vision or force_vision):
        vis, vision_reason, vision_observation = _from_vision(goal, handle)
        vision_count = len(vis or [])
        if vis:
            elements = _merge_elements(elements, vis); sources.append("vision"); vision_used = True
        elif not vision_reason:
            vision_reason = "no_actionable_screen_point" if elements else "uia_present"

    elements, quality = _annotate_fusion(elements, goal)
    source_scores: dict[str, float] = {}
    action_source_scores: dict[str, float] = {}
    for element in elements:
        source = element.get("source") or ""
        if source:
            score = (0.7 * float(element.get("perception_confidence", 0))
                     + 0.3 * float(element.get("goal_match", 0)))
            source_scores[source] = max(source_scores.get(source, 0.0), score)
            if (source in {"uia", "vision"} and element.get("clickable_point")
                    and element.get("visible", True) is not False
                    and element.get("enabled", True) is not False):
                action_source_scores[source] = max(action_source_scores.get(source, 0.0), score)
    preferred_action_source = _preferred_source(action_source_scores)

    result = {
        "available": bool(elements),
        "source": sources[0] if sources else "",
        "perception_sources": sources,
        "dom_candidates_count": dom_count,
        "uia_candidates_count": uia_count,
        "vision_candidates_count": vision_count,
        "dom_reason": dom_reason,
        "vision_used": vision_used,
        "vision_reason": vision_reason or ("uia_missing_task_target" if not sources else ""),
        "url": page_url or surface.get("active_url", ""), "title": page_title,
        "active_title": surface.get("active_title", ""),
        "active_probable_domain": active_domain,
        "selected_text_length": selected_text_length,
        "elements": elements,
        "perception_confidence": quality["confidence"],
        "perception_decision": quality["decision"],
        "goal_coverage": quality["goal_coverage"],
        "perception_conflicts": quality["conflicts"],
        "needs_fallback": quality["needs_fallback"],
        "preferred_action_source": preferred_action_source,
        "source_scores": {k: round(v, 3) for k, v in action_source_scores.items()},
        "semantic_source_scores": {k: round(v, 3) for k, v in source_scores.items()},
    }
    if include_internal:
        result["_layers"] = {"uia": uia_snapshot, "vision": vision_observation,
                             "dom": dom}
    # generic page-state read so the brain knows if it can type/click/paste now.
    try:
        from app.browser import browser_state_detector
        result["browser_state"] = browser_state_detector.classify(result)
    except Exception:  # noqa: BLE001
        result["browser_state"] = {"state": "unknown"}
    return result
