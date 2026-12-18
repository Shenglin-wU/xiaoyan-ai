"""Phase 1 stable browser tools.

Every tool has: schema, an explicit payload mapper (LLM args -> worker payload),
a real handler wired to the single BrowserService, post-execution verification
where meaningful, and an integration test (tests/integration/test_browser_tools.py).
No name.replace action guessing — each tool names its worker action directly.
"""

from __future__ import annotations

import contextvars
import time

from app.agent import candidate_ranker, operation_budget
from app.browser import action_outcome as _ao
from app.browser import health, page_accessibility_service, runtime_router
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _goal_from_intent(intent: str, query: str) -> dict:
    intent = (intent or "").lower()
    if intent in ("play_media", "play"):
        policy = {"exclude_ads": True, "exclude_sponsored": True, "prefer_visible": True,
                  "prefer_video": True, "prefer_watch_page": True, "choose_best_relevant": True}
        return {"goal_type": "play_relevant_media", "search_query": query,
                "selection_policy": policy,
                "success_conditions": ["page_is_media_page", "media_is_playing"]}
    if intent in ("open_result", "open_link", "open"):
        policy = {"exclude_ads": True, "exclude_sponsored": True, "prefer_visible": True,
                  "prefer_natural_result": True, "choose_best_relevant": True}
        return {"goal_type": "open_result", "search_query": query, "selection_policy": policy}
    return {"goal_type": intent or "general", "search_query": query,
            "selection_policy": {"prefer_visible": True}}


def _browser_available() -> bool:
    """Capability gate for the browser tools — anchored to the CANONICAL runtime,
    NOT the bundled BrowserWorker (架構收斂 §6/§7).

    - isolated mode: the bundled worker IS the runtime, so use the deep health gate
      (Playwright + real Chromium + startable worker).
    - auto / existing_uia (the formal default): the runtime drives the user's normal
      visible browser via Windows UIA — so capability means UIA is available; we do
      NOT warm the bundled worker or require bundled Chromium here. Falls back to the
      bundled health gate only when UIA isn't usable (e.g. non-Windows / CI), so
      offline tests still work.
    """
    if runtime_router.runtime_mode() == "isolated":
        return health.capability_ok()
    try:
        from app.browser import existing_browser_executor as uia
        if uia.available():
            return True
    except Exception:  # noqa: BLE001
        pass
    return health.capability_ok()


# --- what a ref / candidate / visual target is called ---------------------------------
# The click tools take only a ref, so the safety gate could not see that the button
# being clicked was 發布 or 付款. The names come from the snapshot / candidate list /
# visual observation the ref was handed out by, and are looked up again at click time.
_TARGET_LABELS: dict[str, str] = {}
# Names only - never what a field HOLDS - for anything kept beyond the turn (work notes):
# an unnamed field's label falls back to its value, which is what the owner typed.
_TARGET_NAMES: dict[str, str] = {}
_TARGET_ROLES: dict[str, str] = {}
_LAST_TARGET: dict[str, str] = {"label": ""}
_LABEL_CAP = 4000


def _label_of(item: dict) -> str:
    for key in ("name", "label", "text", "aria_label", "title", "value"):
        v = item.get(key) if isinstance(item, dict) else None
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _remember_labels(items, *id_keys: str, reset: bool = False) -> None:
    if reset:
        _TARGET_LABELS.clear()
        _TARGET_NAMES.clear()
        _TARGET_ROLES.clear()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        label = _label_of(item)
        if not label:
            continue
        name = next((str(item[k]).strip() for k in ("name", "label", "aria_label", "title")
                     if isinstance(item.get(k), str) and item[k].strip()), "")
        for key in id_keys:
            ident = item.get(key)
            if isinstance(ident, (str, int)) and str(ident):
                _TARGET_LABELS[str(ident)] = label
                if name:
                    _TARGET_NAMES[str(ident)] = name
                if item.get("role"):
                    _TARGET_ROLES[str(ident)] = str(item["role"]).lower()
    for table in (_TARGET_LABELS, _TARGET_NAMES, _TARGET_ROLES):
        if len(table) > _LABEL_CAP:
            for k in list(table)[: len(table) - _LABEL_CAP]:
                table.pop(k, None)


def target_label(args: dict) -> str:
    """The accessible name of the element a click / set_field call names, or ""."""
    for key in ("candidate_id", "target_ref", "target_id", "ref"):
        ident = (args or {}).get(key)
        if ident and str(ident) in _TARGET_LABELS:
            return _TARGET_LABELS[str(ident)]
    # A browser_steps step named by its control's name (found on the page when it runs).
    return str((args or {}).get("target_name") or "").strip()


def target_name(args: dict) -> str:
    """The element's own name (never its value), or ""."""
    for key in ("candidate_id", "target_ref", "target_id", "ref"):
        ident = (args or {}).get(key)
        if ident and str(ident) in _TARGET_NAMES:
            return _TARGET_NAMES[str(ident)]
    return str((args or {}).get("target_name") or "").strip()


def target_role(args: dict) -> str:
    for key in ("candidate_id", "target_ref", "target_id", "ref"):
        ident = (args or {}).get(key)
        if ident and str(ident) in _TARGET_ROLES:
            return _TARGET_ROLES[str(ident)]
    return str((args or {}).get("target_role") or "").strip().lower()


def last_target_label() -> str:
    """The name of the element the agent last clicked, typed into or set: the best
    available answer to 「what would Enter press?」."""
    return _LAST_TARGET["label"]


def _note_acted(args: dict) -> None:
    _LAST_TARGET["label"] = target_label(args)


# --- handlers (receive an already-mapped worker payload) ---
def _navigate(payload: dict) -> ToolResult:
    # §一: split user_navigation (just open it — YouTube/Facebook/Google/Maps are
    # NOT data sources) from research_source (a data source 小言 chose, where URL
    # validity + DNS/HTTP reachability matters). Research validation is opt-in, so a
    # transient HTTP blip never blocks normal browsing.
    from app.agent import source_validator
    from app.browser import navigation_classifier as nav

    url = payload.get("url", "")
    role = nav.classify(url, declared_role=payload.get("source_role"))

    if role == nav.RESEARCH_SOURCE and not nav.is_local(url):
        v = source_validator.validate_url(url)
        if not v["valid"]:
            return results.fail("invalid_source_url",
                                f"來源網址未通過驗證（{v['reason']}），未開啟。",
                                data={"url": url, "reason": v["reason"], "skip_source": True})
        if payload.get("verify_reachable", True):
            rr = source_validator.reachable(url, timeout=4.0)
            if not rr["ok"]:
                return results.fail("source_unreachable",
                                    "這個來源無法連線或不存在，我沒有打開它，也不會用它的資料。",
                                    data={"url": url, "reason": rr.get("reason"),
                                          "status": rr.get("status"), "skip_source": True})

    r = runtime_router.execute(
        "open_url", payload,
        timeout=operation_budget.browser_timeout_s(
            "open_url", payload.get("timeout_ms", 0) / 1000),
    )
    if r.get("success"):
        title = r.get("title") or ""
        # For a RESEARCH source, a reached-but-404 page is unusable. For normal user
        # navigation we do NOT apply that exclusion (the page may legitimately show
        # transient text); we just report it opened.
        if role == nav.RESEARCH_SOURCE and any(
                k in title.lower() for k in ("404", "not found", "頁面不存在", "找不到網頁", "error 4")):
            return results.fail("source_unusable",
                                "這個來源無法使用，已排除，不會拿它的資料計算。",
                                data={"url": r.get("actual_url"), "title": title, "skip_source": True})
        return results.ok(
            f"已開啟網頁：{title or r.get('actual_url')}",
            {"url": r.get("actual_url"), "title": title, "opened_in": r.get("opened_in"),
             "navigation_role": role, "tab_id": r.get("tab_id") or ""},
            verified=True,
        )
    # §一.5: navigation failed — the executor must NOT leave a blank task tab (it
    # retries / closes it). Report honestly; never pretend it opened.
    return results.fail(r.get("error_type", "navigation_failed"),
                        r.get("error_message", "") or "這個網站沒有成功開啟。",
                        data={"skip_source": True, "navigation_role": role})


# Two spellings for one thing: the DOM/ARIA side says textbox, Windows UIA says
# edit. Only textbox was grouped, so on ChatGPT - whose prompt box UIA reports as
# edit, name 「與 ChatGPT 對話」 - the forms group came back empty and the page
# looked like it had nothing to type into.
_GROUP_ROLES = {
    "forms": {"textbox", "edit", "searchbox", "combobox", "checkbox", "radio",
              "spinbutton", "listbox", "slider", "switch"},
    "primary_actions": {"button", "menuitem", "tab"},
    "result_links": {"link"},
    "dialogs": {"dialog", "alertdialog"},
    "tables": {"table", "grid", "row", "cell", "columnheader", "rowheader", "gridcell"},
}


def _group_elements(elements: list[dict]) -> tuple[dict, int]:
    """Group operable elements by task-relevant kind (§8) so the model can focus
    on forms / actions / results / dialogs instead of a flat list of 200 refs."""
    groups: dict[str, list[dict]] = {k: [] for k in _GROUP_ROLES}
    groups["other"] = []
    for e in elements:
        role = e.get("role", "")
        slot = next((g for g, roles in _GROUP_ROLES.items() if role in roles), "other")
        groups[slot].append({"ref": e.get("ref"), "role": role, "name": e.get("name"),
                             "value": page_accessibility_service.shown_value(e.get("value"))})
    relevant = sum(len(groups[g]) for g in _GROUP_ROLES)  # exclude "other"
    # Drop empty groups to keep the payload tight.
    groups = {g: v for g, v in groups.items() if v}
    return groups, relevant


# Per-group cap for the model-facing payload (§十) — the full element list stays
# in the worker's snapshot registry for ref resolution; the model only ever sees
# the task-relevant groups, never 200+ raw nodes / max_elements.
_GROUP_CAP = 20


def _snapshot(payload: dict) -> ToolResult:
    r = runtime_router.execute("snapshot", payload, timeout=30)
    if r.get("success"):
        elements = r.get("elements", [])
        if elements:
            groups, relevant = _group_elements(elements)
        else:
            # The owner's normal browser (existing_uia) answers already grouped and
            # with no flat list. Regrouping the missing list handed the model an empty
            # page: YouTube Studio's 101 controls - 「上傳影片」 among them - arrived as
            # {} and the upload stopped at 「no upload button」.
            groups = {g: list(v or []) for g, v in (r.get("groups") or {}).items()}
            relevant = int(r.get("relevant_elements_count") or sum(len(v) for v in groups.values()))
            if r.get("clickable_targets"):
                groups.setdefault("visual_targets", list(r["clickable_targets"]))
        labelled = elements or [e for v in groups.values() for e in v if isinstance(e, dict)]
        # The whole read, for browser_steps steps named by a control's name (the groups
        # the model sees are capped at 20 a kind).
        from app.browser import page_element

        whole = ([{"ref": e.get("ref"), "role": page_element.role_of(e), "name": page_element.name_of(e),
                   "runtime_id": page_element.runtime_id_of(e)} for e in elements if e.get("ref")]
                 if elements else runtime_router.page_controls()
                 or [{"ref": e.get("ref"), "role": page_element.role_of(e), "name": page_element.name_of(e),
                      "runtime_id": page_element.runtime_id_of(e)}
                     for v in groups.values() for e in v if isinstance(e, dict) and e.get("ref")])
        # Was the read ALL of what is on screen? A read that stopped at its cap said nothing
        # (UIA completeness audit, 2026-11-28); it never makes a control 「the only one」.
        complete = (bool(r.get("read_complete")) if "read_complete" in r
                    else not r.get("truncated"))
        read = {"labelled": labelled, "all": whole, "revision": r.get("revision"),
                "complete": complete,
                "edits": sum(1 for e in groups.get("forms") or []
                             if isinstance(e, dict) and str(e.get("role") or "") in ("edit", "textbox")),
                "by": _whose_turn()}
        if payload.get("after_action"):
            # Not yet what the model saw: the calls it already made this round name refs of
            # the read before, and are judged (what would this press? what was typed into?)
            # by that read's names. Taken up when its next round begins (new_model_round).
            _PENDING_READ.clear()
            _PENDING_READ.update(read)
        else:
            _PENDING_READ.clear()
            _take_up(read, new_look=True)
        # Model-facing: relevant groups only, each capped; drop the bulky "other".
        slim = {g: v[:_GROUP_CAP] for g, v in groups.items() if g != "other" and v}
        # A sign-in wall, a CAPTCHA, a permission prompt: the runtime named it and this
        # dropped it, so a publish to a logged-out Facebook was narrated as 「not in the
        # post box yet」 (owner, 2026-10-14). Named here when the runtime did not.
        obstruction = r.get("obstruction")
        if not obstruction:
            from app.browser import obstruction_detector

            seen = [{"label": e.get("name") or e.get("label") or "", "role": e.get("role") or ""}
                    for v in groups.values() for e in v if isinstance(e, dict)]
            found = obstruction_detector.detect(seen)
            obstruction = ({k: found.get(k) for k in ("obstructions", "blocking", "needs_user_attention", "reason")}
                           if found.get("present") else None)
        if r.get("security_challenge") or (obstruction or {}).get("reason") == "two_factor_required":
            # An account security verification: the holder does it on the official page, and
            # automation STOPS - no waiting to carry on afterwards (2026-12-07).
            obstruction = {**(obstruction or {}), "reason": "security_challenge", "needs_user_attention": True,
                           "blocking": True, "next": "stop_and_tell_the_owner",
                           "message": (r.get("security_challenge") or {}).get("message", "")}
        elif (obstruction or {}).get("reason") in ("login_required", "captcha_detected"):
            # The owner's to pass: wait for them instead of ending the job.
            obstruction = {**obstruction, "next": "browser_wait_for_signin"}
        res = results.ok(
            "已看過目前頁面，整理出與任務相關的欄位、按鈕、結果與對話框。",
            {"url": r.get("url"), "title": r.get("title"),
             "revision": r.get("revision"),
             "groups": slim, "relevant_elements_count": relevant,
             # What the last action opened (a dialog, a menu, the next step).
             "just_appeared": r.get("just_appeared") or [],
             "obstruction": obstruction,
             "frame_count": r.get("frame_count"),
             "read_complete": complete,
             **({} if complete else {"read_note": (
                 "這一頁沒有全部讀完（控制項太多，或有讀取時剛好變動的部分）：依名稱找控制項、"
                 "或判斷某個控制項是不是唯一之前，先捲到目標附近再讀一次。")}),
             # kept LOCAL for ref resolution / tests — NOT sent to the model (§十):
             "elements": elements, "element_count": r.get("element_count"),
             "total_operable": r.get("total_operable"), "truncated": r.get("truncated")},
            verified=True,
        )
        res.private_keys = ["elements", "element_count", "total_operable", "truncated"]
        return res
    return results.fail(r.get("error_type", "snapshot_failed"), r.get("error_message", ""))


# ---- which page read the names belong to ----------------------------------------------------
_PENDING_READ: dict = {}


def _whose_turn() -> str:
    try:
        from app.agent import cancellation

        return str(cancellation.active() or "")
    except Exception:  # noqa: BLE001
        return ""


def _take_up(read: dict, *, new_look: bool) -> None:
    """This read is now the one the model acts on: its names answer 「what is this ref」."""
    _remember_labels(read.get("labelled") or [], "ref", reset=True)
    _remember_labels(read.get("all") or [], "ref")
    _LAST_READ["all"] = read.get("all") or []
    _LAST_READ["revision"] = read.get("revision")
    _LAST_READ["complete"] = bool(read.get("complete", True))
    _LAST_READ["edits"] = read.get("edits", 0)
    if new_look:
        _LAST_READ["tipped"] = False      # the batching tip: once per look the model asked for


# ---- the page after an action ------------------------------------------------------------
# Measured on the installed copy (2026-11-12): a long web job is 「act, look, act, look」 -
# 47 model rounds for 45 tool calls, every second one a browser_snapshot that only looks
# at what the action before it did, each a whole model round (~3 s) on top of the read.
# The page as it is AFTER an action now comes back with that action's result (`page_after`,
# the same groups and refs browser_snapshot gives), so the next round acts at once.
_NO_PAGE_AFTER: contextvars.ContextVar = contextvars.ContextVar("xiaoyan_no_page_after", default=False)
_SETTLE_GAP_S = 0.35
# A failure that is not about the page tells nothing new about it.
_NOT_ABOUT_THE_PAGE = frozenset({"cancelled", "task_cancelled", "blocked_by_safety", "social_pace_limit",
                                 "site_pace_limit", "invalid_steps", "uia_unavailable"})


def _called_by_the_loop() -> bool:
    """Only a model reads the page that comes back. The fixed routes call these tools too
    (opening YouTube, a site by name) and would pay for a read nobody looks at; the loop
    marks every tool call it makes (progress_bus.tool_scope), and nothing else does."""
    try:
        from app.agent import progress_bus

        return progress_bus.inside_loop_call()
    except Exception:  # noqa: BLE001
        return False


def _in_the_owners_browser() -> bool:
    try:
        return runtime_router._backend(runtime_router.runtime_mode()) == runtime_router.EXISTING_UIA  # noqa: SLF001
    except Exception:  # noqa: BLE001
        return False


def _page_after(looks: int, *, first_after_s: float = 0.0) -> dict | None:
    """The page as it is now, in browser_snapshot's own shape; None when it cannot be read
    by accessibility alone (then the model looks for itself, as before).

    `looks`: how many reads it may take for the page to come to rest - two reads in a row
    that list the same controls. A page still changing after that is sent as it is,
    marked `still_changing`. `first_after_s`: wait this long before the first look (a key
    press returns at once; two quick looks would both see the page it has not left yet)."""
    if _NO_PAGE_AFTER.get() or not _called_by_the_loop() or not _in_the_owners_browser():
        return None
    from app.browser import browser_accessibility_reader as _reader

    view, before = None, None
    if first_after_s:
        time.sleep(first_after_s)
    with _reader.since_before_the_action():
        for attempt in range(max(1, looks)):
            if attempt:
                time.sleep(_SETTLE_GAP_S)
            try:
                read = _snapshot({"want_vision": False, "after_action": True})
            except Exception:  # noqa: BLE001 - the action's own result stands without it
                return view
            if not read.success:
                return view
            drop = set(read.private_keys or ())
            view = {k: v for k, v in (read.data or {}).items() if k not in drop and v not in (None, [], {}, "")}
            now = tuple((e.get("role"), e.get("name")) for e in (_PENDING_READ.get("all") or []))
            if looks == 1 or now == before:
                return view
            before = now
    if view is not None and looks > 1:
        view["still_changing"] = True
    return view


def _then_the_page(handler, *, looks: int = 1, first_after_s: float = 0.0):
    """The tool's handler, with the page as it is afterwards added to its result."""
    def act(payload: dict) -> ToolResult:
        result = handler(payload)
        try:
            if _NO_PAGE_AFTER.get() or (not result.success and result.error_type in _NOT_ABOUT_THE_PAGE):
                return result
            view = _page_after(looks, first_after_s=first_after_s)
            if view:
                result.data = {**(result.data or {}), "page_after": view}
        except Exception:  # noqa: BLE001 - the action's result is what matters
            pass
        return result

    act.__wrapped__ = handler
    return act


# What each input tool's own `verified` stands for (action_outcome.of): the intended result
# read back, or only that something on the page moved - which is never success.
_VERIFIED_MEANS = {"click": "changed", "key": "changed", "type": "confirmed", "select": "confirmed",
                   "set_field": "confirmed", "navigate": "confirmed", "tab": "confirmed",
                   "commit": "confirmed", "upload": "confirmed", "media": "confirmed", "steps": "confirmed"}


def settled(result: ToolResult, kind: str) -> ToolResult:
    """Every page input ends with one structured outcome (2026-11-30, after the held-out run:
    presses inside browser_steps, typing and choosing came back with none). The outcome the
    action itself measured is kept; otherwise it is read from the result. A result is
    `verified` only when the outcome is application-confirmed success."""
    data = dict(result.data) if isinstance(result.data, dict) else {}
    out = _ao.of_tool(result, kind=kind, verified_means=_VERIFIED_MEANS.get(kind, "changed"))
    data["outcome"] = out
    result.data = data
    if result.verified and not _ao.is_success(out):
        result.verified = False
    return result


def _with_outcome(handler, kind: str):
    def act(payload: dict) -> ToolResult:
        result = handler(payload)
        try:
            return settled(result, kind)
        except Exception:  # noqa: BLE001 - the action's own result stands
            return result

    act.__wrapped__ = handler
    return act


def new_model_round() -> None:
    """Called by the loop before each model round: the model has now seen whatever the
    last results carried, the page after the last action included - for the conversation
    whose action it was (another conversation's round, a routine's, leaves it waiting)."""
    me = _whose_turn()
    try:
        if _PENDING_READ and _PENDING_READ.get("by", "") == me:
            read = dict(_PENDING_READ)
            _PENDING_READ.clear()
            _take_up(read, new_look=False)
        runtime_router.model_saw_latest_read(me)
    except Exception:  # noqa: BLE001
        pass


def _press_summary(outcome: dict, verified: bool) -> str:
    """What a press's result says, by which of the five states it ended in. A changed screen
    is never called success; a failure the page reports is said as a failure."""
    state = str((outcome or {}).get("state") or "")
    if state == "confirmed_success":
        return "已按下，並在頁面上看到預期的結果。"
    if state == "confirmed_failed":
        return (f"已按下，但頁面顯示失敗（「{(outcome.get('failure_text') or '')[:40]}」）；這次的動作沒有成功，"
                "先看一次頁面再決定，不要直接重按。")
    if state == "uncertain":
        return "已按下，但頁面上同時有成功和失敗的跡象，或讀不到結果，不確定有沒有成功；先看一次頁面。"
    if state == "state_changed_unconfirmed":
        return ("已按下，頁面有變化，但還沒有確認是不是預期的結果（可以用 expect_text 指定成功時會出現的字）；"
                "先看一次頁面再說它成功。")
    if state == "input_sent_no_change":
        return "已按下，但頁面沒有任何變化，不能確定有效果。"
    return "已點擊元素並確認結果。" if verified else "已執行點擊，但沒有確認到結果。"


def _why_refused(r: dict) -> dict:
    """Why the runtime refused a press, kept in the result (2026-12-08). The integrated
    acceptance found every option refused at two scales with nothing saying why: the runtime
    knew (`reason`, what lay on top, which dialog), this tool dropped it. Names and kinds
    only - never a point."""
    out: dict = {}
    if r.get("reason"):
        out["reason"] = str(r["reason"])
    by = r.get("blocked_by") or {}
    if isinstance(by, dict) and by.get("name"):
        out["blocked_by"] = str(by["name"])[:80]
    top = r.get("on_top") or {}
    if isinstance(top, dict) and top:
        cover = top.get("by") or {}
        out["on_top"] = {k: v for k, v in {
            "state": top.get("state"), "reason": top.get("reason"),
            "by_name": str(cover.get("name") or "")[:80] if isinstance(cover, dict) else "",
            "by_role": str(cover.get("role") or "") if isinstance(cover, dict) else ""}.items() if v}
    return out


_MOUSE_KINDS = ("mouse_button",)


def press_record(r: dict, outcome: dict, sent: dict) -> dict:
    """Pure: what one click call did, from what 小言 itself SENT (2026-12-08). The second
    acceptance round judged the way of pressing from the events the page received, and this
    Chrome sends an isTrusted mouse pointerdown for a press made through accessibility too -
    the page could not tell them apart. So: how many UIA Invokes and real mouse clicks went
    out, which of them the page changed after, whether an Invoke was taken but changed
    nothing, whether the result was read back, and why it was refused."""
    path = str((outcome or {}).get("path") or "")
    changed = bool(r.get("page_changed"))
    invokes = int(sent.get("uia_invoke", 0))
    clicks = sum(int(sent.get(k, 0)) for k in _MOUSE_KINDS)
    rec: dict = {"uia_invokes_sent": invokes, "mouse_clicks_sent": clicks,
                 "other_inputs_sent": {k: v for k, v in sent.items() if k != "uia_invoke" and k not in _MOUSE_KINDS}}
    if not r.get("success"):
        rec.update({"changed_by": None, "refused": str(r.get("reason") or r.get("error_type") or "")})
        return rec
    if path == "uia_invoke":
        rec["invoke"] = "changed_the_page" if changed else "taken_no_change"
        rec["changed_by"] = "uia_invoke" if changed else None
    elif path == "mouse_after_invoke":
        rec["invoke"] = "taken_no_change"
        rec["changed_by"] = "mouse_click" if changed else None
    elif path in ("mouse", "mouse_known_way"):
        rec["invoke"] = "not_sent" if not invokes else "sent"
        rec["changed_by"] = "mouse_click" if changed else None
    else:
        rec["changed_by"] = path if changed else None
    rec["read_back"] = str((outcome or {}).get("state") or "")
    rec["confirmed"] = bool((outcome or {}).get("confirmed"))
    return rec


def _click(payload: dict) -> ToolResult:
    _note_acted(payload)
    from app.runtime import input_gate

    counted_before = input_gate.counts()
    r = runtime_router.execute("act_by_ref", payload, timeout=40)
    sent = input_gate.sent_between(counted_before, input_gate.counts())
    outcome = _ao.of(r, kind="click", verified_means="changed")
    pressed = press_record(r, outcome, sent)
    if r.get("success"):
        evidence = r.get("verification_evidence", [])
        verified = _ao.is_success(outcome)
        strat = r.get("strategy_used")
        summary = _press_summary(outcome, verified)
        if strat and strat not in ("normal_click", None) and verified:
            summary = "原本的點擊被頁面上的遮罩擋住，我改用其他方式完成，並確認頁面有了預期的變化。"
        return results.ok(
            summary,
            {"ref": r.get("ref"), "resolved_by": r.get("resolved_by"),
             "strategy_used": strat, "initial_error": r.get("initial_error"),
             "recovery_attempts": r.get("recovery_attempts", []),
             "prev_url": r.get("prev_url"), "current_url": r.get("current_url"),
             "new_tab": r.get("new_tab"), "outcome": outcome, "page_changed": r.get("page_changed"),
             "press_record": pressed,
             **({"second_way": r["second_way"]} if r.get("second_way") else {})},
            executed=True, verified=verified, verification_evidence=evidence,
        )
    fail_data = {"ref": payload.get("target_ref"), "outcome": outcome,
                 "needs_new_snapshot": r.get("needs_new_snapshot", False),
                 "press_record": pressed,
                 **_why_refused(r)}
    if r.get("error_type") == "ambiguous_element":
        _remember_labels(r.get("candidates"), "candidate_id")
        fail_data.update({"candidate_count": r.get("candidate_count"),
                          "candidates": r.get("candidates"),
                          "recommended_action": r.get("recommended_action", "select_candidate")})
    if r.get("recovery_attempts"):
        # The click was blocked and generic recovery already tried alternatives —
        # tell the model so it switches strategy/source instead of re-clicking.
        fail_data.update({"initial_error": r.get("initial_error"),
                          "recovery_attempts": r.get("recovery_attempts"),
                          "recommended_action": "switch_strategy_or_source"})
    return results.fail(r.get("error_type", "click_failed"), r.get("error_message", ""), data=fail_data)


def _find_primary_commit_action(payload: dict) -> ToolResult:
    r = runtime_router.execute("find_primary_commit_action", payload, timeout=20)
    if not r.get("success"):
        return results.fail(r.get("error_type", "find_commit_failed"), r.get("error_message", ""))
    cands = r.get("candidates", [])
    primary = next((c for c in cands if c.get("primary")), None)
    summary = (f"找到主要的「{primary['name']}」按鈕。" if primary
               else f"找到 {len(cands)} 個可能的送出/發布按鈕，但沒有明確的主要按鈕。")
    return results.ok(summary, {"candidates": cands, "count": len(cands),
                               "primary": primary, "revision": r.get("revision")},
                      verified=True)


def _read_page(payload: dict) -> ToolResult:
    r = runtime_router.execute("read_page", payload, timeout=30)
    if r.get("success"):
        text = (r.get("text") or "").strip()
        if not text:
            # 讀不到正文就是失敗——不能回 success 讓模型以為「已讀取頁面」(誠實原則)。
            return results.fail("no_page_text", "這個頁面讀不到可用的正文內容。")
        # 隱私閘(兩條路徑的共同咽喉):郵件/銀行帳務/後台/帳號金鑰頁不送雲端;
        # 其餘正文先遮罩秘密樣式再回給模型。
        from app.browser import page_privacy
        sens = page_privacy.classify_sensitivity(r.get("url", ""), r.get("title", ""))
        from app.agent import turn_context

        # The owner's own request to read their mail (「幫我看 Gmail 有什麼新信」) is
        # theirs to make; a mail page met on the way to something else stays unread.
        if sens.get("category") == "mail" and turn_context.owner_asked_about_mail():
            sens = {"level": page_privacy.NORMAL, "category": "mail_owner_asked"}
        if sens["level"] == page_privacy.SENSITIVE:
            return results.fail(
                "sensitive_page_blocked",
                "這個頁面屬於郵件/帳務/後台/帳號安全類，內容是隱私資料，"
                "我不會把它送給雲端 AI 讀取。若需要，我可以只操作畫面、不讀取內容。")
        text, masked = page_privacy.redact(text)
        n = r.get("text_len", 0)
        tail = "（內容較長，已擷取前段）" if r.get("truncated") else ""
        note = f"（已遮罩 {masked} 段疑似金鑰/卡號資訊）" if masked else ""
        return results.ok(
            f"已讀取這個頁面的內容（約 {n} 字）{tail}{note}。",
            {"title": r.get("title", ""), "url": r.get("url", ""),
             "text": text, "truncated": r.get("truncated", False),
             "redacted_segments": masked},
            executed=True, verified=True,
            verification_evidence=["page_text_read"])
    return results.fail(r.get("error_type", "read_page_failed"),
                        r.get("error_message", "讀不到這個頁面的內容。"))


def _map_read_page(args: dict) -> dict:
    return {"max_chars": int(args.get("max_chars") or 12000)}


def _commit_action(payload: dict) -> ToolResult:
    r = runtime_router.execute("commit_action", payload, timeout=45)
    if r.get("state") == "secondary_confirmation_required":
        # The summary used to say the decision would be made from the publish
        # authorization, and then nothing made it: secondary_confirmation_decision
        # existed and no caller ever reached it. A second screen that only asks
        # 確定要發布嗎 is inside what the user already authorized; one that offers a
        # visibility choice is a decision they have not made, so the authorization for
        # this turn is revoked and they must say 發 again.
        from app.safety import external_action_policy as eap

        secondary = r.get("secondary") or {}
        # Not the LLM-supplied authorization_id - a fabricated one must never count.
        # This handler only runs after safety.evaluate allowed the commit, so the
        # authorization question is already settled locally; what is left to decide is
        # whether this second screen asks something new.
        verdict = eap.secondary_confirmation_decision({"locally_gated": True}, secondary)
        if verdict["may_proceed"]:
            return ToolResult(
                success=False,
                summary="平台又跳了一個確認視窗，內容跟你授權的那一篇一樣，可以按下確認完成發布。",
                executed=True, verified=False, error_type="secondary_confirmation_in_scope",
                data={"secondary": secondary, "decision": verdict,
                      "recommended_action": "commit_the_confirmation_button"})
        # The revoke happens in the loop, which knows the conversation - a tool payload
        # carries no conversation_id, so doing it here would have been a no-op.
        return ToolResult(
            success=False,
            summary="平台的確認視窗又問了一件你還沒決定的事（例如要給誰看），我沒按。"
                    "你說了再發，我才繼續。",
            executed=True, verified=False, error_type="secondary_confirmation_needs_user",
            data={"secondary": secondary, "decision": verdict,
                  "recommended_action": "ask_the_user_and_stop"})
    if r.get("success"):
        post_url = r.get("post_url")
        return results.ok(
            "已執行發布，並確認結果。" + (f"連結：{post_url}" if post_url else ""),
            {"publication": r.get("outcome"), "post_url": post_url, "content_id": r.get("content_id"),
             "strength": r.get("strength"), "strategy_used": r.get("strategy_used")},
            executed=True, verified=True, verification_evidence=r.get("verification_evidence", []))
    if r.get("executed"):
        # The button was pressed but no success evidence — honest, content kept.
        return ToolResult(
            success=False, summary="已按下發布，但目前還沒有看到平台確認發布成功，文章內容仍保留著。",
            executed=True, verified=False, error_type="publish_unverified",
            data={"publication": r.get("outcome"), "verification_evidence": r.get("verification_evidence", []),
                  "recommended_action": "verify_or_recover"})
    return results.fail(r.get("error_type", "commit_failed"), r.get("error_message", ""))


def _upload_image(payload: dict) -> ToolResult:
    import os.path

    local_path = (payload.get("local_path") or "").strip()
    if not local_path:
        return results.fail("missing_local_path",
                            "請提供要上傳的圖片 local_path（配圖 artifact 的本機路徑）。")
    if not os.path.isfile(local_path):
        return results.fail("file_not_found", f"找不到要上傳的圖片：{local_path}")
    # 安全:只能上傳 artifact/uploads/授權 workspace 內的圖片,擋掉任意本機檔(.env/金鑰/profile…)。
    from app.agent import safety
    ok, why = safety.upload_source_allowed(local_path)
    if not ok:
        return results.fail("upload_source_not_allowed",
                            "這個檔案不在允許上傳的範圍（只能上傳小言產生的配圖或授權資料夾裡的圖片）。")
    r = runtime_router.execute("upload_image", payload, timeout=45)
    if r.get("success") and r.get("verified"):
        return results.ok(
            "已把配圖上傳進發文框，並確認圖片進入欄位。",
            {"file_count": r.get("file_count"), "active_backend": r.get("active_backend")},
            executed=True, verified=True,
            verification_evidence=r.get("verification_evidence", []))
    if r.get("executed"):
        # Attempted but the thumbnail/entry isn't confirmed — honest, never a fake success.
        return ToolResult(
            success=False,
            summary=r.get("error_message", "已嘗試上傳，但還沒確認圖片真的進入發文框。"),
            executed=True, verified=False,
            error_type=r.get("error_type", "upload_unverified"),
            data={"recommended_action": "observe_then_verify",
                  "verification_evidence": r.get("verification_evidence", [])})
    return results.fail(r.get("error_type", "upload_failed"), r.get("error_message", ""))


def _map_upload_image(args: dict) -> dict:
    return {"local_path": str(args.get("local_path") or "")}


def _upload_file(payload: dict) -> ToolResult:
    """Hand a local file to a website's file picker -- a video to an online editor, a
    PDF to a form, audio to a transcriber.

    Uploading is sending a copy of the user's file to someone else's server, which is
    why this is medium risk and asks first, and why the source is bounded exactly
    like images: 小言's own artifacts, its uploads folder, and folders the user
    registered -- never an arbitrary path the model came up with.
    """
    import os.path

    local_path = (payload.get("local_path") or "").strip()
    if not local_path:
        return results.fail("missing_local_path", "請提供要上傳的檔案本機路徑。")
    if not os.path.isfile(local_path):
        return results.fail("file_not_found", f"找不到要上傳的檔案：{local_path}")
    from app.agent import safety
    ok, why = safety.upload_file_allowed(local_path)
    if not ok:
        if why == "file_type_not_uploadable":
            return results.fail("upload_source_not_allowed",
                                "這種檔案類型我不會上傳到網站（只接受影片、音訊、圖片和一般文件）。")
        return results.fail("upload_source_not_allowed",
                            "這個檔案不在允許上傳的範圍。請把它放到你授權給我的資料夾"
                            "（例如桌面、下載、文件、影片），我就能上傳。")
    r = runtime_router.execute("upload_file", payload, timeout=60)
    if r.get("success") and r.get("verified"):
        return results.ok(
            "已把檔案放進網頁的上傳欄位，並確認欄位真的收到了。",
            {"file_count": r.get("file_count"), "input_accept": r.get("input_accept"),
             "active_backend": r.get("active_backend")},
            executed=True, verified=True,
            verification_evidence=r.get("verification_evidence", []))
    if r.get("success"):
        # The normal browser: the file dialog accepted the file and closed. That is
        # real, and it is not the page confirming anything -- say both.
        return results.ok(
            "檔案已經交給網頁的檔案選擇視窗，視窗接受並關閉了；我會再看一下頁面有沒有出現它。",
            {"active_backend": r.get("active_backend"), "needs_page_check": True},
            executed=True, verified=False,
            verification_evidence=r.get("verification_evidence", []))
    if r.get("executed"):
        return ToolResult(
            success=False, summary=r.get("error_message", ""),
            data={"active_backend": r.get("active_backend")},
            error_type=r.get("error_type", "upload_unverified"),
            error_message=r.get("error_message", ""),
            executed=True, verified=False,
            verification_evidence=r.get("verification_evidence", []))
    return results.fail(r.get("error_type", "upload_failed"), r.get("error_message", ""))


def _open_my_profile(payload: dict) -> ToolResult:
    # SECURITY: only ever the CURRENT browser's own login — no externally-given URL.
    r = runtime_router.execute("open_my_profile", payload, timeout=40)
    if r.get("success") and r.get("verified"):
        return results.ok(
            "已進到你自己的個人檔案頁。",
            {"via": r.get("via")},
            executed=True, verified=True, verification_evidence=r.get("verification_evidence", []))
    if r.get("executed"):
        return ToolResult(
            success=False,
            summary=r.get("error_message", "還沒能進到你的個人檔案頁。"),
            executed=True, verified=False,
            error_type=r.get("error_type", "profile_entry_not_located"),
            data={"recommended_action": "read_visually_or_report"})
    return results.fail(r.get("error_type", "open_profile_failed"), r.get("error_message", ""))


def _map_open_my_profile(args: dict) -> dict:
    # A platform HINT only (e.g. "facebook") for the session self-alias fallback —
    # never a URL or account. No externally-given URL is accepted.
    return {"platform": str(args.get("platform") or "")}


def _inspect_dialogs(_payload: dict) -> ToolResult:
    r = runtime_router.execute("inspect_dialogs", {}, timeout=20)
    if not r.get("success"):
        return results.fail(r.get("error_type", "inspect_dialogs_failed"), r.get("error_message", ""))
    counts = {k: len(r.get(k, [])) for k in
              ("modals", "overlays", "confirmation_dialogs", "cookie_banners")}
    parts = [f"{k}:{v}" for k, v in counts.items() if v]
    summary = ("頁面上有需要注意的視窗／遮罩。" if parts else "頁面上沒有阻擋操作的彈窗或遮罩。")
    return results.ok(summary, {
        "browser_permission_prompts": r.get("browser_permission_prompts", []),
        "page_dialogs": r.get("page_dialogs", []), "modals": r.get("modals", []),
        "overlays": r.get("overlays", []), "confirmation_dialogs": r.get("confirmation_dialogs", []),
        "cookie_banners": r.get("cookie_banners", [])}, verified=True)


def _inspect_blockers(payload: dict) -> ToolResult:
    r = runtime_router.execute("inspect_blockers", payload, timeout=20)
    if not r.get("success"):
        return results.fail(r.get("error_type", "inspect_blockers_failed"), r.get("error_message", ""),
                            data={"needs_new_snapshot": r.get("needs_new_snapshot", False)})
    covers = bool(r.get("covers_target"))
    summary = ("這個元素被其他元素（可能是遮罩/彈窗/載入層）擋住了。"
               if covers else "這個元素沒有被其他元素擋住。")
    return results.ok(summary, {
        "target_ref": r.get("target_ref"), "covers_target": covers,
        "top_element_at_center": r.get("top_element_at_center"),
        "blocking_elements": r.get("blocking_elements", []),
        "recommended_recovery": r.get("recommended_recovery"),
        "target_bounds": r.get("target_bounds")},
        verified=True)


def _click_candidate(payload: dict) -> ToolResult:
    _note_acted(payload)
    r = runtime_router.execute(
        "act_by_ref", {"act": "click", "candidate_id": payload.get("candidate_id"),
                       "revision": payload.get("revision")}, timeout=30)
    if r.get("success"):
        return results.ok(
            "已點擊所選候選元素。" if r.get("verified") else "已點擊候選元素，但未偵測到明顯變化。",
            {"candidate_id": payload.get("candidate_id"), "current_url": r.get("current_url"),
             "new_tab": r.get("new_tab")},
            executed=True, verified=bool(r.get("verified")),
            verification_evidence=r.get("verification_evidence", []),
        )
    return results.fail(r.get("error_type", "click_failed"), r.get("error_message", ""),
                        data={"candidate_id": payload.get("candidate_id"),
                              "needs_new_snapshot": r.get("needs_new_snapshot", False)})


def _find_candidates(payload: dict) -> ToolResult:
    r = runtime_router.execute("find_candidates", payload, timeout=20)
    if not r.get("success"):
        return results.fail(r.get("error_type", "find_candidates_failed"), r.get("error_message", ""))
    cands = r.get("candidates", [])
    _remember_labels(cands, "candidate_id", "ref")
    goal = _goal_from_intent(payload.get("intent", ""), payload.get("query", ""))
    ranking = candidate_ranker.rank(goal, cands)
    return results.ok(
        f"找到 {len(cands)} 個候選，已依目標排序。"
        + ("（建議向使用者確認）" if ranking["needs_clarification"] else ""),
        {"candidates": cands, "ranked": ranking["ranked_candidates"],
         "confidence": ranking["confidence"], "needs_clarification": ranking["needs_clarification"],
         "clarify_reason": ranking["clarify_reason"], "excluded_count": ranking["excluded_count"],
         "count": r.get("count"), "revision": r.get("revision")},
        verified=True,
    )


def _play_media(payload: dict) -> ToolResult:
    """Local perception-action fast path: on the current results page, select + click
    a real candidate and verify playback, without per-step LLM calls (works offline).
    Staged until real-machine integration evidence is recorded."""
    from app.browser import local_media_controller as lmc

    r = lmc.play_from_current_results(query=payload.get("query", ""),
                                      max_candidates=int(payload.get("max_candidates", 5)))
    if r.get("success"):
        return results.ok(
            "已從目前的搜尋結果挑一個影片播放，並確認正在播放。",
            {"candidate_id": r.get("candidate_id"), "name": r.get("name"),
             "candidates_tried": r.get("candidates_tried"), "source": r.get("source")},
            executed=True, verified=True, verification_evidence=r.get("evidence", []))
    return results.fail(r.get("reason", "no_playable_candidate"),
                        "目前結果裡沒有可成功播放的影片，我據實說明而不是一直重搜。", data=r)


def _verify_media(payload: dict) -> ToolResult:
    r = runtime_router.execute("verify_media", payload, timeout=30)
    # The router returns both verified/playing and verification_evidence/evidence;
    # read either so a real "playing" is never mis-reported as "press play yourself"
    # (the concrete bug: the router returned `playing` but this layer only checked
    # `verified`, so every confirmed playback fell through to the manual-play text).
    is_playing = bool(r.get("verified") or r.get("playing"))
    evidence = r.get("verification_evidence") or r.get("evidence") or []
    media = {"player_state": r.get("player_state"), "audio": r.get("audio"),
             "pressed_play_key": r.get("pressed_play_key")}
    if is_playing:
        return results.ok("影片正在播放。", {"media": media, "url": r.get("url")},
                          executed=True, verified=True, verification_evidence=evidence)
    return ToolResult(success=False, summary="目前還沒偵測到影片在播放。",
                      executed=True, verified=False, verification_evidence=evidence,
                      error_type=r.get("error_type", "media_not_playing"),
                      data={"media": media, "url": r.get("url")})


# What the last page read held, for one tip: a Google Form was filled one field per round
# with the batch tool right there (2026-10-21, runs 9 and 10: 0 batches, 39-48 rounds).
_LAST_READ: dict = {"edits": 0, "tipped": False}


def _batch_tip(summary: str) -> str:
    """After a single-field fill on a page with several fields, once per page read."""
    if _LAST_READ.get("edits", 0) >= 3 and not _LAST_READ.get("tipped"):
        _LAST_READ["tipped"] = True
        return (summary + f"（這一頁有 {_LAST_READ['edits']} 個輸入欄位；同一頁還要填的幾欄、"
                "要選的清單，用 browser_steps 一次做，不用一輪一欄。）")
    return summary


def _type(payload: dict) -> ToolResult:
    _note_acted(payload)
    if not payload.get("target_ref"):
        return _type_at_cursor(payload)
    # act_by_ref(fill) already re-reads the value and only reports success on match.
    r = runtime_router.execute("act_by_ref", payload, timeout=30)
    if r.get("success") and r.get("suggests"):
        # A type-ahead: the text alone does not fill it - one of what the page offers for
        # those words has to be chosen. Said with the choices, so the next call is the choice.
        # Typed, but not filled until a choice is made: the page changed, nothing is confirmed.
        verified = False
        offered = [str(s) for s in (r.get("suggestions") or []) if str(s).strip()]
        if offered:
            summary = ("已輸入文字；這個欄位要從跳出來的選項裡選一個才算填好。現在提供的選項："
                       + "、".join(offered) + "。用 browser_select_option 帶同一個 target_ref 和選項的完整文字選一個"
                       "（搜尋框不用選，直接按 Enter）。")
        else:
            summary = ("已輸入文字；這是邊打邊跳選項的欄位，但目前沒有跳出選項（可能這幾個字沒有對應的選項）。"
                       "換短一點或常見的說法再輸入一次；搜尋框不用選，直接按 Enter。")
        return results.ok(summary, {"ref": r.get("ref"), "value": r.get("actual_value"), "suggestions": offered,
                                    "choose_with": "browser_select_option",
                                    "outcome": _ao.make(_ao.STATE_CHANGED, dispatched=True, path="keyboard",
                                                        why="typed_needs_a_choice")},
                          executed=True, verified=verified,
                          verification_evidence=r.get("verification_evidence", ["value_set"]))
    if r.get("success"):
        # A result that does not say it read the field back is not verified (it used to
        # default to True).
        verified = bool(r.get("verified"))
        return results.ok(
            _batch_tip("已輸入文字，並讀回這個欄位確認。" if verified else
                       "已送出文字，但讀不回這個欄位的內容，不確定有沒有完整打進這個欄位；"
                       "先看一次頁面確認，不要直接重打。"),
            {"ref": r.get("ref"), "resolved_by": r.get("resolved_by"), "value": r.get("actual_value"),
             "outcome": _ao.of(r, kind="type")},
            executed=True, verified=verified,
            verification_evidence=r.get("verification_evidence", ["value_set"]),
        )
    failed = results.fail(r.get("error_type", "type_failed"), r.get("error_message", ""),
                          data={"ref": payload.get("target_ref"), "resolved_by": r.get("resolved_by"),
                                "outcome": _ao.of(r, kind="type"), "chars": r.get("chars"),
                                "needs_new_snapshot": r.get("needs_new_snapshot", False),
                                "recommended_tool": r.get("recommended_tool"),
                                "recommended_action": r.get("recommended_action"),
                                "element": r.get("element"),
                                "expected": r.get("expected"), "actual": r.get("actual_value"),
                                **_why_refused(r)})
    failed.executed = bool(r.get("executed")) or int(r.get("chars") or 0) > 0
    return failed


def _type_at_cursor(payload: dict) -> ToolResult:
    """Type where the cursor is, after the field was clicked.

    「幫我設個GOOGLE表單…」: the form opened and stayed blank - its title and question
    boxes expose no ref, browser_type demanded one, and the model handed the typing
    to the owner (2026-10-15). A person clicks the box and types; so does this."""
    r = runtime_router.execute("type", {"text": payload.get("text", "")}, timeout=30)
    # The same outcome as the fill's keyboard fallback (runtime_router.keyboard_fill_outcome).
    outcome = (runtime_router.keyboard_fill_outcome(r) if "chars" in r
               else _ao.of({**r, "path": "keyboard"}, kind="type"))
    if not r.get("success"):
        failed = results.fail(r.get("error_type") or r.get("error") or "type_failed",
                              r.get("error_message") or "沒有輸入成功。",
                              data={"chars": outcome.get("chars_sent"), "partial": outcome.get("dispatched") == "partial",
                                    "outcome": outcome})
        failed.executed = outcome.get("dispatched") not in (False, None)
        return failed
    if outcome.get("state") == _ao.CONFIRMED_FAILED:
        # Every character went in and the field reads back something else.
        failed = results.fail("value_verification_failed",
                              "字都打進游標所在的欄位了，但它讀回來的不是要輸入的內容；先看一次頁面，不要直接重打。",
                              data={"chars": outcome.get("chars_sent"), "outcome": outcome})
        failed.executed = True
        return failed
    verified = bool(r.get("verified"))
    return results.ok(
        _batch_tip("已輸入到游標所在的欄位。" if verified else
                   "已把文字打進游標所在的欄位，但這種欄位讀不到內容、沒能驗證；看一下畫面確認有沒有出現。"),
        {"chars": r.get("chars"), "at_cursor": True, "verification": r.get("verification"),
         "outcome": outcome},
        executed=True, verified=verified,
        verification_evidence=["value_read_back"] if verified else [])


def _press_key(payload: dict) -> ToolResult:
    from app.agent import safety

    key = str(payload.get("key", "") or "")
    if safety.parse_key(key) is None:
        return results.fail("unknown_key_combo",
                            f"「{key}」不是我認得的按鍵組合，沒有按下任何鍵。")
    if _is_forbidden_close_key(key):
        return results.fail("close_page_shortcut_forbidden",
                            "This key can close a tab or window and is not allowed during browser automation.")
    r = runtime_router.execute("press_key", payload, timeout=20)
    if r.get("success"):
        # Verified only by an observed effect: the page address changed. A key that
        # went down with nothing seen to change is executed, not verified.
        prev, cur = r.get("prev_url"), r.get("current_url")
        evidence = ["key_sent"]
        if prev and cur and prev != cur:
            evidence.append("url_changed")
        elif r.get("verified"):
            evidence += [e for e in (r.get("verification_evidence") or []) if e != "key_sent"]
        # A changed address shows the key did something, not that it did what it was for.
        changed = len(evidence) > 1
        outcome = (_ao.make(_ao.STATE_CHANGED, dispatched=True, path="keyboard", why="address_changed")
                   if changed else
                   _ao.make(_ao.UNCERTAIN, dispatched=True, path="keyboard", why="key_effect_not_read"))
        return results.ok(f"已按下按鍵：{r.get('key')}" + ("（網址變了，但還沒確認是不是預期的結果）" if changed else ""),
                          {"key": r.get("key"), "current_url": cur, "outcome": outcome},
                          executed=True, verified=False, verification_evidence=evidence)
    return results.fail(r.get("error_type", "press_key_failed"), r.get("error_message", ""))


# --- several steps in one call ------------------------------------------------------
# A form took one model round per field (48 rounds for a six-question Google Form,
# 2026-10-16): the model read the page once and then asked for one field at a time.
# These run in order on the refs of the read the model saw; each step is the ordinary
# tool, held to the same safety check (safety judges every step before any runs).
MAX_STEPS = 12
_STEP_TOOLS = {"type": "browser_type", "click": "browser_click",
               "select": "browser_select_option", "key": "browser_press_key"}
# After these the page may have moved on, so the refs read before may point elsewhere.
_MOVES_THE_PAGE = {"click", "select", "key"}
_STEP_KIND = {"browser_type": "type", "browser_click": "click", "browser_select_option": "select",
              "browser_press_key": "key"}
_STATE_ZH = {_ao.INPUT_SENT_NO_CHANGE: "按了但頁面沒有變化", _ao.STATE_CHANGED: "頁面變了但還沒確認是預期的結果",
             _ao.UNCERTAIN: "不確定有沒有成功", _ao.CONFIRMED_FAILED: "頁面顯示沒有成功",
             _ao.NOT_DISPATCHED: "沒有送出"}
_FOCUS_KEYS = {"tab", "shift+tab"}


def step_calls(args: dict) -> list[tuple[str, dict]]:
    """The ordinary tool call behind each step. ValueError names the first bad step."""
    steps = (args or {}).get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("steps 是空的：至少要有一步。")
    if len(steps) > MAX_STEPS:
        raise ValueError(f"一次最多 {MAX_STEPS} 步，這次有 {len(steps)} 步；分成幾次做。")
    revision = (args or {}).get("revision")
    out: list[tuple[str, dict]] = []
    for n, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            raise ValueError(f"第 {n} 步不是一個步驟物件。")
        do = str(step.get("do") or "").strip().lower()
        tool = _STEP_TOOLS.get(do)
        if tool is None:
            raise ValueError(f"第 {n} 步的 do「{do}」不認得；只能是 type / click / select / key。")
        ref = str(step.get("target_ref") or "").strip()
        named = "" if ref else " ".join(str(step.get("target_name") or "").split())
        if do == "type":
            if step.get("text") is None or str(step.get("text")) == "":
                raise ValueError(f"第 {n} 步（type）沒有 text。")
            call = {"text": str(step["text"])}
        elif do == "key":
            if not str(step.get("key") or "").strip():
                raise ValueError(f"第 {n} 步（key）沒有 key。")
            out.append((tool, {"key": str(step["key"]).strip()}))
            continue
        else:
            if not ref and not named:
                raise ValueError(f"第 {n} 步（{do}）沒有 target_ref 或 target_name。")
            call = {}
            if do == "select":
                if not (step.get("label") or step.get("value")):
                    raise ValueError(f"第 {n} 步（select）沒有 label 或 value。")
                for k in ("label", "value"):
                    if step.get(k):
                        call[k] = str(step[k])
        if ref:
            call["target_ref"] = ref
            if revision is not None:
                call["revision"] = revision
        elif named:
            # Found by name on the page as it is when the step runs (_find_named).
            call["target_name"] = named
            if str(step.get("role") or "").strip():
                call["target_role"] = str(step["role"]).strip().lower()
            if step.get("which") not in (None, ""):
                call["which"] = step["which"]
        if do == "click" and str(step.get("expect_text") or "").strip():
            call["expect_text"] = " ".join(str(step["expect_text"]).split())[:120]
        out.append((tool, call))
    return out


# Roles that are the same kind of control for a step named by name: a page calls a field
# edit / textbox / combobox and a button button / link / menuitem depending on the site.
_ROLE_KIND = {"edit": "field", "textbox": "field", "searchbox": "field", "document": "field",
              "combobox": "list", "list": "list", "listbox": "list",
              "button": "press", "link": "press", "menuitem": "press", "tab": "press",
              "checkbox": "press", "radio": "press", "radiobutton": "press", "option": "press",
              "listitem": "press"}
_KIND_OF_STEP = {"type": "field", "select": "list", "click": "press"}


def replay_step(do: str, call: dict) -> dict | None:
    """What a step did, as a step browser_steps can do again by name: the control's name,
    its kind and which of the same name it was - never the text typed or the option
    chosen (those are this request's, and may be the owner's). None when it cannot be
    named (a picture target, an unnamed field)."""
    do = str(do or "").lower()
    if do == "key":
        key = str(call.get("key") or "").strip()
        return {"do": "key", "key": key} if key else None
    if do == "type" and not (call.get("target_ref") or call.get("target_name")):
        return {"do": "type"}                       # at the cursor, after a click
    name = " ".join(target_name(call).split())[:40]
    if not name or do not in _KIND_OF_STEP:
        return None
    role = target_role(call)
    out = {"do": do, "target_name": name}
    if role:
        out["role"] = role
    kind = _ROLE_KIND.get(role, "")
    same = [e for e in _LAST_READ.get("all") or []
            if " ".join(str(e.get("name") or "").split()) == name
            and (not kind or _ROLE_KIND.get(e.get("role", ""), "") == kind)]
    ref = call.get("target_ref")
    if len(same) > 1 and ref:
        at = next((n for n, e in enumerate(same) if e.get("ref") == ref), None)
        if at is not None:
            out["which"] = "first" if at == 0 else "last" if at == len(same) - 1 else str(at + 1)
    return out


def _find_named(call: dict, do: str) -> tuple[dict, str]:
    """The step's control on the page as read just now: the same name (spaces aside),
    the kind of control the step needs, and - when several share the name, as each
    question of a form has its own 「問題類型」 - the one `which` names (first / last /
    a number, counted top to bottom). Refused when it is not there or not one.

    「Only one」 is never taken from the read alone. A read stops at a few hundred controls
    and sees only what is on screen: a second 「刪除」 past the 400th control, or below the
    fold, was never counted and the first was pressed as the only one, and `which="last"`
    picked the last one READ (UIA completeness audit, 2026-11-28). In the owner's browser
    the whole page is counted (every document, on screen or not, no cap) and the read must
    hold every control of that name; anything else is refused - never one picked.

    Second value: "" or why not - "not_found", "ambiguous:N", "beyond:N:M" (N on the page,
    M read), "unconfirmed" (the page could not be counted), "stale" (the page changed since
    the read), "incomplete_not_found" (not in a read that was not complete)."""
    name = " ".join(str(call.pop("target_name") or "").split())
    role = call.pop("target_role", "")
    which = call.pop("which", None)
    want = _ROLE_KIND.get(role) or _KIND_OF_STEP.get(do, "")
    read_all = _LAST_READ.get("all") or []
    pool = [e for e in read_all if " ".join(str(e.get("name") or "").split()) == name]
    if want:
        # Another known kind is never it (a button is not typed into); a role the table
        # does not know (a rich editor reads as group / custom) may be.
        pool = [e for e in pool if _ROLE_KIND.get(e.get("role", ""), want) == want]
    if any(str(e.get("ref") or "").startswith("page:") for e in read_all):
        census = runtime_router.page_census(name)
        if not census.get("available") or not census.get("complete"):
            return call, "unconfirmed"
        live = [c for c in census.get("controls") or []
                if not want or _ROLE_KIND.get(c.get("role", ""), want) == want]
        live_ids = {c.get("runtime_id") for c in live}
        pool_ids = {e.get("runtime_id") for e in pool}
        if not pool:
            return call, (f"beyond:{len(live)}:0" if live else "not_found")
        if "" in pool_ids or None in pool_ids or not pool_ids <= live_ids:
            return call, "stale"
        if len(live_ids) > len(pool_ids):
            return call, f"beyond:{len(live_ids)}:{len(pool_ids)}"
    elif not _LAST_READ.get("complete", True):
        if not pool:
            return call, "incomplete_not_found"
        return call, "unconfirmed"
    if not pool:
        return call, "not_found"
    if len(pool) > 1:
        w = str(which or "").strip().lower()
        if w in ("first", "1", "第一個"):
            pool = pool[:1]
        elif w in ("last", "最後", "最後一個", "-1"):
            pool = pool[-1:]
        elif w.isdigit() and 1 <= int(w) <= len(pool):
            pool = [pool[int(w) - 1]]
        else:
            return call, f"ambiguous:{len(pool)}"
    call["target_ref"] = pool[0]["ref"]
    if _LAST_READ.get("revision") is not None:
        call["revision"] = _LAST_READ["revision"]
    return call, ""


_NAMED_STEP_REFUSALS = {
    "not_found": ("target_not_found", "頁面上現在找不到「{name}」"),
    "incomplete_not_found": ("incomplete_read", "這一頁沒有全部讀完，「{name}」可能在沒讀到的部分；先捲到它附近再讀一次"),
    "unconfirmed": ("incomplete_read", "沒辦法確認整頁只有這一個「{name}」（頁面太長或正在變動），我沒有動它；先捲到它附近再讀一次"),
    "stale": ("stale_element_ref", "頁面在讀取之後變了，「{name}」已經不是剛剛讀到的那個；重新讀一次頁面"),
}


def _named_step_refusal(code: str, name: str) -> tuple[str, str]:
    """(error_type, message) for why a step named by its control was not done."""
    kind, _, rest = code.partition(":")
    if kind == "ambiguous":
        return "ambiguous_element", f"頁面上有 {rest} 個「{name}」，要用 which 指定第幾個（first / last / 數字）"
    if kind == "beyond":
        total, _, read = rest.partition(":")
        return ("incomplete_read",
                f"頁面上有 {total} 個「{name}」，這次只讀到 {read} 個（其餘在畫面外或沒讀到），"
                "沒辦法確定是哪一個，我沒有動它；先捲到目標附近再讀一次，或用讀到的 ref 指定")
    error_type, text = _NAMED_STEP_REFUSALS.get(code, ("target_not_found", "頁面上現在找不到「{name}」"))
    return error_type, text.format(name=name)


def _moves_the_page(step: dict) -> bool:
    do = str(step.get("do") or "").lower()
    if do == "key":
        return "".join(str(step.get("key") or "").lower().split()) not in _FOCUS_KEYS
    return do in _MOVES_THE_PAGE


def _safe_after_a_move(steps: list[dict], i: int) -> bool:
    """After the page moved, the refs of the read before may point elsewhere. Still
    safe: a key, typing at the cursor right after a click or Tab put it in a field, and
    pressing a control again by its unique name (relocated, never at the old point)."""
    step = steps[i]
    do = str(step.get("do") or "").lower()
    if do == "key":
        return True
    if do == "click":
        return True
    if not step.get("target_ref") and step.get("target_name"):
        return True         # found by name on the page read again just before it runs
    if do == "type" and not step.get("target_ref") and i > 0:
        prev = steps[i - 1]
        prev_do = str(prev.get("do") or "").lower()
        return prev_do == "click" or (prev_do == "key" and not _moves_the_page(prev))
    return False


def _page_may_have_moved(steps: list[dict], i: int) -> bool:
    """Would step i+1 be unsafe after steps 0..i? (Kept for the single-pair check.)"""
    if i + 1 >= len(steps):
        return False
    moved = any(_moves_the_page(s) for s in steps[:i + 1])
    return moved and not _safe_after_a_move(steps, i + 1)


def _steps(payload: dict) -> ToolResult:
    """The batch; each step is the ordinary tool. The page afterwards is read once, at the
    end (by this tool's own wrapper), not after every step."""
    token = _NO_PAGE_AFTER.set(True)
    try:
        return _steps_run(payload)
    finally:
        _NO_PAGE_AFTER.reset(token)


def _steps_run(payload: dict) -> ToolResult:
    from app.agent import cancellation
    from app.logging_setup import get_logger

    _log = get_logger("app.tools.browser")
    from app.tools import registry

    try:
        calls = step_calls(payload)
    except ValueError as e:
        return results.fail("invalid_steps", str(e))
    steps = payload.get("steps") or []
    done: list[dict] = []
    typed: list[str] = []
    chosen: list[str] = []     # what was picked in lists: provided too, but not 「written」
    stopped = ""
    # A batch is the batching; its own typing steps owe nobody the tip.
    _LAST_READ["tipped"] = True
    fresh = False           # has the page been read since the last step ran?
    for i, (tool, call) in enumerate(calls):
        if cancellation.active_cancelled():
            stopped = "cancelled"
            break
        if call.get("target_name"):
            # Named by its control's name (a past job replayed, or a page the model has
            # not read): found on the page as it is now, never on an older read.
            if not fresh:
                read = _snapshot({"want_vision": False})
                if not read.success:
                    stopped = "step_failed"
                    done.append({"step": i + 1, "do": steps[i].get("do"), "success": False,
                                 "verified": False, "summary": "讀不到頁面",
                                 "error_type": "page_unreadable", "error_message": read.error_message,
                                 "outcome": _ao.make(_ao.NOT_DISPATCHED, dispatched=False, why="page_unreadable")})
                    break
                _LAST_READ["tipped"] = True
                fresh = True
            wanted = call.get("target_name")
            call, missing = _find_named(dict(call), str(steps[i].get("do") or "").lower())
            if missing:
                error_type, msg = _named_step_refusal(missing, str(wanted))
                done.append({"step": i + 1, "do": steps[i].get("do"), "success": False,
                             "verified": False, "summary": msg,
                             "error_type": error_type,
                             "error_message": msg + "；先 browser_snapshot 看一次頁面。",
                             "needs_new_snapshot": True,
                             "outcome": _ao.make(_ao.NOT_DISPATCHED, dispatched=False, why=error_type)})
                stopped = "step_failed"
                break
            # The control found may differ from what safety judged by name alone.
            from app.agent import safety as _safety

            v = _safety.evaluate(tool, call, declared_risk="low")
            if not v.get("allow") or v.get("requires_confirmation"):
                msg = f"「{wanted}」這一步要先問過才能按，沒有放在一起做"
                done.append({"step": i + 1, "do": steps[i].get("do"), "success": False,
                             "verified": False, "summary": msg, "error_type": "step_needs_its_own_call",
                             "error_message": msg + "；單獨呼叫它。",
                             "outcome": _ao.make(_ao.NOT_DISPATCHED, dispatched=False,
                                                 why="step_needs_its_own_call")})
                stopped = "step_failed"
                break
        elif i > 0 and tool == "browser_click":
            # Anything done before it in the batch may have moved the page - typing
            # grows a box or opens a suggestion list - so the read's position is not
            # trusted: found again by its one name, never clicked at the old point.
            call = {**call, "relocate": True}
        r = registry.dispatch(tool, call)
        fresh = False
        _log.info("browser_steps %d/%d do=%s ref=%s chars=%d relocate=%s -> success=%s verified=%s %s",
                  i + 1, len(calls), steps[i].get("do"), call.get("target_ref", ""),
                  len(call.get("text", "")), bool(call.get("relocate")), r.success, r.verified,
                  r.error_type or "")
        step_outcome = (r.data or {}).get("outcome") if isinstance(r.data, dict) else None
        if not (isinstance(step_outcome, dict) and step_outcome.get("state") in _ao.STATES):
            step_outcome = _ao.of_tool(r, kind=_STEP_KIND.get(tool, "click"),
                                       verified_means=_VERIFIED_MEANS.get(_STEP_KIND.get(tool, "click"), "changed"))
        row = {"step": i + 1, "do": steps[i].get("do"), "success": r.success,
               "verified": _ao.is_success(step_outcome), "summary": r.summary, "outcome": step_outcome}
        again = replay_step(str(steps[i].get("do") or ""), call) if r.success else None
        if again:
            row["replay"] = again        # names only, read now while the refs still mean them
        if not r.success:
            row["error_type"] = r.error_type
            row["error_message"] = r.error_message
            for k in ("needs_new_snapshot", "recommended_tool", "candidates"):
                if isinstance(r.data, dict) and r.data.get(k):
                    row[k] = r.data[k]
        done.append(row)
        if not r.success:
            stopped = "step_failed"
            break
        if tool == "browser_type":
            typed.append(call["text"])
        elif tool == "browser_select_option":
            chosen.append(str(call.get("label") or call.get("value") or ""))
        if _page_may_have_moved(steps, i):
            stopped = "page_may_have_changed"
            break
    ran = len(done)
    ok = ran == len(calls) and all(d["success"] for d in done)
    left = [{"step": n + 1, **steps[n]} for n in range(ran, len(calls))]
    outcome = _ao.worst([d.get("outcome") for d in done])
    if left:
        # Steps that never ran: the batch did not do all it was for, whatever ran did.
        outcome = {**outcome, "incomplete": True, "not_run": len(left)}
    data = {"steps": done, "done": sum(1 for d in done if d["success"]),
            "total": len(calls), "typed": typed, "chosen": chosen, "outcome": outcome}
    if left:
        data["not_run"] = left
    executed = any((d.get("outcome") or {}).get("dispatched") for d in done) or any(d["success"] for d in done)
    verified = ok and all(d["verified"] for d in done)
    if ok:
        unconfirmed = [d for d in done if not d["verified"]]
        summary = f"{len(calls)} 步都做完了。" + (
            "" if not unconfirmed else
            "其中" + "、".join(f"第 {d['step']} 步{_STATE_ZH.get(d['outcome'].get('state'), '沒有確認')}"
                               for d in unconfirmed) +
            "；先看一次頁面確認，不要直接重做。")
        return results.ok(summary, data, executed=True, verified=verified,
                          verification_evidence=["each_step_checked"] if verified else [])
    if stopped == "page_may_have_changed":
        summary = (f"做完前 {ran} 步；第 {ran} 步之後頁面可能變了，後面 {len(left)} 步沒做。"
                   "先 browser_snapshot 看一次頁面，再用新的 ref 做剩下的。")
        return ToolResult(success=True, summary=summary, data=data, executed=executed,
                          verified=False, verification_evidence=[])
    if stopped == "cancelled":
        r = results.fail("cancelled", f"使用者要停，做了 {ran} 步就停下來。", data=data)
        r.executed = executed
        return r
    bad = done[-1]
    r = results.fail(bad.get("error_type") or "step_failed",
                     f"第 {bad['step']} 步沒成功（{bad.get('error_message') or bad['summary']}）；"
                     f"前面 {ran - 1} 步已經做了，不用重做。" +
                     (f"後面 {len(left)} 步沒做；處理好這一步後，剩下的可以再用 browser_steps 一起做。"
                      if left else ""),
                     data=data)
    r.executed = executed
    return r


def _get_url(payload: dict) -> ToolResult:
    r = runtime_router.execute("get_current_url", payload, timeout=15)
    if r.get("success"):
        return results.ok(f"目前網址：{r.get('current_url')}",
                          {"url": r.get("current_url"), "title": r.get("title")}, verified=True)
    return results.fail(r.get("error_type", "get_url_failed"), r.get("error_message", ""))


def _bring_to_front(payload: dict) -> ToolResult:
    """Raise the browser window so the user can see 小言 operate (§7). Brings the
    tab to front, then OS-foregrounds the Chromium window via the desktop driver
    and verifies. Skips quietly if the task is being cancelled (never fight an
    in-flight stop / steal focus during an interrupt)."""
    from app.agent import cancellation, operation_visibility_controller as ovc

    if cancellation.active_cancelled():
        return results.ok("使用者要求停止，我就不搶視窗焦點了。",
                          {"skipped": "interrupt_in_progress"}, executed=False, verified=False)
    # §7 once-per-app visibility: don't re-front the same browser window every step,
    # and never steal focus during an interrupt (operation_visibility_controller).
    from app.runtime import lifecycle
    _vd = ovc.should_bring(lifecycle.current_task() or "_", "browser",
                           cancelling=cancellation.active_cancelled())
    if not _vd["bring"]:
        return results.ok("瀏覽器視窗剛才已在前面，我就不重複置頂了。",
                          {"skipped": _vd["reason"]}, executed=False, verified=False)
    r = runtime_router.execute("bring_to_front", payload, timeout=15)
    if not r.get("success") and not r.get("handle"):
        return results.fail(r.get("error_type", "bring_to_front_failed"), r.get("error_message", ""))
    # §十三: VERIFY foreground=true - by READING which window is in front, against the
    # window the browser route chose for this task (P0f F7). It used to bring forward
    # 「a chrome.exe window with this title」 through the desktop tools, and the title it
    # passed was always empty: the first Chrome window in the pile came forward, the
    # task's own or not. One more try goes through the same route, the same window.
    handle = str(r.get("handle") or "")
    title = str(r.get("window_title") or r.get("title") or "")
    window_title, process = title, ""

    def _in_front() -> bool:
        nonlocal window_title, process
        try:
            from app.desktop.drivers import windows_uia as _win

            fg = _win.get_foreground() or {}
        except Exception:  # noqa: BLE001 — visibility must never break the task
            return False
        if handle and str(fg.get("window_handle") or "") == handle:
            window_title = str(fg.get("title") or title)
            process = str(fg.get("process_name") or "")
            return True
        return False

    foreground = _in_front()
    if not foreground and handle:
        again = runtime_router.execute("bring_to_front", payload, timeout=15)
        if str(again.get("handle") or "") == handle:
            foreground = _in_front()
    data = {"foreground": foreground, "window_title": window_title, "process": process,
            "url": r.get("current_url")}
    if foreground:
        return results.ok("我把瀏覽器視窗移到最前面了，你可以看到我的操作。", data,
                          executed=True, verified=True, verification_evidence=["foreground_true"])
    # Could not confirm foreground even after a retry — honest, no "手動點一下".
    return results.ok("我正在把瀏覽器視窗帶到前面；目前系統暫時擋住了置頂，我會在下一步操作時再試一次。",
                      data, executed=True, verified=False)


def _screenshot(payload: dict) -> ToolResult:
    r = runtime_router.execute("screenshot", payload, timeout=30)
    if r.get("success"):
        # Reference only — the image bytes are saved to an artifact, never sent to the LLM.
        return results.ok(
            f"已擷取畫面並存成檔案（{r.get('bytes')} bytes）。",
            {  # same: the id belongs to the artifact store, not to the worker.
             "local_path": r.get("local_path"),
             "bytes": r.get("bytes"), "mime_type": r.get("mime_type")},
            executed=True, verified=True,
        )
    return results.fail(r.get("error_type", "screenshot_failed"), r.get("error_message", ""))


def _wait(payload: dict) -> ToolResult:
    r = runtime_router.execute("wait", payload, timeout=20)
    if r.get("success"):
        return results.ok(f"已等待 {r.get('waited_ms')} 毫秒。", {"waited_ms": r.get("waited_ms")})
    return results.fail(r.get("error_type", "wait_failed"), r.get("error_message", ""))


# --- generic form interaction handlers (§8) ---
def _inspect_form(payload: dict) -> ToolResult:
    r = runtime_router.execute("inspect_form", payload, timeout=20)
    if r.get("success"):
        return results.ok(
            f"找到 {r.get('count')} 個表單欄位，已標記每個欄位的正確操作方式。",
            {"fields": r.get("fields"), "count": r.get("count"), "revision": r.get("revision")},
            verified=True,
        )
    return results.fail(r.get("error_type", "inspect_form_failed"), r.get("error_message", ""))


def _get_options(payload: dict) -> ToolResult:
    r = runtime_router.execute("get_options", payload, timeout=20)
    if r.get("success"):
        current = str(r.get("current") or "")
        return results.ok(f"這個選單有 {r.get('count')} 個選項" + (f"，目前是「{current}」。" if current else "。"),
                          {"options": r.get("options"), "count": r.get("count"),
                           **({"current": current} if current else {})}, verified=True)
    return results.fail(r.get("error_type", "get_options_failed"), r.get("error_message", ""),
                        data={"element": r.get("element")})


def _select_option(payload: dict) -> ToolResult:
    # Typing into a type-ahead, waiting for its choices and pressing one takes a while.
    r = runtime_router.execute("select_option", payload, timeout=45)
    if r.get("success"):
        return results.ok(
            "已選擇選單選項。" if r.get("verified") else "已嘗試選擇選項，但未能確認選定值。",
            {"selected": r.get("selected"), "outcome": _ao.of(r, kind="select"),
             "how": r.get("how") or "", "tries": r.get("tries") or ""},
            executed=True, verified=bool(r.get("verified")),
            verification_evidence=r.get("verification_evidence", []),
        )
    failed = results.fail(r.get("error_type", "select_failed"), r.get("error_message", ""),
                          data={"needs_new_snapshot": r.get("needs_new_snapshot", False),
                                "outcome": _ao.of(r, kind="select"), "tries": r.get("tries") or "",
                                **({"offered": r.get("offered")} if r.get("offered") else {})})
    failed.executed = bool(r.get("executed"))
    return failed


def _set_field(payload: dict) -> ToolResult:
    from app.agent import safety

    # A file handed to a web form leaves the machine: the same boundary as the upload
    # tools (media / documents from the artifact store, uploads or a workspace; never a
    # key, .env or anything protected). browser_set_field used to attach any path.
    files = payload.get("files") or []
    if isinstance(files, str):
        files = [files]
    for f in files:
        ok, why = safety.upload_file_allowed(str(f))
        if not ok:
            return results.fail("upload_file_not_allowed",
                                f"「{f}」不能交給網頁上傳（{why}）；只能上傳授權資料夾裡的圖片、影片、音訊或一般文件。",
                                data={"file": str(f), "reason": why})
    _note_acted(payload)
    r = runtime_router.execute("set_field", payload, timeout=30)
    if r.get("success"):
        return results.ok(
            "已設定欄位。" if r.get("verified") else "已嘗試設定欄位，但未能完全確認。",
            {"checked": r.get("checked"), "selected": r.get("selected"),
             "resolved_by": r.get("resolved_by")},
            executed=True, verified=bool(r.get("verified")),
            verification_evidence=r.get("verification_evidence", []),
        )
    return results.fail(r.get("error_type", "set_field_failed"), r.get("error_message", ""),
                        data={"element": r.get("element"), "recommended_tool": r.get("recommended_tool"),
                              "needs_new_snapshot": r.get("needs_new_snapshot", False)})


def _observe_visual(payload: dict) -> ToolResult:
    r = runtime_router.execute("observe_visual", payload, timeout=40)
    if r.get("success"):
        _remember_labels(r.get("clickable_targets", []), "id", "target_id")
        return results.ok("我看了一下目前的畫面，整理出可操作的目標。",
                          {"source": r.get("source"), "page_type": r.get("page_type"),
                           "clickable_targets": r.get("clickable_targets", []),
                           "groups": r.get("groups"), "player_state": r.get("player_state"),
                           "revision": r.get("revision")}, verified=True)
    return results.fail(r.get("error_type", "observe_failed"), r.get("error_message", ""))


def _click_visual_target(payload: dict) -> ToolResult:
    _note_acted(payload)
    r = runtime_router.execute("click_visual_target", payload, timeout=40)
    if r.get("success"):
        return results.ok("我點了選定的目標，並重新確認了畫面變化。",
                          {"result": r.get("result"), "clicked_target": r.get("clicked_target"),
                           "screen_point": r.get("screen_point"), "next_action": r.get("next_action")},
                          executed=True, verified=r.get("result") == "ok")
    return results.fail(r.get("error_type", "click_failed"), r.get("error_message", ""))


def _open_new_tab(payload: dict) -> ToolResult:
    r = runtime_router.execute("open_url_new_tab", payload, timeout=25)
    if r.get("success"):
        if r.get("landed_on") and not r.get("actual_url"):
            summary = (f"新分頁開了，但網址列顯示的是 {r['landed_on']}，還沒確認到要開的網址；"
                       "先看一下目前的頁面再決定下一步。")
        elif r.get("loaded_by_title") and not r.get("actual_url"):
            summary = (f"已在新分頁開啟，頁面標題是「{r.get('title', '')}」"
                       "（網址列讀不到，用標題變化確認頁面有載入）。")
        else:
            summary = f"已在新分頁開啟：{r.get('actual_url', '')}。"
        return results.ok(summary,
                          {"actual_url": r.get("actual_url"), "title": r.get("title"),
                           "landed_on": r.get("landed_on"),
                           "tab_index": r.get("tab_index"), "tab_count": r.get("tab_count")},
                          executed=True,
                          verified=bool(r.get("actual_url") or r.get("loaded_by_title")),
                          verification_evidence=["new_tab_opened"]
                          + (["address_bar_matches"] if r.get("actual_url") else [])
                          + (["page_title_changed"] if r.get("loaded_by_title") else []))
    return results.fail(r.get("error_type", "open_tab_failed"), r.get("error_message", ""))


def _list_tabs(payload: dict) -> ToolResult:
    r = runtime_router.execute("list_tabs", payload, timeout=20)
    if r.get("success"):
        windows = int(r.get("windows") or 1)
        # Every window of the browser is listed: a list of the one window in use read as
        # 「那個分頁已經不在了」 while the tab was playing in another window.
        where = "" if windows <= 1 else (
            f"（分在 {windows} 個視窗；標了 in_another_window 的在別的視窗，"
            "要關它就用 browser_close_tab 給標題，不用先切過去）")
        return results.ok(f"目前瀏覽器有 {len(r.get('tabs', []))} 個分頁{where}。",
                          {"tabs": r.get("tabs", []), "active_index": r.get("active_index"),
                           "full": r.get("full", False), "windows": windows},
                          executed=True, verified=True,
                          verification_evidence=["tabs_listed"])
    return results.fail(r.get("error_type", "tabs_unavailable"), r.get("error_message", ""))


def _switch_tab(payload: dict) -> ToolResult:
    r = runtime_router.execute("switch_tab", payload, timeout=20)
    if r.get("success"):
        verified = bool(r.get("verified", r.get("switched_to")))
        return results.ok(f"已切換到分頁：{r.get('switched_to', '')}。" if verified else
                          f"切換了分頁，但視窗顯示的是「{r.get('title', '')}」，不確定是不是要的那一頁。",
                          {"switched_to": r.get("switched_to"), "title": r.get("title"),
                           "method": r.get("method")},
                          executed=True, verified=verified,
                          verification_evidence=["window_title_shows_tab"] if verified else [])
    return results.fail(r.get("error_type", "switch_failed"), r.get("error_message", ""))


def _close_tab(payload: dict) -> ToolResult:
    r = runtime_router.execute("close_named_tab", payload, timeout=20)
    if r.get("success") and r.get("verified"):
        n = int(r.get("closed_count") or 1)
        return results.ok(f"已關掉{'' if n == 1 else f' {n} 個'}分頁：{r.get('closed', '')}"
                          "（關掉後重新看過分頁列，確定不在了）。",
                          {"closed": r.get("closed"), "closed_count": n}, executed=True, verified=True,
                          verification_evidence=["tab_gone_from_tab_strip"])
    if r.get("success") and r.get("not_closed"):
        return ToolResult(success=False, summary=f"關掉了：{r.get('closed')}；這些沒關成：{'、'.join(r['not_closed'])}。",
                          executed=True, verified=False, error_type="partly_closed",
                          data={"closed": r.get("closed"), "not_closed": r.get("not_closed")})
    out = results.fail(r.get("error_type", "close_failed"), r.get("error_message", ""))
    out.data = {k: r[k] for k in ("candidates", "tabs") if r.get(k)}
    return out


def _map_close_tab(args: dict) -> dict:
    out = {"title": str(args.get("tab") or args.get("title") or "").strip(), "all": bool(args.get("all"))}
    if args.get("tab_id"):
        # 小言's own routes close a tab they opened by its identity (not offered to the model).
        out["tab_id"] = str(args["tab_id"])
    return out


# --- explicit payload mappers (LLM args -> worker payload) ---
def _map_identity(args: dict) -> dict:
    return dict(args or {})


def _map_click(args: dict) -> dict:
    out = {"act": "click", "target_ref": args.get("target_ref", ""),
           "revision": args.get("revision")}
    if args.get("relocate"):
        # Internal (browser_steps only, not in the schema): pressed again after the page
        # moved it - found by its unique name, never at the old point.
        out["relocate"] = True
    if args.get("candidate_id"):
        out["candidate_id"] = args.get("candidate_id")
    if str(args.get("expect_text") or "").strip():
        out["expect_text"] = " ".join(str(args["expect_text"]).split())[:120]
    return out


def _map_type(args: dict) -> dict:
    return {"act": "fill", "target_ref": args.get("target_ref", "") or "",
            "text": args.get("text", ""), "revision": args.get("revision")}


def _map_navigate(args: dict) -> dict:
    timeout_s = operation_budget.browser_timeout_s(
        "open_url", (args.get("timeout_ms") or 0) / 1000)
    payload = {"url": args.get("url", ""), "timeout_ms": int(timeout_s * 1000)}
    # Internal only (not in the schema the model sees): the next-song path replaces
    # the playing YouTube page when that is the tab in front.
    if args.get("reuse_if_title"):
        payload["reuse_if_title"] = str(args["reuse_if_title"])[:40]
    if args.get("reuse_playing_on"):
        # Internal too: a song asked for goes into the tab already playing on that site.
        payload["reuse_playing_on"] = str(args["reuse_playing_on"])[:40]
    return payload


def _map_press_key(args: dict) -> dict:
    return {"key": args.get("key", "")}


def _is_forbidden_close_key(key: str) -> bool:
    """Read the combo the way it will be pressed (safety.closes_page)."""
    from app.agent import safety

    return safety.closes_page(safety.parse_key(key))


def _map_wait(args: dict) -> dict:
    return {"ms": args.get("ms", 500)}


def _map_ref_only(args: dict) -> dict:
    out = {"target_ref": args.get("target_ref", ""), "revision": args.get("revision")}
    if args.get("candidate_id"):
        out["candidate_id"] = args.get("candidate_id")
    return out


def _map_select_option(args: dict) -> dict:
    out = _map_ref_only(args)
    out["value"] = args.get("value")
    out["label"] = args.get("label")
    return out


def _map_set_field(args: dict) -> dict:
    out = _map_ref_only(args)
    out["value"] = args.get("value")
    if args.get("files"):
        out["files"] = args.get("files")
    return out


def _map_find_commit(args: dict) -> dict:
    return {"action_type": args.get("action_type", "publish"),
            "max_candidates": args.get("max_candidates", 10)}


def _map_commit(args: dict) -> dict:
    out = _map_ref_only(args)
    out["action_type"] = args.get("action_type", "publish")
    out["authorization_id"] = args.get("authorization_id", "")
    out["expected_outcome"] = args.get("expected_outcome", "publication_created")
    return out


# --- registration ---
_SPECS = [
    ToolSpec(
        name="browser_navigate",
        description="開啟指定網址（在共用瀏覽器分頁）。完成後會驗證實際到達的網址。",
        parameters_schema={"type": "object", "required": ["url"], "properties": {
            "url": {"type": "string", "description": "要開啟的完整網址，含 http(s)://"}}},
        handler=_then_the_page(_with_outcome(_navigate, "navigate"), looks=6), capability=_browser_available, payload_mapper=_map_navigate,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_snapshot",
        description="擷取目前頁面的可操作元素清單（每個元素有 ref/role/name/value）。"
                    "第一次操作一頁之前先呼叫此工具取得 ref 與 revision。"
                    "之後每個動作（點擊、輸入、選擇、按鍵、開頁）的結果都會附 page_after："
                    "那就是動作後的頁面，直接用裡面的 ref 接著做，不用再呼叫這個工具；"
                    "只有結果沒有 page_after、標了 still_changing、或等了一下想重看時才再用。",
        parameters_schema={"type": "object", "properties": {
            "max_elements": {"type": "integer", "description": "最多回傳幾個元素（預設 200）"}}},
        handler=_snapshot, capability=_browser_available, payload_mapper=_map_identity,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_click",
        description="點擊由 browser_snapshot（或上一個動作結果的 page_after）取得的元素 ref。"
                    "傳入那次讀取的 revision 以防點到失效元素。"
                    "若回傳 ambiguous_element，請改用其中一個 candidate_id（可同時傳 target_ref 與 "
                    "candidate_id），不要只重新 snapshot。"
                    "結果裡的 page_after 是點完之後的頁面，下一步直接用它的 ref。",
        parameters_schema={"type": "object", "required": ["target_ref"], "properties": {
            "target_ref": {"type": "string", "description": "snapshot 中的元素 ref，例如 e3"},
            "candidate_id": {"type": "string", "description": "當 ref 對應多個元素時，指定候選，例如 c1"},
            "revision": {"type": "integer", "description": "該 snapshot 的 revision"},
            "expect_text": {"type": "string",
                            "description": "按成功時頁面上會出現的字（例如「已儲存」「已送出」）。"
                                           "只有看到它、且頁面沒有顯示失敗，結果才算確認成功；"
                                           "頁面只是有變化，不算成功。"}}},
        handler=_then_the_page(_with_outcome(_click, "click"), looks=3), capability=_browser_available, payload_mapper=_map_click,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_find_primary_commit_action", capability_category="external_commit",
        description="在目前頁面找出主要的「發布／送出／貼文／公開」按鈕（依任務目標評分，排除刪除/取消等破壞性按鈕）。"
                    "發布前用此工具確認要按的是正確的主要按鈕。",
        parameters_schema={"type": "object", "properties": {
            "action_type": {"type": "string",
                            "description": "publish | submit | schedule | save（預設 publish）"},
            "max_candidates": {"type": "integer", "description": "最多回傳幾個候選（預設 10）"}}},
        handler=_find_primary_commit_action, capability=_browser_available,
        payload_mapper=_map_find_commit,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_commit_action", capability_category="external_commit",
        description="執行最終發布／送出，並在事後驗證真的成功（成功提示、新文章連結、內容 ID、"
                    "編輯器清空等）。只按按鈕不算成功。需要有效的一次性發布授權 authorization_id；"
                    "沒有授權時會先請使用者確認。若平台跳出二次確認，會依授權範圍判斷。",
        parameters_schema={"type": "object", "required": ["target_ref"], "properties": {
            "target_ref": {"type": "string", "description": "主要發布按鈕的 ref"},
            "action_type": {"type": "string", "description": "publish | submit | schedule"},
            "authorization_id": {"type": "string", "description": "external_action_policy 核發的一次性授權 id"},
            "expected_outcome": {"type": "string", "description": "預期結果，例如 publication_created"},
            "candidate_id": {"type": "string"},
            "revision": {"type": "integer"}}},
        handler=_with_outcome(_commit_action, "commit"), capability=_browser_available, payload_mapper=_map_commit,
        risk_level="high", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_inspect_dialogs",
        description="檢視目前頁面上的彈窗與遮罩並分類：瀏覽器權限提示、網頁 modal、overlay、"
                    "cookie 橫幅、二次確認框。用於判斷哪些可關閉、哪些要交由使用者確認。",
        parameters_schema={"type": "object", "properties": {}},
        handler=_inspect_dialogs, capability=_browser_available, payload_mapper=_map_identity,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_inspect_blockers",
        description="檢查某個元素是否被其他元素（遮罩、彈窗、cookie 橫幅、載入層）擋住，"
                    "回傳擋住它的元素與建議的處理方式。當點擊回報被攔截時可用此工具了解原因。",
        parameters_schema={"type": "object", "required": ["target_ref"], "properties": {
            "target_ref": {"type": "string", "description": "snapshot 中的元素 ref"},
            "candidate_id": {"type": "string", "description": "若 ref 對應多個元素時指定候選"},
            "revision": {"type": "integer", "description": "該 snapshot 的 revision"}}},
        handler=_inspect_blockers, capability=_browser_available, payload_mapper=_map_ref_only,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_find_candidates",
        description="從目前頁面快照中，依意圖與關鍵字客觀地擷取候選元素並排序（排除廣告/贊助）。"
                    "用於多個相似結果時挑選最相關的自然結果。回傳 candidates 與 ranked（含分數與理由）。",
        parameters_schema={"type": "object", "properties": {
            "intent": {"type": "string", "description": "play_media | open_result | click_button | find_input"},
            "query": {"type": "string", "description": "目標關鍵字（例如：2026 抖音流行音樂）"},
            "roles": {"type": "array", "items": {"type": "string"},
                      "description": "限定角色，如 [\"link\"]"},
            "max_candidates": {"type": "integer", "description": "最多回傳候選數（預設 20）"}}},
        handler=_find_candidates, capability=_browser_available, payload_mapper=_map_identity,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_click_candidate",
        description="點擊 browser_find_candidates 或 ambiguous_element 回傳的某個 candidate_id。",
        parameters_schema={"type": "object", "required": ["candidate_id", "revision"], "properties": {
            "revision": {"type": "integer", "description": "browser_find_candidates returned revision"},
            "candidate_id": {"type": "string", "description": "候選編號，例如 c1"}}},
        handler=_then_the_page(_with_outcome(_click_candidate, "click"), looks=3), capability=_browser_available,
        payload_mapper=_map_identity,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_open_my_profile", capability_category="browser",
        description="進到『目前登入這個瀏覽器的使用者，自己的個人檔案頁』。永遠是目前這個瀏覽器的登入者本人，"
                    "用視覺辨識並點頭像／帳號選單→「查看你的個人檔案」進入，點不到時用目前登入身分動態導航；"
                    "不接受、不記住任何網址或帳號（跨使用者安全）。學習使用者發文風格、或要看使用者自己貼文時先用這個，"
                    "別停在首頁動態牆（那是別人的貼文）。可給 platform 提示（如 facebook）協助 fallback。",
        parameters_schema={"type": "object", "properties": {
            "platform": {"type": "string",
                         "description": "可選：平台提示（如 facebook），僅用於 fallback 導航；不是網址、不是帳號"}}},
        handler=_with_outcome(_open_my_profile, "navigate"), capability=_browser_available, payload_mapper=_map_open_my_profile,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_upload_image", capability_category="browser",
        description="把一張本機圖片（配圖 artifact 的 local_path）上傳到目前頁面的發文圖片欄位（相片／圖片）。"
                    "請在 browser_commit_action 正式發布『之前』呼叫；上傳後會驗證圖片是否真的進入發文框，"
                    "只點到『相片』按鈕或只送出路徑都不算成功。CDP/isolated 用 set_input_files；"
                    "正常瀏覽器需先點開檔案視窗再放入。",
        parameters_schema={"type": "object", "required": ["local_path"], "properties": {
            "local_path": {"type": "string",
                           "description": "要上傳的圖片本機完整路徑（通常是配圖 artifact 的 local_path）"}}},
        handler=_with_outcome(_upload_image, "upload"), capability=_browser_available, payload_mapper=_map_upload_image,
        risk_level="medium", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_upload_file", capability_category="browser",
        description="把一個本機檔案（影片、音訊、圖片、PDF、Word/Excel/簡報、字幕、文字檔）"
                    "放進目前網頁的上傳欄位。用在線上工具需要你提供檔案的時候：線上剪輯"
                    "要影片、轉檔網站要原始檔、表單要附件。上傳後會確認欄位真的收到檔案；"
                    "只點到『上傳』按鈕不算成功。會先請使用者同意，因為這是把檔案傳到別人的網站。"
                    "發文配圖用 browser_upload_image。",
        parameters_schema={"type": "object", "required": ["local_path"], "properties": {
            "local_path": {"type": "string",
                           "description": "要上傳的檔案本機完整路徑"}}},
        handler=_with_outcome(_upload_file, "upload"), capability=_browser_available, payload_mapper=_map_upload_image,
        risk_level="medium", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_verify_media", capability_category="media",
        description="驗證目前頁面是否真的在播放媒體（檢查 video/audio 的 paused 與 currentTime 是否增加）。"
                    "用於確認『播放』類任務是否真的成功。",
        parameters_schema={"type": "object", "properties": {}},
        handler=_verify_media, capability=_browser_available, payload_mapper=_map_identity,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    # Local perception-action fast path (low-resource, offline-capable). Registered +
    # wired + executable; STAGED (not exposed) until real-machine integration evidence
    # is recorded — the existing find_candidates→click_candidate→verify_media flow is
    # the exposed path.
    ToolSpec(
        name="browser_play_media", capability_category="media",
        description="在目前的搜尋結果頁，本機自動挑一個非廣告、非 Shorts、可播放的影片點擊並驗證播放"
                    "（不需逐步詢問 AI，AI 暫時斷線也能繼續）。",
        parameters_schema={"type": "object", "properties": {
            "query": {"type": "string", "description": "目標關鍵字，用於排序候選"},
            "max_candidates": {"type": "integer", "description": "最多嘗試幾個候選（預設 5）"}}},
        handler=_with_outcome(_play_media, "media"), capability=_browser_available, payload_mapper=_map_identity,
        risk_level="low", state="staged", has_integration_test=False, domain="browser",
    ),
    # Normal-browser visible operation (UIA/Vision). Registered + wired to the loop;
    # STAGED until (1) the LLM/Vision TLS trust issue is resolved so vision calls
    # work, and (2) real integration evidence is recorded — then flipped to STABLE.
    ToolSpec(
        name="browser_observe_visual",
        description="在沒有 CDP 的正常瀏覽器中，用 UIA 無障礙資訊或畫面理解，整理出目前頁面的可點擊目標"
                    "（搜尋框、按鈕、連結、影片）與播放器狀態。",
        parameters_schema={"type": "object", "properties": {
            "goal": {"type": "string", "description": "目前任務目標，協助挑出相關目標"}}},
        handler=_observe_visual, capability=_browser_available, payload_mapper=_map_identity,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_click_visual_target",
        description="點擊 browser_observe_visual 回傳的某個可見目標（用 target_id），座標會經 DPI 換算；"
                    "點擊後重新觀察並驗證，失效目標會被排除並換下一個。",
        parameters_schema={"type": "object", "required": ["target_id"], "properties": {
            "target_id": {"type": "string", "description": "observe 回傳的目標 id"},
            "goal": {"type": "string"}}},
        handler=_with_outcome(_click_visual_target, "click"), capability=_browser_available, payload_mapper=_map_identity,
        # Proven on the real machine against a button drawn on a canvas, where the
        # accessibility tree has nothing: found by sight, clicked, and the page itself
        # confirmed the hit (tests/integration/test_click_what_it_can_only_see.py).
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_open_new_tab",
        description="在『新分頁』開啟一個網址（不會蓋掉目前這頁）。需要一邊保留目前的頁、一邊開另一個參考頁/"
                    "另一個任務頁時用這個；開完新分頁會變成作用中，之後的操作都在新分頁，要回去用 browser_switch_tab。",
        parameters_schema={"type": "object", "required": ["url"], "properties": {
            "url": {"type": "string", "description": "要在新分頁開啟的網址"}}},
        handler=_then_the_page(_with_outcome(_open_new_tab, "tab"), looks=6), capability=_browser_available,
        payload_mapper=_map_identity,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_list_tabs",
        description="列出目前瀏覽器開啟的所有分頁（index／網址／標題／哪個是作用中），"
                    "用於切換或重用既有分頁。",
        parameters_schema={"type": "object", "properties": {}},
        handler=_list_tabs, capability=_browser_available, payload_mapper=_map_identity,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_switch_tab",
        description="切換到指定的既有分頁（用 index 或 domain 網域片段），切換後的操作都在那個分頁。不會關閉任何分頁。",
        parameters_schema={"type": "object", "properties": {
            "tab_ref": {"type": "string"}, "domain": {"type": "string"},
            "index": {"type": "integer"}}},
        handler=_then_the_page(_with_outcome(_switch_tab, "tab"), looks=3), capability=_browser_available,
        payload_mapper=_map_identity,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_close_tab",
        description="關掉瀏覽器分頁（使用者說「把 YouTube 分頁關掉」時）。tab 放分頁標題裡的字；"
                    "剛好符合一個才會關，符合好幾個會回傳候選讓你問使用者；小言自己的控制頁不會關。"
                    "關完會重新讀分頁列確認真的不見了。只在使用者要關分頁、或要收掉你自己剛開的分頁時用。",
        parameters_schema={"type": "object", "required": ["tab"], "properties": {
            "tab": {"type": "string", "description": "分頁標題裡的字，例如「YouTube」「晴天」"},
            "all": {"type": "boolean", "description": "使用者說「都關掉」時才給 true：符合的分頁全部關掉"}}},
        handler=_with_outcome(_close_tab, "tab"), capability=_browser_available, payload_mapper=_map_close_tab,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_type",
        description=("在網頁上輸入文字（一欄）。同一頁要填好幾欄（例如表單的標題、說明和幾個問題）時，"
                     "改用 browser_steps 一次交代，不要一輪只填一欄。"
                     "先用 browser_snapshot：forms 裡的 edit 欄位都有 ref 和目前內容（value），"
                     "要填哪一欄就帶那一欄的 target_ref，小言會把游標放進那一欄再輸入並讀回確認"
                     "（例如表單的「表單標題」「問題」；value 空的就是剛新增還沒填的那一題）。"
                     "只有快照裡真的找不到那個欄位時，才先點它讓游標進去，再不帶 target_ref 輸入到游標所在的欄位。"
                     "輸入會取代欄位原有內容（重複執行不會變成兩份）；"
                     "讀得到欄位值時回報是否真的驗證成功，讀不到就明說沒驗到，不會當成成功。"
                     "讀不到 ref 不是做不到的理由：點欄位再打字，不要把輸入丟回給使用者自己做。"),
        parameters_schema={"type": "object", "required": ["text"], "properties": {
            "target_ref": {"type": "string",
                           "description": "snapshot 中的輸入框 ref；省略＝輸入到目前游標所在的欄位"},
            "text": {"type": "string", "description": "要輸入的文字"},
            "revision": {"type": "integer", "description": "該 snapshot 的 revision"}}},
        handler=_then_the_page(_with_outcome(_type, "type")), capability=_browser_available, payload_mapper=_map_type,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_press_key",
        description="在目前頁面按下一個鍵（例如 Enter、Tab、Escape）。結果裡的 page_after 是按完之後的頁面。",
        parameters_schema={"type": "object", "required": ["key"], "properties": {
            "key": {"type": "string", "description": "按鍵名稱，例如 Enter"}}},
        handler=_then_the_page(_with_outcome(_press_key, "key"), looks=3, first_after_s=0.6), capability=_browser_available,
        payload_mapper=_map_press_key,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_read_page",
        description="讀出『目前這個開著的頁面』的可讀正文內容，讓你理解這頁在講什麼。"
                    "適合 JS 動態頁、需要登入才看得到的頁面（這些 web_fetch 讀不到）；"
                    "會挑主要內容、去掉選單/廣告/腳本。純讀取、不點擊。要看某個公開網址用 web_fetch 更輕。",
        parameters_schema={"type": "object", "properties": {
            "max_chars": {"type": "integer", "description": "最多讀幾個字（預設 12000）"}}},
        handler=_read_page, capability=_browser_available, payload_mapper=_map_read_page,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_get_url",
        description="取得目前頁面的網址與標題。",
        parameters_schema={"type": "object", "properties": {}},
        handler=_get_url, capability=_browser_available, payload_mapper=_map_identity,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_bring_to_front",
        description="把瀏覽器視窗移到最前面，讓使用者看得到正在操作網頁。"
                    "操作可見網頁前可先呼叫；同一視窗連續操作不必每步都呼叫。"
                    "若使用者要求停止，會自動略過不搶焦點。",
        parameters_schema={"type": "object", "properties": {}},
        handler=_bring_to_front, capability=_browser_available, payload_mapper=_map_identity,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_screenshot",
        description="擷取目前頁面的畫面截圖。",
        parameters_schema={"type": "object", "properties": {}},
        handler=_screenshot, capability=_browser_available, payload_mapper=_map_identity,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_wait",
        description="等待一段時間（毫秒），用於頁面載入或動畫完成。",
        parameters_schema={"type": "object", "properties": {
            "ms": {"type": "integer", "description": "等待毫秒數，最多 15000"}}},
        handler=_then_the_page(_wait), capability=_browser_available, payload_mapper=_map_wait,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_inspect_form",
        description="檢視目前頁面的表單欄位清單，並標記每個欄位正確的操作方式"
                    "（文字輸入用填寫、下拉選單用選項、勾選框用勾選）。填表前先用此工具了解欄位型態。",
        parameters_schema={"type": "object", "properties": {}},
        handler=_inspect_form, capability=_browser_available, payload_mapper=_map_identity,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_get_options",
        description="取得某個下拉選單（select）的所有可選選項（value 與顯示文字）。"
                    "選擇選項前先用此工具確認有哪些選項。",
        parameters_schema={"type": "object", "required": ["target_ref"], "properties": {
            "target_ref": {"type": "string", "description": "snapshot 中的選單 ref"},
            "candidate_id": {"type": "string", "description": "若 ref 對應多個元素時指定候選"},
            "revision": {"type": "integer", "description": "該 snapshot 的 revision"}}},
        handler=_get_options, capability=_browser_available, payload_mapper=_map_ref_only,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_select_option",
        description="在下拉選單或選項清單中選擇一個選項（用顯示文字 label，或 value）。"
                    "對 select 元素、snapshot 裡標著 choose_with 的清單（例如 Google 表單的「問題類型」，"
                    "label 填「簡答」「詳答」「選擇題」…）都用此工具，不要用 browser_type，也不要自己點開再點。"
                    "清單的 value 是它現在的選項：已經是要的就不用選（表單打完題目後常會自動選好題型）。"
                    "「輸入文字後要從跳出的清單選一個」的欄位（combobox，例如類別、城市、標籤）也用這個："
                    "label 填要的選項文字，小言會先把字打進去、等網站列出選項再選；網站沒有一樣的選項時"
                    "會回傳它實際提供的選項，從裡面挑一個完整的文字再選一次（不要自己按上下鍵或亂點）。",
        parameters_schema={"type": "object", "required": ["target_ref"], "properties": {
            "target_ref": {"type": "string", "description": "snapshot 中的選單 ref"},
            "value": {"type": "string", "description": "選項的 value"},
            "label": {"type": "string", "description": "選項的顯示文字（與 value 擇一）"},
            "candidate_id": {"type": "string", "description": "若 ref 對應多個元素時指定候選"},
            "revision": {"type": "integer", "description": "該 snapshot 的 revision"}}},
        handler=_then_the_page(_with_outcome(_select_option, "select"), looks=3), capability=_browser_available,
        payload_mapper=_map_select_option,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_set_field",
        description="通用欄位設定：只要說明要把哪個欄位設成什麼值，會依欄位真實型態自動選擇正確操作"
                    "（文字框→填寫、下拉選單→選項、勾選框→勾選、按鈕→點擊、檔案欄位→選檔）。"
                    "不需要自己判斷該用填寫還是選擇。",
        parameters_schema={"type": "object", "required": ["target_ref"], "properties": {
            "target_ref": {"type": "string", "description": "snapshot 中的欄位 ref"},
            "value": {"type": "string", "description": "要設定的值（文字、選項、true/false 等）"},
            "files": {"type": "array", "items": {"type": "string"},
                      "description": "檔案欄位用的檔案路徑清單"},
            "candidate_id": {"type": "string", "description": "若 ref 對應多個元素時指定候選"},
            "revision": {"type": "integer", "description": "該 snapshot 的 revision"}}},
        handler=_then_the_page(_with_outcome(_set_field, "set_field")), capability=_browser_available, payload_mapper=_map_set_field,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
    ToolSpec(
        name="browser_steps",
        description=("看過一次 browser_snapshot 之後，把接下來要做的幾步一次交代（填表最常用）："
                     "例如三個欄位各打什麼、一個清單選什麼，照順序一步一步做，每步和單獨呼叫 "
                     "browser_type / browser_click / browser_select_option / browser_press_key 一樣會檢查。"
                     "填欄位、選清單請放前面。點擊、選擇、按鍵之後頁面可能變了，之後只能接："
                     "再點按鈕（例如再按一次「新增問題」，會照名稱重新找那個按鈕）、按鍵、"
                     "或點完立刻不帶 target_ref 打字（新增的欄位通常游標已經在裡面）；"
                     "例如 [點新增問題, 打第一題, 點新增問題, 打第二題…] 可以一次做完。"
                     "其他帶 ref 的步驟會先不做，回報後請用結果裡的 page_after（做完之後的頁面）接著做。"
                     "需要使用者確認的步驟（送出、發布、付款…）不能放進來，要單獨呼叫。"
                     "某一步失敗就停在那一步，前面做好的不用重做。"
                     "也可以不看頁面、用 target_name 寫元素的名稱（例如照過去成功的做法重做）："
                     "那一步會先重新讀頁面、照名稱找那個元素再做；同名的有好幾個時用 which 指定"
                     "（first / last / 第幾個，由上往下數），找不到或不只一個就停下來回報。"),
        parameters_schema={"type": "object", "required": ["steps"], "properties": {
            "steps": {"type": "array", "maxItems": MAX_STEPS, "description": "照順序要做的步驟",
                      "items": {"type": "object", "required": ["do"], "properties": {
                          "do": {"type": "string", "enum": ["type", "click", "select", "key"],
                                 "description": "type 輸入、click 點擊、select 選清單、key 按鍵"},
                          "target_ref": {"type": "string",
                                         "description": "snapshot 中的元素 ref（type 省略＝打在游標所在的欄位）"},
                          "target_name": {"type": "string",
                                          "description": "沒有 ref 時，元素的名稱（照名稱在當下頁面找）"},
                          "role": {"type": "string",
                                   "description": "配合 target_name：元素種類，例如 button、edit、list"},
                          "which": {"type": "string",
                                    "description": "配合 target_name：同名有好幾個時選哪個（first / last / 數字）"},
                          "text": {"type": "string", "description": "type 要輸入的文字"},
                          "label": {"type": "string", "description": "select 要選的選項文字"},
                          "value": {"type": "string", "description": "select 要選的選項 value（與 label 擇一）"},
                          "key": {"type": "string", "description": "key 要按的鍵，例如 Tab、Enter"},
                          "expect_text": {"type": "string",
                                          "description": "click 成功時頁面上會出現的字；沒看到就不算確認成功"}}}},
            "revision": {"type": "integer", "description": "那次 snapshot 的 revision"}}},
        handler=_then_the_page(_with_outcome(_steps, "steps"), looks=3), capability=_browser_available, payload_mapper=_map_identity,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
    ),
]

for _spec in _SPECS:
    register(_spec)
