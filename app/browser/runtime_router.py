"""Browser Runtime Router (開發指令: 通用 Agent 瀏覽器底層路由).

THE single front door every browser_* tool calls instead of hitting the bundled
worker directly. It picks the runtime per mode and NEVER silently falls back to
the bundled test Chromium:

  auto         -> existing_uia (take over the user's normal, visible browser)
  existing_uia -> drive the user's open/installed normal browser via the Win32
                  UIA executor (visible); DOM-only ops (snapshot/click-by-ref/
                  media-verify) use CDP IF the same normal browser exposes a debug
                  port, else return an honest needs_browser_attach — never bundled.
  cdp          -> attach Playwright over CDP to the user's normal browser (worker
                  system mode)
  isolated     -> the bundled BrowserWorker (ONLY when explicitly requested / tests)

Mode comes from XIAOYAN_BROWSER_RUNTIME (default `auto`). UIA failure does NOT
fall back to bundled (§: 不得 fallback bundled).
"""

from __future__ import annotations

import contextvars
import os
import re
import subprocess
import threading
import time
from typing import Any, Optional

from app.browser import existing_browser_executor as uia
from app.browser import service as worker_service
from app.browser import task_binding, window_choice, window_identity
from app.browser.vision.observation_state import ObservationState
from app.logging_setup import get_logger

logger = get_logger("app.browser.runtime_router")

AUTO, EXISTING_UIA, CDP, ISOLATED = "auto", "existing_uia", "cdp", "isolated"
_RUNTIME_SETTING = "browser_runtime"
_RUNTIME_EXPLICIT_SETTING = "browser_runtime_explicit"

# Actions the visible UIA executor can perform directly (no page DOM needed).
# DOM actions that only read.
_LOOKS_ONLY = frozenset({"snapshot", "observe_visual", "find_candidates", "get_options", "inspect_form",
                         "inspect_dialogs", "inspect_blockers", "read_page", "read_profile_posts", "list_tabs",
                         "verify_media", "bring_to_front_browser", "find_primary_commit_action"})
_UIA_DIRECT = {"open_url", "open_url_new_tab", "bring_to_front", "type", "press_key",
               "wait", "scroll", "get_current_url", "screenshot", "detect_browser",
               "focused_field"}
_LAST_OPEN = {"url": "", "t": 0.0}   # 最近一次開的網址+時間,用來去重「短時間內重複開同一頁」
# Actions that need page DOM/Accessibility (CDP-aux if available, else honest stop).
_DOM_ACTIONS = {"snapshot", "act_by_ref", "find_candidates", "get_options",
                "select_option", "set_field", "inspect_form", "verify_media",
                "inspect_dialogs", "find_primary_commit_action", "commit_action",
                "inspect_blockers", "bring_to_front_browser", "read_profile_posts",
                "observe_visual", "click_visual_target", "list_tabs", "switch_tab",
                "read_page", "close_named_tab"}
# DOM actions that Vision CAN handle without CDP (understand-the-screen + click).

_LOCK = threading.Lock()
# A job's own PINNED window (browser.job_window) - the only window still kept for the whole
# program. Every other task works in the window it bound itself (task_binding, P0d W1).
_NORMAL_HANDLE: dict[str, Optional[str]] = {"handle": None}
# Why a task has no window to act or read in: said as it is, never worked around.
# A browser window a desktop command brought to the front in this request (P0f F5).
FRONTED_BY_DESKTOP = "browser_window_fronted_by_desktop_tool"
_NO_WINDOW_FOR_THIS_TASK = ("bound_window_lost", "job_window_closed", "browser_in_use_by_another_task",
                            *window_choice.NO_CHOICE, FRONTED_BY_DESKTOP, "work_tab_changed", "task_stopped",
                            "work_window_lost")
_WORK_WINDOW_LOST = {"ok": False, "reason": "work_window_lost", "why": "work_window_lost",
                     "error_message": "我這次工作用的瀏覽器視窗已經不在我手上了，所以先停下來；"
                                      "不會另開一個新視窗，也不會改用你原本的視窗。"}


_MAXIMIZED_ONCE: set = set()


def _window_state(handle: str) -> dict:
    try:
        from app.desktop.drivers import windows_uia as _win

        return _win.window_state(handle)
    except Exception:  # noqa: BLE001 - not knowing means maximize as before
        return {}


def _maximize_normal_window(handle: str) -> dict:
    """Give the visible backend browser the same full-window layout as normal Chrome.

    Enabled by default. ``XIAOYAN_BROWSER_MAXIMIZE=0`` is an explicit escape hatch
    for users who prefer their existing browser geometry unchanged.
    """
    if os.environ.get("XIAOYAN_BROWSER_MAXIMIZE", "1").strip().lower() in (
            "0", "false", "no", "off"):
        return {"success": True, "maximized": False, "skipped": "disabled"}
    if window_kept_as_is():
        return {"success": True, "maximized": False, "skipped": "owner_window_kept_as_is"}
    # This ran before nearly every browser action, and maximize() goes through restore
    # first - so the owner watched Chrome shrink and grow again and again while 小言
    # opened one page (2026-11-02). A window that is already maximized is left alone,
    # and a window is maximized once: if the owner makes it smaller again, that stays.
    state = _window_state(handle)
    if state.get("maximized"):
        return {"success": True, "maximized": True, "verified": True, "already": True,
                "bounds": state.get("bounds") or {}}
    if handle in _MAXIMIZED_ONCE:
        return {"success": True, "maximized": False, "skipped": "owner_size_kept",
                "bounds": state.get("bounds") or {}}
    _MAXIMIZED_ONCE.add(handle)
    try:
        result = uia.maximize(handle)
    except Exception as exc:  # noqa: BLE001 - window geometry must not break navigation
        result = {"success": False, "maximized": False,
                  "error": f"maximize_failed:{type(exc).__name__}"}
    if not result.get("maximized"):
        logger.info("normal browser maximize not verified: %s", result.get("error") or "unknown")
    return result


# Per-flow runtime override for integration tests and explicit operator flows. Product
# tasks do not use it to switch to a separate browser profile.
_MODE_OVERRIDE: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "rt_mode_override", default=None)


# A job that must not send pictures of the screen to any AI model (social work on real
# platforms, 2026-11-17: a look-only observation of a signed-in Facebook page sent a
# screenshot to Gemini while real AI was off). Inside `no_picture_model()` every page read
# is accessibility only, whoever asks for it (the publish-button search included).
_NO_PICTURE_MODEL: contextvars.ContextVar[bool] = contextvars.ContextVar("rt_no_picture_model", default=False)


class no_picture_model:
    def __enter__(self):
        self._token = _NO_PICTURE_MODEL.set(True)
        return self

    def __exit__(self, *exc):
        _NO_PICTURE_MODEL.reset(self._token)
        return False


def picture_model_allowed() -> bool:
    return not _NO_PICTURE_MODEL.get()


# A read-only look at a tab the OWNER opened in their own Chrome (M9-C owner-tab mode,
# 2026-12-04): the window stays exactly as the owner left it - never maximized - and when
# no browser window is open, none is started (there is nothing of the owner's to look at).
_KEEP_WINDOW_AS_IS: contextvars.ContextVar[bool] = contextvars.ContextVar("rt_keep_window_as_is", default=False)


class keep_window_as_is:
    def __enter__(self):
        self._token = _KEEP_WINDOW_AS_IS.set(True)
        return self

    def __exit__(self, *exc):
        _KEEP_WINDOW_AS_IS.reset(self._token)
        return False


def window_kept_as_is() -> bool:
    return _KEEP_WINDOW_AS_IS.get()


# The paths that carry their own account rule in a job window of their own (the M9 visible
# publisher, the M9-C read-only observation) enter this scope; everywhere else the P0b checks
# apply in a pinned window too. Before (2026-12-04) the skip held for ANY window pinned under
# the current task: a test runner or a future job that pinned its window under the
# conversation's own task would have had every outward press go through unchecked.
_OWN_ACCOUNT_RULE: contextvars.ContextVar[bool] = contextvars.ContextVar("rt_own_account_rule", default=False)


class own_account_rule:
    def __enter__(self):
        self._token = _OWN_ACCOUNT_RULE.set(True)
        return self

    def __exit__(self, *exc):
        _OWN_ACCOUNT_RULE.reset(self._token)
        return False


def set_mode_override(mode: Optional[str]):
    """Force runtime_mode() to `mode` for the current flow. Returns a token for reset()."""
    return _MODE_OVERRIDE.set(mode if mode in (AUTO, EXISTING_UIA, ISOLATED, CDP) else None)


def reset_mode_override(token) -> None:
    try:
        _MODE_OVERRIDE.reset(token)
    except Exception:  # noqa: BLE001 — best-effort cleanup
        pass


def set_persisted_mode(mode: str, *, explicit: bool = True) -> str:
    """Persist one user-selected browser runtime through the single router.

    Older builds wrote ``browser_runtime=isolated`` from launchers and unrelated
    window-mode state.  The explicit marker distinguishes a current, deliberate
    user choice from that stale product default.
    """
    normalized = mode if mode in (AUTO, EXISTING_UIA, ISOLATED, CDP) else AUTO
    from app.db import database

    database.set_setting(_RUNTIME_SETTING, normalized)
    database.set_setting(_RUNTIME_EXPLICIT_SETTING, bool(explicit))
    return normalized


def _persisted_mode() -> str:
    try:
        from app.db import database

        override = (database.get_setting(_RUNTIME_SETTING, "") or "").strip().lower()
        explicit = bool(database.get_setting(_RUNTIME_EXPLICIT_SETTING, False))
    except Exception:  # noqa: BLE001
        return ""
    if override not in (AUTO, EXISTING_UIA, ISOLATED, CDP):
        return ""
    if override == ISOLATED and not explicit:
        logger.info("ignoring stale implicit isolated browser runtime; using visible Chrome")
        return AUTO
    return override


def runtime_mode() -> str:
    """Effective runtime by precedence: flow override -> env -> Settings -> auto.

    The env layer must beat DB settings so tests, launchers, and repair scripts can
    force a deterministic runtime without being masked by stale local preferences.
    """
    forced = _MODE_OVERRIDE.get()
    if forced in (AUTO, EXISTING_UIA, ISOLATED, CDP):
        return forced
    env = os.environ.get("XIAOYAN_BROWSER_RUNTIME", "").strip().lower()
    if env in (AUTO, EXISTING_UIA, ISOLATED, CDP):
        return env
    override = _persisted_mode()
    if override in (AUTO, EXISTING_UIA, ISOLATED, CDP):
        return override
    return AUTO


def _backend(mode: str) -> str:
    if mode == ISOLATED:
        return ISOLATED
    if mode == CDP:
        return CDP
    return EXISTING_UIA  # auto + existing_uia both take over the normal browser


def execute(action: str, payload: Optional[dict] = None, timeout: float = 30.0) -> dict:
    from app.agent import operation_budget

    payload = payload or {}
    from app.runtime import input_gate

    # A session worker whose session ended - or any caller once a live session's gate has
    # stopped - does nothing here: no window is chosen (with the job window gone that would
    # be one of the owner's), nothing is read, sized or pressed (2026-11-29 audit).
    input_gate.check_read(f"browser_runtime:{action}")
    timeout = operation_budget.browser_timeout_s(action, timeout)
    if _is_forbidden_close_action(action):
        return {"success": False, "action": action,
                "error_type": "close_page_operation_forbidden",
                "error_message": "Closing browser pages, tabs, or windows is not allowed during agent tasks."}
    # Official page lock (§五): once a task is locked to its official page, refuse any
    # open_url/navigate to an unrelated source — enforced HERE so every path (including
    # the LLM loop's browser_navigate) is covered, not just the gateway.
    if action in ("open_url", "navigate", "open_url_new_tab"):
        # A file:// address is a READ of that local file: the read blacklist applies,
        # whichever path asked (browser_navigate opened file:///…/.ssh/id_rsa before).
        from app.agent import safety

        if safety.file_url_blocked(payload.get("url", "")):
            return {"success": False, "action": action, "error_type": "read_path_blocked",
                    "error_message": "這個本機檔案位置屬於系統或敏感資料區（例如金鑰、AppData），我不會用瀏覽器打開它。"}
    if action in ("open_url", "navigate"):
        from app.browser import official_page_lock as opl
        gate = opl.check_open(payload.get("url", ""))
        if not gate["allowed"]:
            return {"success": False, "action": action, "error_type": "official_page_lock",
                    "blocked_by": gate["blocked_by"], "blocked_url": gate["blocked_url"],
                    "locked_task_url": gate["locked_task_url"],
                    "error_message": "目前任務已鎖定官方查詢頁，不會再開其他來源。"}
        # 去重:同一個網址在很短時間(8s)內被要求開第二次——常見於 STT 慢、使用者以為沒聽到就
        # 重講一次 → 開了兩個分頁(使用者:有時候執行連續兩次)。第二次直接跳過,不重複開。
        import time as _t
        norm = (payload.get("url", "") or "").rstrip("/").lower()
        now = _t.time()
        # file:// (local fixtures / tests) is never an STT double-open — exempt it so
        # intentional re-navigation (e.g. to invalidate stale refs) still reloads.
        if norm.startswith("file:"):
            norm = ""
        if norm and norm == _LAST_OPEN.get("url") and (now - _LAST_OPEN.get("t", 0.0)) < 8.0:
            logger.info("open dedup: %s 剛開過(<8s),跳過重複", norm)
            return {"success": True, "action": action, "actual_url": payload.get("url", ""),
                    "deduped": True, "note": "same_url_opened_moments_ago"}
        # Remembered only AFTER the open really succeeded (below). Recording it here,
        # before the backend ran, turned a retry after a FAILED open into a 「success」
        # that never called the backend.
        dedup_url = norm
    else:
        dedup_url = ""
    backend = _backend(runtime_mode())
    if backend == ISOLATED:
        r = worker_service.execute(action, payload, timeout)
    elif backend == CDP:
        os.environ.setdefault("XIAOYAN_BROWSER_MODE", "system")
        r = worker_service.execute(action, payload, timeout)
    else:
        # The rate limits of web sites (app/social/pacing.py): how many pages and likes /
        # replies, how often. Fixed numbers; nothing is made to look human.
        from app.social import account_guard, pacing

        # A task that is doing something consequential (a post, a reply, an upload) holds
        # the browser, and so does a job's own pinned window: another task's call would
        # move the page under it - or act in its window (P0 audit, 2026-11-30).
        me = task_binding.task_key()
        other = task_binding.blocked_by(me)
        if other and action != "wait":
            return {"success": False, "action": action, "active_backend": backend,
                    "error_type": "browser_in_use_by_another_task",
                    "error_message": "瀏覽器正被另一件有對外動作的工作使用（例如發文、回覆或上傳），"
                                     "等它做完或停下來，我再做這一步；沒有動到它的視窗。"}
        task_binding.touch(me)
        # A job's own window that has gone away is not replaced by the owner's windows.
        with _LOCK:
            pinned = bool(_NORMAL_HANDLE.get("pinned"))
        if pinned and not _window_we_work_in():
            return {"success": False, "action": action, "active_backend": backend,
                    "error_type": "job_window_closed",
                    "error_message": "小言自己開的瀏覽器視窗已經關掉了；不會改用你的其他視窗"}
        # A page that asks the account holder for a security verification is not acted on -
        # no typing, no paste, no click on 「繼續」 or 「重新傳送」 - on ANY site, before
        # anything reaches it (app/browser/account_challenge, 2026-12-07).
        from app.browser import account_challenge

        if action in _ACTS_ON_THE_PAGE:
            seen = account_challenge.on_page(_work_handle())
            if seen:
                return {**account_challenge.refusal(seen), "action": action, "active_backend": backend}
            # On a social platform the page is read AGAIN right before acting: it may have
            # turned into a verification since the read the action was planned on.
            stopped = _recheck_before_acting(action)
            if stopped is not None:
                return {**stopped, "action": action, "active_backend": backend}
        # A platform paused for an account warning is not acted on (app/social/account_guard).
        held = account_guard.before(action, address=current_address,
                                    last_platform=_PLATFORM_OF_WINDOW.get(_work_handle(), ""))
        if held is not None:
            return {**held, "action": action, "active_backend": backend}
        held = pacing.before(action, payload, address=current_address, name_of=_name_of_target)
        if held is not None:
            return {**held, "action": action, "active_backend": backend}
        r = _existing_uia_execute(action, payload)
        if action in _INPUT_ACTIONS:
            _note_task_input(me, action, payload)
        try:
            # What this window now shows is remembered: a security challenge holds the window.
            url_seen, text_seen, elements_seen = account_challenge.page_of(r)
            if elements_seen or text_seen:
                verdict = account_challenge.detect(url=url_seen, text=text_seen, elements=elements_seen)
                account_challenge.note_page(_work_handle(), verdict, url_seen)
                _note_platform_of_window(url_seen)
                if verdict.get("challenge") and isinstance(r, dict):
                    r["security_challenge"] = {"kind": verdict.get("kind"), "evidence": verdict.get("evidence"),
                                               "message": account_challenge.MESSAGE}
        except Exception:  # noqa: BLE001 - looking never breaks the action
            pass
        try:
            from app.runtime import proactive

            account_guard.after(r, address=current_address, scheduled=proactive.executing_routine())
        except Exception:  # noqa: BLE001 - looking never breaks the action
            pass
    # §7.8 — every browser result reports which runtime actually served it, so the
    # formal path's backend is diagnosable (and a regression to bundled is visible).
    if isinstance(r, dict):
        r.setdefault("active_backend", backend)
        # The page read the MODEL was shown: a later click or fill that names no
        # revision is held to it, not to whatever the runtime read since.
        if action in _MODEL_FACING_READS and r.get("success") and r.get("revision") is not None:
            # A candidate list counts its own lists, not page reads: its number was kept
            # as 「the page read the model saw」, so the next click that named no revision
            # was held to a read that never existed (review, 2026-11-11).
            seen = _OBS.get("revision") if action == "find_candidates" else r.get("revision")
            if seen is not None and payload.get("after_action"):
                # The page as it is after an action, sent back WITH that action's result:
                # the model sees it in its next round. Until then, a call it made in the
                # same round names refs of the read before (model_saw_latest_read).
                # Only the newest of these is kept: the looks taken while the page settles
                # would push the read the model DID see out of the few that are remembered.
                older = _SEEN.get("pending")
                if older is not None and older != seen:
                    (_SEEN.get("controls") or {}).pop(_as_int(older), None)
                _SEEN["pending"], _SEEN["pending_by"] = seen, _whose_turn()
                _remember_read(seen)
            elif seen is not None:
                _SEEN["revision"] = seen
                _SEEN["pending"] = None
                _remember_read(seen)
    if dedup_url:
        _note_open(dedup_url, r)
    return r


def _note_open(norm: str, r) -> None:
    """Remember an open for the double-open guard only when it succeeded and nothing
    says it failed verification; forget it when it failed."""
    import time as _t

    ok = isinstance(r, dict) and bool(r.get("success")) and r.get("verified") is not False
    if ok:
        _LAST_OPEN["url"], _LAST_OPEN["t"] = norm, _t.time()
    elif _LAST_OPEN.get("url") == norm:
        _LAST_OPEN["url"], _LAST_OPEN["t"] = "", 0.0


def _is_forbidden_close_action(action: str) -> bool:
    norm = (action or "").strip().lower().replace("-", "_")
    return norm in {
        "close", "close_page", "close_tab", "close_window", "browser_close",
        "window_close", "tab_close", "discard_tab", "quit_browser",
    }


# ---------- outward actions: bound, and checked again right before the press ----------
# (app/safety/action_authorization; criteria docs/Xiaoyan_Browser_Target_Binding_P0_Criteria_20261130.md)
def _job_window_is_mine() -> bool:
    """This thread works in a job's own pinned window (browser.job_window). That path has
    its own account rule (social/visible_publisher) and is not changed by the P0 repair.
    Whether the press checks step aside is `_press_checks_step_aside()`."""
    with _LOCK:
        pinned = bool(_NORMAL_HANDLE.get("pinned"))
    return pinned and task_binding.pin_owner() == task_binding.task_key()


def _press_checks_step_aside() -> bool:
    """The P0b checks of outward presses step aside only for a job's own pinned window AND a
    path that carries its own account rule (`own_account_rule()`: the visible publisher, the
    read-only observation). A test runner or any other job pinning a window gets the checks,
    whatever thread pinned it (2026-12-04)."""
    return bool(_OWN_ACCOUNT_RULE.get()) and _job_window_is_mine()


def _attended() -> bool:
    """Is the owner there to have answered a question? Not in a run the scheduler started."""
    try:
        from app.runtime import proactive

        return not proactive.executing_routine()
    except Exception:  # noqa: BLE001 - not knowing is 「nobody is there」
        return False


def _controls_now() -> list[dict]:
    """The controls of the last page read, with what the fields hold."""
    from app.browser import page_element

    return [_with_toggle_state({"role": page_element.role_of(e), "name": page_element.name_of(e),
                                "value": e.get("value")}, e)
            for e in (_OBS.get("fused_elements") or []) if e.get("source") == "uia"]


def _with_toggle_state(control: dict, element: dict) -> dict:
    """A checkbox / radio button / switch keeps what the page read said of its state
    (True / False / None = not readable): part of what a publish authorization covers."""
    if "checked" in element:
        control["checked"] = element.get("checked")
    return control


def _controls_read_again(handle: str) -> list[dict] | None:
    """The page's controls read NOW (reading only); None when the page cannot be read."""
    try:
        from app.browser import windows_uia_bridge as bridge

        els = bridge.page_elements_for_window(str(handle), attempts=2, settle_s=0.2).get("elements") or []
    except Exception:  # noqa: BLE001
        return None
    if not els:
        return None
    return [_with_toggle_state({"role": str(e.get("role") or "").lower(), "name": str(e.get("name") or ""),
                                "value": e.get("value")}, e)
            for e in els]


def authorization_context(elements: list | None = None, text: str | None = None, *, handle: str = ""):
    """What an outward action of THIS task would act on now: its bound window (identity read
    again), the address the window shows, the page's controls and words. None when the task
    has no window. The window is None in it when it is no longer the task's window."""
    from app.safety import action_authorization as aa

    me = task_binding.task_key()
    bound = task_binding.get(me)
    if bound is None or bound.lost:
        return None
    hwnd = bound.identity.hwnd
    window = None
    if not handle or str(handle) == str(hwnd):
        window = window_identity.read(hwnd)
        if window is not None and bound.identity.complete and window != bound.identity:
            window = None
    if text is None:
        text = str((_read_page_uia(hwnd, {"max_chars": 20000}) or {}).get("text") or "")
    try:
        title = str(uia.verify_foreground(hwnd).get("window_title") or "")
    except Exception:  # noqa: BLE001
        title = ""
    if elements is None:
        elements = _controls_read_again(hwnd) or _controls_now()
    return aa.Context(task=me, window=window, url=_front_tab_address(hwnd), elements=list(elements),
                      text=text or "", inputs=bound.inputs, typed=bound.typed, title=title)


def _authorize_outward(handle: str, kinds: tuple, *, button: str = "", content: str = "",
                       elements: list | None = None, text: str | None = None, file_path: str = "") -> dict:
    """The check right before an outward press: {ok: True, authorization, task, kind} or
    {ok: False, reason, message}. Everything is read now; nothing is pressed here."""
    from app.safety import action_authorization as aa

    if _press_checks_step_aside():
        return {"ok": True, "job_window": True}
    try:
        from app.agent import cancellation

        me = task_binding.task_key()
        if cancellation.publish_revoked(me) or cancellation.is_cancelled(me):
            # 「先不要發」 / 「停」: whatever was agreed before is withdrawn.
            return {"ok": False, "reason": "authorization_revoked", "message": "你已經說先不要送出了，我沒有按。"}
    except Exception:  # noqa: BLE001
        pass
    if aa.PUBLISH in kinds:
        from app.safety import external_action_policy

        if external_action_policy.owner_forbade_publishing(task_binding.task_key()):
            # The owner's 「不要發布」 stands in this conversation until they say 「發布」;
            # an approval given since (「好」) does not lift it.
            return {"ok": False, "reason": "publish_held_by_owner",
                    "message": "你說過先不要發布，我沒有按發布。要發的時候直接跟我說「發布」。"}
    # What the page holds is read NOW, by the same reader the question used: a snapshot's
    # capped groups would not hold the same fields (their hash is part of the authorization).
    fresh = _controls_read_again(handle)
    ctx = authorization_context(fresh if fresh else elements, text, handle=handle)
    attended = _attended()
    last: dict | None = None
    for kind in kinds:
        v = aa.revalidate(ctx, kind, attended=attended, button=button, content=content, file_path=file_path)
        if v.get("ok"):
            v.update(kind=kind, task=ctx.task if ctx else "")
            return v
        if last is None or last.get("reason") == "not_authorized":
            last = v
    if last is None or last.get("reason") == "not_authorized":
        cause = _why_it_could_not_be_authorized(ctx, kinds[0] if kinds else "", attended=attended, button=button,
                                                content=content, file_path=file_path)
        if cause is not None:
            last = cause
    logger.warning("outward action not pressed: %s", (last or {}).get("reason"))
    return last or {"ok": False, "reason": "not_authorized", "message": "這個動作沒有可用的同意，我沒有按。"}


def _why_it_could_not_be_authorized(ctx, kind: str, *, attended: bool, button: str = "", content: str = "",
                                    file_path: str = "") -> dict | None:
    """The task has no authorization for this press. Asked of the page as it is NOW: could
    it be authorized at all? When it could not - another account on the page, no account to
    be seen, a window that cannot be verified, content nobody approved - THAT is the reason,
    every time it is tried; 「沒有同意」 is the reason only when asking would help (P0c T2:
    after 「wrong account」, a second try answered 「not authorized」). Reading only: nothing is
    granted, nothing is asked, nothing is pressed."""
    from app.safety import action_authorization as aa

    if kind not in (aa.PUBLISH, aa.PRESS, aa.UPLOAD):
        kind = aa.PRESS
    try:
        from app.agent import turn_context

        unclear = window_title_problem(attended=attended)
        if unclear and unclear.get("refuse"):
            return {"ok": False, "reason": window_choice.AMBIGUOUS, "message": str(unclear["refuse"])}
        d = aa.decide(ctx, kind, attended=attended, owner_text=turn_context.owner_text() or "",
                      button=button, content=content, file_path=file_path)
    except Exception:  # noqa: BLE001 - not knowable: the generic reason stands, nothing is pressed
        return None
    if d.get("state") == aa.REFUSE and d.get("reason") and d.get("reason") != "not_authorized":
        return {"ok": False, "reason": str(d["reason"]), "message": str(d.get("message") or "")}
    return None


def _spend(verdict: dict | None, content: str = "") -> None:
    if not verdict or not verdict.get("authorization"):
        return
    try:
        from app.safety import action_authorization as aa

        aa.spend(str(verdict.get("task") or ""), str(verdict["authorization"]), content=content,
                 kind=str(verdict.get("kind") or ""))
    except Exception:  # noqa: BLE001 - the press is done; a second one is still refused by the count
        pass


def _refusal(action: str, verdict: dict) -> dict:
    return {"success": False, "action": action, "executed": False, "verified": False,
            "active_backend": EXISTING_UIA, "authorization_refused": True,
            "error_type": str(verdict.get("reason") or "not_authorized"),
            "error_message": str(verdict.get("message") or "這個動作沒有得到同意，我沒有按。")}


def _target_label(payload: dict) -> str:
    """The name of what a click is for: a page ref, a candidate, or a looked-at target."""
    name = _name_of_target(payload)
    if name:
        return name
    cid = payload.get("candidate_id") or payload.get("target_ref") or payload.get("ref") or payload.get("target_id")
    if not cid:
        return ""
    cand = _CANDIDATES.get("by_id", {}).get(cid) or {}
    if cand.get("name") or cand.get("text"):
        return str(cand.get("name") or cand.get("text"))
    target = next((t for t in _OBS.get("targets", []) if t.get("id") == cid), None) or {}
    return str(target.get("label") or target.get("name") or "")


def _target_role(payload: dict) -> str:
    ref = str(payload.get("target_ref") or payload.get("ref") or payload.get("candidate_id") or "")
    if not ref:
        return ""
    hit = next((c for c in page_controls() if c.get("ref") == ref), None)
    if hit is None:
        hit = _CANDIDATES.get("by_id", {}).get(ref) or next(
            (t for t in _OBS.get("targets", []) if t.get("id") == ref), None) or {}
    return str(hit.get("role") or "")


def _on_account_platform(handle: str) -> str:
    from app.safety import action_authorization as aa

    platform = aa.platform_of(_front_tab_address(handle))
    return platform if aa.is_account_platform(platform) else ""


def outward_kind(handle: str, name: str, role: str = "") -> str:
    """Would pressing this control, in this task's window, do something that leaves the
    computer? "" | publish | act | like | send | unnamed (app/safety/outward_controls) -
    only on a platform with accounts. Reading only."""
    from app.safety import outward_controls as oc

    if _press_checks_step_aside():
        return ""
    typed = task_binding.has_unsent(task_binding.task_key()) or _text_waits_on_the_page()
    kind = oc.kind_of(name, role, typed=typed)
    if not kind:
        return ""
    return kind if _on_account_platform(handle) else ""


_HOLDS_TYPED_TEXT = ("edit", "textbox")


def _text_waits_on_the_page() -> bool:
    """A field of the page as it was last read holds text - not a search box, not the address
    bar. Whoever typed it and whenever: the 「this task typed」 mark lasts one request, and a
    comment typed in the last request (or pasted, or typed by the owner) was sent by a plain
    click on 「留言」 in the next (P0b addendum, B17). Reading only: the last read, no new one."""
    try:
        for e in _controls_now() or []:
            if str(e.get("role") or "").lower() not in _HOLDS_TYPED_TEXT or e.get("password"):
                continue
            if _NOT_A_MESSAGE_FIELD_RE.search(str(e.get("name") or "")):
                continue
            if str(e.get("value") or "").strip():
                return True
    except Exception:  # noqa: BLE001 - not readable: the task's own mark decides
        return False
    return False


def outward_kinds(kind: str, name: str) -> tuple:
    """Which authorizations may cover a press of this kind. A list of approved replies
    covers a control that sends what was typed - never a like it did not include, a delete,
    a follow or a payment."""
    from app.safety import action_authorization as aa
    from app.safety import outward_controls as oc

    if kind == oc.LIKE:
        return (aa.PRESS, aa.LIKE)
    if oc.may_send_a_reply(name, kind):
        return (aa.PRESS, aa.PUBLISH, aa.REPLY)
    return (aa.PRESS,)


def outward_kind_for_task(name: str, role: str = "") -> str:
    """`outward_kind` in the window this task works in ("" when it has none yet)."""
    bound = task_binding.get(task_binding.task_key())
    if bound is None or bound.lost:
        return ""
    return outward_kind(bound.identity.hwnd, name, role)


def _outward_press_verdict(handle: str, name: str, role: str = "", *, content: str = "") -> dict | None:
    """A control that publishes, sends, likes, follows or deletes on a platform with accounts,
    pressed by ANY means (a click, a chosen option, a key on the focused control): the same
    check as browser_commit_action. None when the control is not one."""
    from app.safety import action_authorization as aa
    from app.safety import outward_controls as oc

    kind = outward_kind(handle, name, role)
    if not kind:
        return None
    if not task_binding.mark_consequential(task_binding.task_key(), "press"):
        return {"ok": False, "reason": "browser_in_use_by_another_task",
                "message": "瀏覽器正被另一件有對外動作的工作使用，我沒有按。"}
    return _authorize_outward(handle, outward_kinds(kind, name), button=oc.label_of(name), content=content)


def _outward_click_verdict(handle: str, payload: dict) -> dict | None:
    return _outward_press_verdict(handle, _target_label(payload), _target_role(payload))


def _outward_choice_verdict(handle: str, payload: dict) -> dict | None:
    """Choosing 「立即分享」 or 「刪除貼文」 in a menu is pressing it."""
    label = str(payload.get("label") or payload.get("option") or payload.get("value") or "")
    return _outward_press_verdict(handle, label, "menuitem") if label.strip() else None


def outward_label_refusal(handle: str, name: str, role: str = "") -> bool:
    """For a caller with no way to ask the owner (the local action loop): True when this
    control must not be pressed by it."""
    try:
        return bool(outward_kind(handle, name, role))
    except Exception:  # noqa: BLE001 - not knowing is not pressing
        return True


_NOT_A_MESSAGE_FIELD_RE = re.compile(r"搜尋|搜索|查詢|網址|位址|search|address|url", re.I)
_PRESSED_BY_KEY = ("button", "link", "menuitem", "splitbutton", "tab", "listitem", "checkbox", "radiobutton")
_FIELD_ROLES_THAT_SEND = ("edit", "textbox", "document", "combobox")


def key_would_send(handle: str = "", key: str = "enter") -> dict | None:
    """Would this key, pressed now in the task's window, send or press something outward on
    a platform with accounts? {button, role, name, value} or None. Reading only.

      - any combination with Enter except Shift+Enter alone (Ctrl+Enter submits a post, a
        comment, a mail): yes, whatever has the focus;
      - Enter or Space on a focused button / link / menu item: as a click on that control;
      - Enter in a field that holds something and is not a search box or the address bar:
        it may send what the field holds (in a post's own composer it is a new line - then
        Shift+Enter is the key).
    """
    from app.desktop.drivers import keyboard as _kb

    combo = _kb.parse_combo(str(key or ""))
    if combo is None or combo.key not in ("enter", "space") or _press_checks_step_aside():
        return None
    mods = set(combo.modifiers)
    if combo.key == "enter" and mods == {"shift"}:
        return None
    bound = task_binding.get(task_binding.task_key())
    hwnd = str(handle or (bound.identity.hwnd if bound else "") or "")
    if not hwnd:
        return None
    try:
        from app.browser import windows_uia_bridge as bridge

        if not _on_account_platform(hwnd):
            return None
        f = bridge.focused_value(hwnd)
    except Exception:  # noqa: BLE001 - not readable: said as that by the caller's own check
        return None
    role, name = str(f.get("role") or "").lower(), str(f.get("name") or "")
    value = str(f.get("value") or "")
    if combo.key == "enter" and mods & {"ctrl", "alt", "win"}:
        return {"button": combo.text, "role": role, "name": name, "value": value}
    if not f.get("available"):
        # What has the keyboard cannot be read. After this task typed something, Enter may
        # be what sends it: not knowing is not pressing.
        if combo.key == "enter" and task_binding.has_unsent(task_binding.task_key()):
            return {"button": "Enter", "role": "", "name": "", "value": ""}
        return None
    if role in _PRESSED_BY_KEY:
        kind = outward_kind(hwnd, name, role)
        return {"button": name, "role": role, "name": name, "value": "", "as_click": True} if kind else None
    if combo.key != "enter" or role not in _FIELD_ROLES_THAT_SEND:
        return None
    if not value.strip() or _NOT_A_MESSAGE_FIELD_RE.search(name) or f.get("password"):
        return None
    return {"button": "Enter", "role": role, "name": name, "value": value}


def enter_would_send(handle: str = "", key: str = "enter") -> dict | None:
    return key_would_send(handle, key)


def _dialog_owner(handle: str) -> str:
    """The window a dialog belongs to ("" when the system does not say) - the same reading
    the browser guard checks a fill against (browser_desktop_guard._dialog_owner_root)."""
    from app.safety import browser_desktop_guard

    return browser_desktop_guard._dialog_owner_root(handle)


def _dialog_is_of(dialog: dict, owner_handle: str) -> bool:
    """The file dialog belongs to THIS browser window: the system names that very window as
    its owner. Any program's 「開啟」 dialog was taken, and the file handed to it (P0 audit,
    2026-11-30). Judged by the owner, not by the process that shows it (2026-12-02): a
    browser's dialog may be shown by a process the browser started or by Windows' picker
    host, and a dialog whose owner the system does not name is no window's."""
    mine = window_identity.read(owner_handle)
    if mine is None or not mine.pid or not owner_handle:
        return False
    owner = _dialog_owner(str(dialog.get("window_handle") or dialog.get("handle") or ""))
    return bool(owner) and owner == str(owner_handle)


# ---------- existing_uia backend ----------
# Calls that send something to the task's window: each one is counted, and a press that was
# authorized for the page as the owner saw it is void after any of them.
def _work_handle() -> str:
    """The handle of the browser window 小言 works in ("" when none)."""
    w = _window_we_work_in()
    if isinstance(w, dict):
        return str(w.get("window_handle") or "")
    return str(w or "")


# Which social platform each work window was last seen on: an address bar that cannot be
# read right before an action does not turn the check off.
_PLATFORM_OF_WINDOW: dict[str, str] = {}


def _note_platform_of_window(url: str) -> None:
    from app.social import account_guard, pacing

    handle = _work_handle()
    if not handle or not url:
        return
    platform = account_guard.platform_of_host(pacing.host_of(url))
    if platform:
        _PLATFORM_OF_WINDOW[handle] = platform
    else:
        _PLATFORM_OF_WINDOW.pop(handle, None)


def _fresh_page(handle: str) -> dict:
    """The page as it is NOW (accessibility only: no picture, no model)."""
    from app.browser import windows_uia_bridge as bridge

    return bridge.page_elements_for_window(str(handle), attempts=2, settle_s=0.15)


def _recheck_before_acting(action: str) -> Optional[dict]:
    """Right before an action that changes a social platform's page (a click, an Invoke, a key,
    a fill, a submit): read the page again and run the Phase 0 checks on what it shows NOW
    (2026-12-07). A verification or an account warning pauses the platform and refuses; a
    page that cannot be read is refused too - acting blind is how a planned click lands on a
    challenge that appeared after the last read. Other sites are not read again (their
    challenge pages are still held by the last read)."""
    from app.browser import account_challenge
    from app.social import account_guard, pacing

    handle = _work_handle()
    address = current_address()
    platform = account_guard.platform_of_host(pacing.host_of(address)) if address else ""
    if not platform:
        platform = _PLATFORM_OF_WINDOW.get(handle, "") if not address else ""
    if not platform or not handle:
        return None
    try:
        read = _fresh_page(handle) or {}
    except Exception:  # noqa: BLE001 - unreadable is refused below
        read = {}
    elements = [e for e in (read.get("elements") or []) if isinstance(e, dict)]
    if not elements:
        return {"success": False, "executed": False, "error_type": "page_unreadable_before_action",
                "error_message": (f"{account_guard.name_of(platform)} 的頁面在動手前讀不到，為了不在看不見的頁面上"
                                  "按下去（它可能剛變成驗證頁），這一步沒有做。")}
    verdict = account_challenge.detect(url=address, elements=elements)
    account_challenge.note_page(handle, verdict, address)
    if verdict.get("challenge"):
        account_guard.pause(platform, "帳號安全驗證", str(verdict.get("evidence") or ""),
                            kind=account_guard.SECURITY_CHALLENGE)
        return {**account_challenge.refusal(verdict), "rechecked_before_action": True}
    warning = account_guard.warning_in(" ".join(str(e.get("name") or "") for e in elements))
    if warning:
        account_guard.pause(platform, "平台顯示帳號警告", warning)
        return {**account_guard.refusal(platform), "rechecked_before_action": True}
    return None


# Everything that acts ON a page: refused while the window shows a security challenge, and
# on a platform that is paused - one list for both (app/browser/account_challenge).
from app.browser.account_challenge import ACTS_ON_THE_PAGE as _ACTS_ON_THE_PAGE  # noqa: E402

_INPUT_ACTIONS = frozenset({"act_by_ref", "click_visual_target", "type", "press_key", "select_option",
                            "set_field", "open_url", "open_url_new_tab", "switch_tab", "scroll",
                            "upload_file", "upload_image"})


_NAVIGATES_ONLY = frozenset({"open_url", "open_url_new_tab", "switch_tab", "scroll"})


def _note_task_input(task: str, action: str, payload: dict) -> None:
    typed = None
    if action == "type" or (action == "act_by_ref" and payload.get("text") is not None):
        typed = str(payload.get("text") or "")
        if action == "act_by_ref" and _NOT_A_MESSAGE_FIELD_RE.search(_name_of_target(payload)):
            typed = None                            # a search box: nothing typed there waits to be sent
    if action in ("open_url", "open_url_new_tab"):
        task_binding.clear_unsent(task)             # another page: nothing typed waits there
    try:
        from app.safety import action_authorization

        action_authorization.on_input(task, task_binding.note_input(
            task, typed=typed, editing=action not in _NAVIGATES_ONLY))
    except Exception:  # noqa: BLE001 - bookkeeping; the press's own check reads the count again
        pass


def _window_we_work_in() -> dict | None:
    """The browser window 小言 is already working in, while it is still open.

    With several Chrome windows open, re-picking 「the first browser window」 before
    every action read a different window than the one the page was just opened in:
    YouTube Studio was opened in one window and the next step read 「人民幣轉台幣」 in
    another, found no upload button and stopped. A window stays ours until it closes.

    「Ours」 is the calling TASK's: the window it bound (P0d W1, W6). One 「window in use」 for
    the whole program handed a new task whatever window the last one had left open - the
    owner looked at one window while the question and the press were about another (P0c
    K25). Only a job's own pinned window is still kept for the program (browser.job_window)."""
    with _LOCK:
        handle, pinned = _NORMAL_HANDLE.get("handle"), bool(_NORMAL_HANDLE.get("pinned"))
    if pinned:
        return _browser_window_alive(handle)
    bound = task_binding.get(task_binding.task_key())
    if bound is None or bound.lost:
        return None
    return _browser_window_alive(bound.identity.hwnd)


def _browser_window_alive(handle) -> dict | None:
    """This handle, while it is still a normal browser's own window."""
    if not handle:
        return None
    try:
        from app.browser import system_browser_discovery as disc
        from app.desktop.drivers import windows_uia as win_driver

        for w in win_driver.list_windows(max_windows=120):
            if str(w.get("window_handle")) != str(handle):
                continue
            proc = str(w.get("process_name") or "").lower()
            normal = any(str(spec.get("process") or "").lower() == proc
                         for spec in disc._BROWSERS.values())
            if normal and not disc._is_test_window(w):
                return {"window_handle": str(handle), "browser": proc.replace(".exe", ""),
                        "window_title": w.get("title", "")}
            return None
    except Exception:  # noqa: BLE001 - not knowing is re-picking, never a crash
        return None
    return None


def work_in_window(handle: str, *, pinned: bool = False) -> None:
    """Make this browser window the one 小言 works in (a window opened for a job).

    `pinned`: a job's own window. While pinned, a window that has gone away is NOT
    replaced by another browser window - those are the owner's, and the job's next click
    or typing would land in them (M9-B: the job window closed in the middle of a post)."""
    from app.runtime import input_gate

    # A late step of a stopped live session must not make its window the one worked in.
    input_gate.check_read("set_window_in_use")
    me = task_binding.task_key()
    if task_binding.blocked_by(me):
        # Another task is doing something consequential in its own window: this one does
        # not become 「the window in use」 under it (its calls are refused until then).
        logger.warning("browser window %s not set in use: the browser is held by another task", handle)
        return
    if pinned:
        with _LOCK:
            _NORMAL_HANDLE["handle"] = str(handle)
            _NORMAL_HANDLE["pinned"] = True
        # The job's own window belongs to the thread that opened it: nobody else's call
        # goes into it while it is pinned.
        task_binding.pin(me, str(handle))
    else:
        # An explicit target for THIS task only (P0d W2 a): no other task works in it
        # because this one was given it.
        task_binding.bind(me, window_identity.read(handle) or window_identity.WindowIdentity(str(handle)))
    logger.info("browser window in use: %s (set for a job%s)", handle, ", pinned" if pinned else "")


def unpin_window(handle: str) -> None:
    """Free the window 小言 works in. A live session never calls this: with the job window
    gone, an unpinned runtime picks the owner's browser window."""
    with _LOCK:
        if str(_NORMAL_HANDLE.get("handle") or "") == str(handle):
            _NORMAL_HANDLE["pinned"] = False
    task_binding.unpin(str(handle))


def _bound_window_lost(me: str, bound) -> tuple[dict | None, dict | None]:
    """(the failure when this task's bound window no longer counts, what is known of the
    window when it does). A task that edited the page, typed something not yet sent, does
    something consequential or holds an authorization STAYS lost for the request: no other
    window, no new browser, no authorization carried over (P0c T3). A task that only read
    and navigated is unbound after the failure was said, as before."""
    why = bound.lost
    alive = None
    if not why:
        alive = _browser_window_alive(bound.identity.hwnd)
        if not alive:
            why = "window_gone"
        elif bound.identity.complete:
            ok, why = window_identity.verify(bound.identity)
            why = "" if ok else why
    if not why:
        return None, alive
    consequential = bool(bound.consequential) or task_binding.is_consequential(me)
    held = False
    try:
        from app.safety import action_authorization as aa

        held = aa.holds_anything(me)
    except Exception:  # noqa: BLE001 - not knowable: treated as held (the stricter side)
        held = True
    stays = consequential or held or task_binding.at_stake(me)
    logger.warning("browser window of task %s lost (%s); consequential=%s stays_lost=%s - not switching silently",
                   me, why, consequential, stays)
    task_binding.note_lost(me)
    if stays:
        task_binding.mark_lost(me, why)
        try:
            from app.safety import action_authorization as aa

            aa.void_for_lost_window(me)
        except Exception:  # noqa: BLE001 - each authorization is bound to its window anyway
            pass
        _withdraw_waiting_confirmation(me)
        what = "這件事有對外的動作" if consequential else "這件事已經在那個視窗裡動過內容"
        return {"ok": False, "reason": "bound_window_lost", "why": why, "consequential": consequential,
                "stays_lost": True,
                "error_message": f"{window_identity.why(why)}。{what}，我不會改到別的瀏覽器視窗繼續做，"
                                 "也不會自己再開一個瀏覽器；請重新交代一次。"}, None
    task_binding.unbind(me)
    return {"ok": False, "reason": "bound_window_lost", "why": why, "consequential": False,
            "error_message": f"{window_identity.why(why)}。我沒有自己換到別的視窗；"
                             "下一步會改在另一個已經開著的瀏覽器視窗進行，請先重新讀取頁面。"}, None


def _withdraw_waiting_confirmation(task: str) -> None:
    """The window this task asked about no longer counts: the confirmation that waits for
    the owner's yes is cancelled, so no later 「好」 has anything to agree to (P0d L3.2)."""
    try:
        from app.agent import confirmation

        pending = confirmation.by_conversation(task)
        if pending is not None and any((c or {}).get("authorization") or (c or {}).get("reply_window")
                                       for c in (pending.pending_calls or [])):
            confirmation.cancel(pending.token_hash)
            logger.warning("the confirmation waiting in task %s was withdrawn: its browser window is lost", task)
    except Exception:  # noqa: BLE001 - the answer is checked against the window again anyway
        pass


def why_window_no_longer_counts(window) -> str:
    """The window a question was about, read again NOW: "" when it is still that window -
    there, a browser's own main window, the same process, creation time and executable.
    Otherwise why not. Reading only (P0d L2)."""
    try:
        if window is None or not window.complete:
            return "identity_unknowable"
        ok, why = window_identity.verify(window)
        if not ok:
            return why or "window_gone"
        return "" if _browser_window_alive(window.hwnd) else "window_gone"
    except Exception:  # noqa: BLE001 - not verifiable is not verified
        return "identity_unknowable"


def leave_task_with_its_lost_window(task: str, window, why: str) -> str:
    """A confirmation of this task was for a window that no longer counts: the confirmation
    is void and the task stays with that lost window for the request - no other window, no
    new browser, nothing carried over (P0d L2.1; P0c T3.1, T3.6). Returns the words for the
    owner."""
    if task_binding.get(task) is None and window is not None:
        task_binding.bind(task, window)
    task_binding.mark_consequential(task, "outward")
    task_binding.mark_lost(task, why)
    task_binding.note_lost(task)
    try:
        from app.safety import action_authorization as aa

        aa.void_for_lost_window(task)
    except Exception:  # noqa: BLE001 - nothing was granted for it either way
        pass
    logger.warning("the confirmation of task %s is void: its browser window is lost (%s)", task, why)
    return (f"{window_identity.why(why)}。你同意的是那個視窗裡的動作，所以這次的同意作廢，"
            "我沒有做、也不會改到別的瀏覽器視窗去做；請重新交代一次。")


def _choose_window_for_new_task(me: str) -> dict:
    """The window a task with none yet works in, from what is on the screen NOW (P0d W2),
    and only one that is on the desktop (P0e): {"window": {...}} | {"window": None} (no
    browser window open at all) | {"refused": {...}}."""
    pick = window_choice.decide()
    if pick["window"] is None and pick["how"] != "none":
        # Browser windows are open and none is given to this task: several and none clearly
        # in front, or none of them on the desktop, or one that could not be read - or the
        # windows could not be listed at all (P0e). Nothing is restored, brought forward or
        # launched instead.
        logger.warning("task %s: no browser window chosen (%s) - %s open, %s on the desktop, set aside %s",
                       me, pick["how"], pick["count"], pick["on_desktop"], pick["set_aside"])
        return {"refused": {"ok": False, "reason": window_choice.reason_for(pick["how"]), "count": pick["count"],
                            "on_desktop": pick["on_desktop"], "set_aside": dict(pick["set_aside"]),
                            "do_not_switch_tools": True,
                            "error_message": window_choice.no_choice_message(pick)}}
    if pick["window"] is not None:
        from app.safety import browser_desktop_guard

        if browser_desktop_guard.brought_forward_by_desktop(pick["window"].get("window_handle"), me):
            # 小言 itself brought it forward with a desktop tool after the browser tools
            # could not use it: that is not the owner putting it in front (P0f F5).
            logger.warning("task %s: browser window %s not chosen - a desktop command brought it forward "
                           "in this request", me, pick["window"].get("window_handle"))
            return {"refused": {"ok": False, "reason": FRONTED_BY_DESKTOP, "count": pick["count"],
                                "do_not_switch_tools": True,
                                "error_message": "這個瀏覽器視窗是小言自己用桌面工具叫到前面的，不是你選的，"
                                                 "所以這次沒有用它，也沒有動任何視窗。請你自己把要用的瀏覽器視窗"
                                                 "點到最前面，再跟我說一次。"}}
        logger.info("browser window of task %s: %s (%s; %s open, %s on the desktop, set aside %s)", me,
                    pick["window"].get("window_handle"), pick["how"], pick["count"], pick["on_desktop"],
                    pick["set_aside"])
    else:
        logger.info("task %s: no browser window is open (none listed)", me)
    return {"window": pick["window"]}


def why_no_window(reason: str) -> str:
    """The owner's words for a task that got no browser window, when a caller kept only the
    reason (the web preflight): what is on the screen is read again and said as it is.
    "" for a reason that is not about choosing a window."""
    if reason not in window_choice.NO_CHOICE:
        return ""
    pick = window_choice.decide()
    if pick["window"] is not None or pick["how"] == "none":
        return ("剛才沒辦法確定要用哪一個瀏覽器視窗，所以沒有打開任何頁面。"
                "請把要用的瀏覽器視窗點到最前面，再跟我說一次。")
    return window_choice.no_choice_message(pick)


def window_title_problem(*, attended: bool) -> dict | None:
    """Before a question about an outward action: can the owner tell WHICH window it is
    about? None | {"note": ...} | {"refuse": ...} (window_choice.title_problem, P0d W4.2).
    Only in the owner's own browser, for a task that works in a window of its own."""
    with _LOCK:
        pinned = bool(_NORMAL_HANDLE.get("pinned"))
    if pinned or not works_in_the_owners_browser():
        return None
    bound = task_binding.get(task_binding.task_key())
    if bound is None or bound.lost:
        return None
    return window_choice.title_problem(bound.identity.hwnd, attended=attended)


def bound_window_problem() -> dict | None:
    """Before a question about an outward action is made: is the window this task works in
    still the one it bound? The failure when it is not (and the task is then treated as
    `_ensure_normal_window` treats it); None when it is, or when the task has no window."""
    with _LOCK:
        pinned = bool(_NORMAL_HANDLE.get("pinned"))
    if pinned:
        return None
    me = task_binding.task_key()
    bound = task_binding.get(me)
    if bound is None:
        return None
    return _bound_window_lost(me, bound)[0]


def works_in_the_owners_browser() -> bool:
    """The runtime in use is the owner's own browser (the default), not the test browser."""
    return _backend(runtime_mode()) == EXISTING_UIA


def _ensure_normal_window() -> dict:
    """Find the user's open normal browser; if none open, launch the installed
    default browser (NOT bundled). Returns {ok, handle, reason}."""
    kept = _window_we_work_in()
    with _LOCK:
        pinned = bool(_NORMAL_HANDLE.get("pinned"))
    if pinned and not kept:
        return {"ok": False, "reason": "job_window_closed",
                "error_message": "小言自己開的瀏覽器視窗已經關掉了；不會改用你的其他視窗"}
    me = task_binding.task_key()
    task_binding.touch(me)          # in use: a thread task's binding lapses only when idle (P0d W7.2)
    if task_binding.blocked_by(me):
        # Whoever asks (a tool call, a fixed route, a helper that picks its own window):
        # while another task does something consequential, nobody else gets the browser.
        return {"ok": False, "reason": "browser_in_use_by_another_task",
                "error_message": "瀏覽器正被另一件有對外動作的工作使用，等它做完我再做這一步。"}
    from app.browser import work_window

    bound = None if pinned else task_binding.get(me)
    if bound is not None:
        # This task already works in one window: that one, or nothing. A window that went
        # away was replaced by 「the first browser window」 without a word, and the rest of
        # the task - an authorized post included - went on there (P0 audit, 2026-11-30).
        lost, alive = _bound_window_lost(me, bound)
        if lost is not None:
            return lost
        # The task's own work window: before every action the task must not have been
        # stopped and the selected tab must still be one this task opened there.
        changed = work_window.problem_now(me, bound.identity.hwnd)
        if changed:
            return {"ok": False, "reason": changed, "why": changed,
                    "error_message": ("工作已經停下來了，我沒有再動瀏覽器。" if changed == "task_stopped" else
                                      "我自己開的那個瀏覽器視窗，現在選中的分頁不是我開的，我先停下來，不會切換或改用別的分頁。")}
        win = {"window_handle": bound.identity.hwnd, "browser": (alive or {}).get("browser")}
    elif pinned:
        win = kept
    elif work_window.lost(me):
        # This request had a work window of its own and lost it: it stops here (2026-12-04).
        return dict(_WORK_WINDOW_LOST)
    else:
        # A task with no window yet: chosen from what is open NOW, never the window some
        # other task left behind and never 「the first one」 (P0d W1, W2). Each choice is
        # logged with how it was made (2026-11-14: the log could not say why a song opened
        # in another window than the first).
        chosen = _choose_window_for_new_task(me)
        if chosen.get("refused"):
            return chosen["refused"]
        win = chosen.get("window")
        if win and win.get("window_handle"):
            task_binding.bind(me, window_identity.read(win["window_handle"])
                              or window_identity.WindowIdentity(str(win["window_handle"])))
    if win and win.get("window_handle"):
        maximized = _maximize_normal_window(win["window_handle"])
        return {"ok": True, "handle": win["window_handle"], "browser": win.get("browser"),
                "maximized": bool(maximized.get("maximized")),
                "window_bounds": maximized.get("bounds") or {}}
    if task_binding.lost_before(me):
        # This task had a window in this request and lost it. Starting a browser by itself
        # now would open the owner's default profile in the middle of a job whose page is
        # gone (P0c T3.6: the held-out run stopped two such launches).
        return {"ok": False, "reason": "bound_window_lost", "why": "window_gone", "consequential": False,
                "error_message": "原本的瀏覽器視窗已經不在了，也沒有別的瀏覽器視窗開著。"
                                 "我不會自己再開一個瀏覽器；請重新交代一次。"}
    if window_kept_as_is():
        # Looking at the owner's own tab: with no browser window there is nothing to look at.
        return {"ok": False, "reason": "no_normal_browser_available",
                "error_message": "現在沒有開著的瀏覽器視窗；我不會自己開瀏覽器。"}
    # none open → launch the installed default browser
    try:
        from app.browser import system_browser_discovery as disc

        d = disc.discover_all()
        inst = next((b for b in d.get("installed", [])
                     if b["browser"] == d.get("default_browser")), None) \
            or (d.get("installed") or [None])[0]
        if inst and inst.get("executable_path"):
            subprocess.Popen([inst["executable_path"]], close_fds=True)
            for _ in range(10):
                time.sleep(0.3)
                # The browser this task just started: with none open before, the one there now.
                started = window_choice.decide()
                win = started.get("window")
                if win and win.get("window_handle"):
                    logger.info("browser window of task %s: %s (started by this task; %s; %s open, %s on the "
                                "desktop, set aside %s)", me, win.get("window_handle"), started["how"],
                                started["count"], started["on_desktop"], started["set_aside"])
                    task_binding.bind(me, window_identity.read(win["window_handle"])
                                      or window_identity.WindowIdentity(str(win["window_handle"])))
                    maximized = _maximize_normal_window(win["window_handle"])
                    return {"ok": True, "handle": win["window_handle"], "launched": True,
                            "maximized": bool(maximized.get("maximized")),
                            "window_bounds": maximized.get("bounds") or {}}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"launch_failed:{type(e).__name__}"}
    return {"ok": False, "reason": "no_normal_browser_available"}


def _cdp_available() -> bool:
    from app.browser import user_profile_connector as upc

    return bool(upc.detect_cdp_endpoint())


def _active_task_id() -> str:
    """The task currently driving the agent, used to bind task tabs (§六)."""
    try:
        from app.runtime import lifecycle

        return lifecycle.current_task() or ""
    except Exception:  # noqa: BLE001
        return ""


def _err(action: str, error_type: str, msg: str, **extra) -> dict:
    return {"success": False, "action": action, "error_type": error_type,
            "error_message": msg, **extra}


# Per-task visual observation cache + rejected targets (§三/§九).
# S4: the observation state is now an explicit single-source type (ObservationState) —
# still a module singleton (cross-execute() persistence preserved), still a dict
# subclass so all .get/[]/.update/setitem access + test seams are unchanged.
_OBS = ObservationState()
# The last page read the model actually saw (snapshot / observe / candidates).
_SEEN: dict = {"revision": None}
_MODEL_FACING_READS = frozenset({"snapshot", "observe_visual", "find_candidates", "find_primary_commit_action"})


def _ref_revision(ref) -> int | None:
    """The read a page ref says it belongs to (page:0:70#12 -> 12), else None."""
    text = str(ref or "")
    if text.startswith("page:") and "#" in text:
        return _as_int(text.rsplit("#", 1)[1])
    return None


def _base_ref(ref) -> str:
    """A page ref without the read it belongs to (page:0:70#12 -> page:0:70)."""
    return str(ref or "").split("#", 1)[0]


def _revision_of(payload: dict):
    """The revision a click / fill refers to: the read its ref says it belongs to; else
    the one it names; else the one the model last saw. Refs are positions in a page read
    (page:0:70), so an old ref against a newer read hits whatever now sits at that
    position - which is why a page ref now carries its read (page:0:70#12)."""
    own = _ref_revision(payload.get("target_ref") or payload.get("ref"))
    if own is not None:
        return own
    rev = payload.get("revision")
    return rev if rev is not None else _SEEN.get("revision")


_READS_KEPT = 6
_ACTS_ON_A_READ_CONTROL = frozenset({"act_by_ref", "select_option", "get_options", "set_field"})


def _as_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _whose_turn() -> str:
    try:
        from app.agent import cancellation

        return str(cancellation.active() or "")
    except Exception:  # noqa: BLE001
        return ""


def model_saw_latest_read(whose: str | None = None) -> None:
    """A new model round begins: the page sent back with the last action's result is now
    the read the model saw - for the turn whose action it was. Another conversation's
    round (a routine, a second chat) starting between two calls of this one must not make
    it so: the second call's ref would be read against a page its model never saw."""
    pending = _SEEN.get("pending")
    if pending is None:
        return
    if whose is not None and str(_SEEN.get("pending_by") or "") != str(whose):
        return
    _SEEN["revision"], _SEEN["pending"] = pending, None


def _current_identities() -> dict:
    """{ref: Identity} of the UIA controls in the current read."""
    from app.browser import page_element

    return {e.get("ref"): page_element.identity(e)
            for e in (_OBS.get("fused_elements") or []) if e.get("source") == "uia" and e.get("ref")}


def _read_was_complete(revision) -> bool:
    key = _as_int(revision)
    return bool(key is not None and (_SEEN.get("complete") or {}).get(key))


def _same_page_as_then(then: dict, then_complete: bool = True) -> bool:
    """Is the current read the page of an earlier read, control for control (same refs,
    kinds, names, AutomationIds, RuntimeIds and places)? Both reads must be complete: a read
    that stopped at its cap says nothing about the rest of the page.

    This compared kind and place only - names were read from a key the fused elements do
    not have - so a 「儲存」 replaced in the same spot by a 「刪除」 was 「the same page」
    (UIA completeness audit, 2026-11-28)."""
    from app.browser import page_element

    if not then or not then_complete or not _OBS.get("read_complete"):
        return False
    then_b = {_base_ref(r): v for r, v in then.items()}
    now_b = {_base_ref(r): v for r, v in _current_identities().items()}
    if set(then_b) != set(now_b):
        return False
    return all(page_element.same_in_place(was, now_b[ref]) for ref, was in then_b.items())


def _carry_ref_forward(payload: dict) -> dict:
    """A ref of an EARLIER read, named now that the page has been read again: pointed at
    the same control in the current read - when it is PROVEN to be the same control.

    Proven means: the control at the new ref has the same RuntimeId (the browser's own
    number for that node) and the same kind, name and AutomationId - wherever it moved to.
    Without RuntimeIds, only a page that is the same control for control in two complete
    reads keeps the ref, and only for a control with a name or an AutomationId.
    Never by place or kind alone: what cannot be proven keeps the old revision, and the
    action is refused as stale (`_ref_still_means`)."""
    from app.browser import page_element

    key = "target_ref" if payload.get("target_ref") else "ref"
    ref = str(payload.get(key) or "")
    if not ref.startswith("page:"):
        return payload
    try:
        named, current = int(_revision_of(payload)), int(_OBS.get("revision", -1))
    except (TypeError, ValueError):
        return payload
    if named == current:
        return payload
    then = (_SEEN.get("controls") or {}).get(named) or {}
    was = then.get(ref)
    if was is None:
        return payload
    if was.runtime_id:
        now_all = _current_identities()
        hits = [r for r, now in now_all.items() if now.runtime_id == was.runtime_id]
        if len(hits) == 1 and page_element.same_control(was, now_all[hits[0]]):
            return {**payload, key: hits[0], "revision": current}
        return payload
    if (was.name or was.automation_id) and _same_page_as_then(then, _read_was_complete(named)):
        now_ref = next((r for r in _current_identities() if _base_ref(r) == _base_ref(ref)), ref)
        return {**payload, key: now_ref, "revision": current}
    return payload


def _remember_read(revision) -> None:
    """What each ref meant in a read the model was shown: {ref: Identity}, and whether
    that read was complete."""
    key = _as_int(revision)
    if key is None:
        return
    from app.runtime import input_gate

    input_gate.check_read("store_read")             # never after a live session stopped
    reads = _SEEN.setdefault("controls", {})
    reads[key] = _current_identities()
    complete = _SEEN.setdefault("complete", {})
    complete[key] = bool(_OBS.get("read_complete"))
    for old in sorted(reads)[:-_READS_KEPT]:
        reads.pop(old, None)
        complete.pop(old, None)


def _ref_still_means(revision, ref: str) -> bool:
    """May a ref from the read named `revision` be acted on now?

    Yes when that read is the current one (the press itself still finds the control again,
    windows_uia_bridge.invoke_page_element). For an older read: only when the control now
    at that ref is PROVEN to be the one that was there - the same RuntimeId, kind, name and
    AutomationId; or, without RuntimeIds, the same page control for control in two complete
    reads and a control with a name or AutomationId.

    The row below a deleted row moves into its place with the same kind, name and spot; a
    「刪除」 put where a 「儲存」 was has the same kind and spot. Neither is the same control,
    and neither is accepted here (UIA completeness audit, 2026-11-28)."""
    from app.browser import page_element

    try:
        named, current = int(revision), int(_OBS.get("revision", -1))
    except (TypeError, ValueError):
        return False
    if named == current:
        return True
    then = (_SEEN.get("controls") or {}).get(named) or {}
    was = then.get(ref)
    now = _current_identities().get(ref)
    if now is None:
        now = next((v for r, v in _current_identities().items() if _base_ref(r) == _base_ref(ref)), None)
    if was is None or now is None:
        return False
    if was.runtime_id or now.runtime_id:
        return page_element.same_control(was, now)
    return bool((was.name or was.automation_id)
                and _same_page_as_then(then, _read_was_complete(named)))


def page_controls() -> list[dict]:
    """Every control of the last page read in the owner's browser - the whole read, not
    the capped groups the model is shown - as {ref, role, name, automation_id, runtime_id,
    bounds, value?, enabled?}, top to bottom. browser_steps finds a step named by its control's name here.
    Whether that read was all of what is on screen: `page_read_complete()`."""
    from app.browser import page_element

    out = [{"ref": e.get("ref"), "role": page_element.role_of(e), "name": page_element.name_of(e),
            "automation_id": page_element.automation_id_of(e),
            "runtime_id": page_element.runtime_id_of(e), "bounds": e.get("bounds"),
            # What a field holds and whether a control can be pressed, when the read has them
            # (a field that asks for a code or a password never carries what it holds).
            **({"value": e["value"]} if isinstance(e.get("value"), str) else {}),
            **({"enabled": bool(e["enabled"])} if "enabled" in e else {}),
            **({"heading_level": e["heading_level"]} if e.get("heading_level") else {})}
           for e in (_OBS.get("fused_elements") or []) if e.get("source") == "uia" and e.get("ref")]

    def _pos(e):
        b = e.get("bounds")
        return (b[1], b[0]) if isinstance(b, (list, tuple)) and len(b) >= 2 else (0, 0)

    return sorted(out, key=_pos)


def page_read_complete() -> bool:
    """Was the last page read in the owner's browser all of what is on screen?"""
    return bool(_OBS.get("read_complete"))


def page_census(name: str | None = None) -> dict:
    """The whole page counted now - no cap, on screen or not, every document - in the
    window 小言 works in (windows_uia_bridge.page_census). Reading only."""
    from app.browser import windows_uia_bridge as bridge

    handle = (_window_we_work_in() or {}).get("window_handle") or ""
    if not handle:
        return {"available": False, "complete": False, "controls": [], "reason": "no_window"}
    return bridge.page_census(str(handle), name=name)


def page_headings() -> dict:
    """Every heading of the page in the window 小言 works in - on screen or not
    (windows_uia_bridge.page_headings). Reading only."""
    from app.browser import windows_uia_bridge as bridge

    handle = (_window_we_work_in() or {}).get("window_handle") or ""
    if not handle:
        return {"available": False, "complete": False, "headings": [], "reason": "no_window"}
    return bridge.page_headings(str(handle))


def _name_of_target(payload: dict) -> str:
    """The name of the control a click is for, from the last page read ("" when unknown):
    the rate limits count a press of a like button against the like allowance."""
    ref = str(payload.get("target_ref") or payload.get("ref") or "")
    if not ref:
        return ""
    return next((c.get("name") or "" for c in page_controls() if c.get("ref") == ref), "")


def current_address() -> str:
    """What the address bar of the window 小言 works in shows ("" when unreadable)."""
    try:
        from app.browser import windows_uia_bridge as bridge

        handle = (_window_we_work_in() or {}).get("window_handle") or ""
        return str(bridge.address_bar_url(handle).get("url") or "") if handle else ""
    except Exception:  # noqa: BLE001 - unreadable is simply unknown
        return ""


_REJECTED: dict[str, set] = {}


def forget_rejected(task_id: str) -> None:
    """Targets rejected in an earlier request are not this request's: their ids are
    screen positions and name different things on a different page."""
    _REJECTED.pop(task_id or "_", None)
    _REJECTED.pop("_", None)
# Real accessibility candidate_pool (low-resource local-first loop): the model gets
# candidate_ids; the clickable screen point stays here so clicks resolve by bounds.
_CANDIDATES: dict[str, Any] = {"revision": 0, "by_id": {}, "ranked": [],
                               "confidence": 0.0, "needs_clarification": True,
                               "query": "", "source": ""}


def _vision_observe(goal: str = "") -> dict:
    """Screenshot ONLY the target browser window (never the whole screen / 小言's own
    control surface) and turn it into structured clickable targets via Vision
    (§二/§三). The capture geometry is stored so a vision-chosen point maps back to
    absolute screen coords. Honest if no vision provider — never fabricates targets;
    refuses (never operates 小言's own UI) when no legitimate target window is in view."""
    import time

    from app.browser import scoped_capture, vision_observer, vision_trace

    def _capture():
        c = scoped_capture.capture_target_window()
        if not c.get("ok"):
            reason = c.get("reason", "screenshot_failed")
            vision_trace.record("observe", decision=f"refused:{reason}",
                                meta={"goal": goal, "reason": reason})
            if reason in ("no_target_browser", "target_is_control_surface"):
                return None, _err("observe_visual", reason,
                                  "我只在『指定的瀏覽器視窗』裡操作，不會對自己的聊天介面截圖或點擊。"
                                  "目前找不到可操作的瀏覽器視窗（或前景是助理自己的控制頁面），"
                                  "請把要操作的瀏覽器切到前景再試。")
            return None, _err("observe_visual", "screenshot_failed", "無法擷取目標視窗畫面。")
        return c, None

    # OBSERVE-FIRST: the observe call is the one we actually need, so make it first and
    # pay the extra loading-check vision call ONLY if the first observe comes back empty
    # (a real loading/skeleton page, or a transient). This halves vision calls in the
    # common case — critical on a rate-limited free tier, where the old "loading-check
    # before every observe" starved the real observe and returned 0 targets.
    cap, err = _capture()
    if err is not None:
        return err
    path = cap["path"]
    rev = int(_OBS.get("revision", 0)) + 1
    from app.browser import page_visual_observer as _pvo

    marks = _pvo.marks_for(cap.get("handle", ""), cap)
    obs = vision_observer.observe(path, goal=goal, revision=rev, marks=marks)
    if obs.get("available") and not obs.get("clickable_targets"):
        # The vision model intermittently returns an EMPTY target array on a
        # fully-loaded page (model variance) — not necessarily a loading page. So on
        # an empty-but-available result, re-capture and re-observe ONCE unconditionally
        # (bounded to keep free-tier cost low); a second read almost always recovers
        # the targets. Accept the second read either way.
        time.sleep(0.8)
        cap2, err2 = _capture()
        if err2 is None:
            cap = cap2  # keep geometry aligned with the re-captured frame
            path = cap2["path"]
            obs2 = vision_observer.observe(path, goal=goal, revision=rev,
                                           marks=_pvo.marks_for(cap.get("handle", ""), cap))
            if obs2.get("available"):
                obs = obs2
    if not obs.get("available"):
        # Record the SPECIFIC classified reason (503 / quota / empty_vision_response /
        # invalid_key), not just the generic vision_call_failed, so the trace shows why.
        le = vision_observer.last_error()
        vision_trace.record("observe", screenshot=path, decision="vision_unavailable",
                            result={"reason": obs.get("reason"),
                                    "last_error": le.get("reason"), "detail": le.get("message")},
                            meta={"goal": goal})
        if obs.get("reason") == "picture_scope_unverified":
            # A social page whose identity / composer region could not be found: nothing
            # was sent, and widening the picture is the owner's call (capture_scope).
            return {"success": False, "action": "observe_visual", "error_type": "picture_scope_unverified",
                    "reason": obs.get("reason"), "error_message": obs.get("message") or ""}
        return {"success": False, "action": "observe_visual",
                "error_type": "vision_unavailable", "reason": obs.get("reason"),
                "error_message": "我看得到畫面，但目前沒有可用的畫面理解模型（需設定支援視覺的 AI），"
                                 "所以無法自動定位並點擊。設定後我就能自己看、自己點。"}
    vision_trace.record(
        "observe", screenshot=path, meta={"goal": goal, "handle": cap.get("handle", "")},
        result={"page_type": obs.get("page_type", ""), "revision": rev,
                "targets": [{"id": t.get("id"), "label": t.get("label"), "role": t.get("role"),
                             "confidence": t.get("confidence"), "bounds": t.get("bounds")}
                            for t in obs.get("clickable_targets", [])]})
    _OBS.record(task_id=_active_task_id(), revision=rev, targets=obs["clickable_targets"],
                screenshot=path, page_type=obs.get("page_type", ""),
                player_state=obs.get("player_state", {}), window_handle=cap.get("handle", ""),
                capture={"origin": cap["origin"], "size": cap["size"],
                         "image_size": cap["image_size"], "path": path,
                         # the click is held to this window (visual_action_executor)
                         "handle": cap.get("handle", "")})
    return {"success": True, "action": "observe_visual", "revision": rev,
            "page_type": obs.get("page_type", ""), "own_profile": obs.get("own_profile") is True,
            "player_state": obs.get("player_state", {}),
            "clickable_targets": obs["clickable_targets"]}


def _screen_point(target_or_pt) -> Optional[tuple]:
    """Map a vision target/point (in the captured-WINDOW image space) to an absolute
    screen point via the current capture geometry. Identity when geometry is absent
    (whole-screen). The point itself is still whatever vision chose — only the frame
    of reference is corrected."""
    from app.browser.vision import geometry

    cap = _OBS.get("capture") or {}   # S3: single geometry-mapping source (vision.geometry)
    if isinstance(target_or_pt, dict):
        return geometry.target_to_screen(target_or_pt, cap)
    return geometry.map_point(target_or_pt, cap)


def _exp_situation(stage: str = "") -> dict:
    """Generic situation features for experience memory (page_type + task stage)."""
    return {"page_type": _OBS.get("page_type", ""), "stage": stage or "visual_click"}


def _exp_action(target: dict) -> dict:
    """Generic action features (element role + coarse position) — no site selectors."""
    from app.agent import experience_memory as exp

    return {"role": (target.get("role") or target.get("label") or "target"),
            "position": exp.position_bucket(
                bounds=target.get("bounds"), point=target.get("clickable_point"),
                frame_size=(_OBS.get("capture") or {}).get("image_size"))}


def _exp_prior(stage: str = ""):
    """A learned-bias callable for visual_element_locator.rank. Safe-degrades to 0.0
    (no experience) on any error — the experience system can never block selection."""
    from app.agent import experience_memory as exp

    sit = _exp_situation(stage)

    def _prior(target: dict) -> float:
        try:
            return exp.prior(sit, _exp_action(target))
        except Exception:  # noqa: BLE001
            return 0.0

    return _prior


def _exp_record(stage: str, target: dict, outcome: str) -> None:
    """Record one experience after an action. Never raises (independent of the live
    operation state — does not touch geometry/session)."""
    try:
        from app.agent import experience_memory as exp

        exp.record(_exp_situation(stage), _exp_action(target), outcome)
    except Exception:  # noqa: BLE001
        pass


def _use_extension() -> bool:
    try:
        from app.db import database
        return bool(database.get_setting("browser_use_extension", False))
    except Exception:  # noqa: BLE001
        return False


def _in_scope(name: str, allowed: dict, action: str, fn) -> dict:
    """Run one step under its declared inputs (input_gate.scope): an input the step did not
    declare - a mouse click inside a text entry, a key inside a press - is refused before it
    goes out, whichever helper sends it, and the step ends there (nothing is tried instead)."""
    from app.runtime import input_gate

    try:
        with input_gate.scope(name, allowed):
            return fn()
    except input_gate.UndeclaredInput as exc:
        kind = str((exc.record or {}).get("kind") or "")
        logger.warning("undeclared input refused: step=%s kind=%s", name, kind)
        return _err(action, "undeclared_input",
                    f"這一步（{name}）要送出一個沒有宣告的輸入（{kind}），我在送出前就停了，沒有改用別的方式。",
                    reason=exc.reason, kind=kind)


def _existing_uia_execute(action: str, payload: dict) -> dict:
    if action in ("upload_image", "upload_file"):
        return _upload_image_uia(payload, action)

    if action == "open_my_profile":
        return _open_my_profile_uia(payload)

    if not uia.available():
        return _err(action, "uia_unavailable",
                    "這台電腦目前無法用可見方式操作瀏覽器（需要 Windows 桌面）。")

    # Visible navigation / keyboard actions (address bar, type, key, scroll, shot).
    if action in _UIA_DIRECT:
        return _uia_direct(action, payload)

    if action in _DOM_ACTIONS:
        win = _ensure_normal_window()
        if not win.get("ok") and win.get("reason") in _NO_WINDOW_FOR_THIS_TASK:
            # Not even a read goes on in another window: with no handle the look fell back
            # to 「whichever browser window」 (P0 audit, 2026-11-30).
            return _err(action, str(win["reason"]), str(win.get("error_message") or ""),
                        why=win.get("why"), needs_new_snapshot=True)
        handle = win.get("handle", "") if win.get("ok") else ""
        if not handle and not win.get("ok") and not _cdp_available() and (
                str(win.get("reason") or "").startswith("launch_failed")
                or win.get("reason") == "no_normal_browser_available"):
            # No browser window at all, and none could be started: nothing is read or acted
            # on 「somewhere」 - a read with no window came back as if a page had been read
            # (P0c K24, P0d H4).
            return _err(action, str(win["reason"]),
                        "現在沒有開著的瀏覽器視窗，我也沒能把瀏覽器開起來，所以沒有讀到、也沒有動任何頁面。")
        if not handle and action in ("find_primary_commit_action", "commit_action"):
            # Without this task's own window there is nothing to check a press against: it
            # never falls through to another way of pressing (the optional CDP path below).
            return _err(action, str(win.get("reason") or "no_browser_window"),
                        str(win.get("error_message") or "找不到這件事要用的瀏覽器視窗，我沒有按。"))
        if action in ("snapshot", "observe_visual"):
            return _observe_page(handle, payload)
        if action in _ACTS_ON_A_READ_CONTROL:
            # (Never for the publish button: it is looked up by the ref it was FOUND
            # under, and a ref moved on to the current read named its neighbour.)
            payload = _carry_ref_forward(payload)
        if action == "find_candidates":
            return _find_candidates_uia(handle, payload)
        if action == "list_tabs":
            return _list_tabs(handle)
        if action == "switch_tab":
            return _switch_tab(handle, payload)
        if action == "close_named_tab":
            return _close_named_tab(handle, payload)
        if action in ("act_by_ref", "click_visual_target"):
            from app.runtime import input_gate

            if action == "act_by_ref" and (
                    payload.get("act") == "fill" or payload.get("text") is not None):
                return _in_scope("text_entry", input_gate.TEXT_ENTRY, action,
                                 lambda: _fill_target(handle, payload))
            outward = _outward_click_verdict(handle, payload)
            if outward is not None and not outward.get("ok"):
                return _refusal(action, outward)
            if outward is not None:
                # Pressed once: when nothing visibly changes it is NOT pressed again by
                # another means (an uncertain outward action is never retried).
                payload = {**payload, "outward": True}
            clicked = _in_scope("press", input_gate.PRESS, action, lambda: _click_target(handle, payload))
            if outward is not None and isinstance(clicked, dict) and (clicked.get("success") or clicked.get("executed")):
                _spend(outward)
                task_binding.clear_unsent(task_binding.task_key())
            return clicked
        if action == "verify_media":
            return _verify_media(payload)
        if action == "select_option":
            from app.runtime import input_gate

            outward = _outward_choice_verdict(handle, payload)
            if outward is not None and not outward.get("ok"):
                return _refusal(action, outward)
            chosen = _in_scope("choose", input_gate.CHOOSE, action, lambda: _select_target(handle, payload))
            if outward is not None and isinstance(chosen, dict) and (chosen.get("success") or chosen.get("executed")):
                _spend(outward)
                task_binding.clear_unsent(task_binding.task_key())
            return chosen
        if action == "get_options":
            return _options_of_target(handle, payload)
        if action == "set_field":
            from app.runtime import input_gate

            outward = _outward_choice_verdict(handle, payload)
            if outward is not None and not outward.get("ok"):
                return _refusal(action, outward)
            routed = _in_scope("choose", input_gate.CHOOSE, action, lambda: _set_field_target(handle, payload))
            if routed is not None:
                if outward is not None and isinstance(routed, dict) and (routed.get("success") or routed.get("executed")):
                    _spend(outward)
                return routed
        if action == "read_page":
            rp = _read_page_uia(handle, payload)
            if rp is not None:
                return rp
        if action == "inspect_dialogs" and handle:
            return _inspect_dialogs_uia(handle)
        if action in ("find_primary_commit_action", "commit_action") and handle:
            # The publish button, found and pressed in the owner's own Chrome, its
            # outcome read off the page (app/browser/uia_commit.py).
            from app.browser import uia_commit
            from app.safety import action_authorization as aa

            mine = _press_checks_step_aside()
            if not mine and not task_binding.mark_consequential(task_binding.task_key(), "publish"):
                return _err(action, "browser_in_use_by_another_task",
                            "瀏覽器正被另一件有對外動作的工作使用，等它做完我再找發布鈕。")

            def observe(p: dict) -> dict:
                return _observe_page(handle, p)

            def observe_after(p: dict) -> dict:
                seen = _observe_page(handle, p)
                if seen.get("success"):
                    return seen
                # After a post goes out the page may hold nothing left to press - a feed
                # and a notice. That is not 「the page cannot be read」: with no picture
                # model on hand every look after the press failed, the check was skipped,
                # and a post that had gone out was reported 「還沒有看到平台確認」 (live,
                # 2026-11-12 - the next move would have been to press again). Only for the
                # looks AFTER the press: its refs are in no read a click could use.
                plain = _plain_page_read(handle)
                return plain if plain is not None else seen

            if action == "find_primary_commit_action":
                try:
                    from app.browser import windows_uia_bridge as _bridge

                    url = str((_bridge.address_bar_url(handle) or {}).get("url") or "")
                except Exception:  # noqa: BLE001 - no address: an approved reply list does not cover it
                    url = ""
                return uia_commit.find(observe, payload, page_url=url)

            def page_text() -> str:
                return str((_read_page_uia(handle, {"max_chars": 20000}) or {}).get("text") or "")

            # Right before the press, on what the page shows NOW: the window is still this
            # task's, the address is the authorized platform, the account on the page is the
            # authorized one, the composer holds the authorized content (criteria R5).
            gate = None if mine else (lambda seen: _authorize_outward(
                handle, (aa.PUBLISH, aa.REPLY), button=str(seen.get("button") or ""),
                content=str(seen.get("content") or ""), elements=seen.get("elements"),
                text=seen.get("text")))
            pressed = uia_commit.commit(observe=observe, observe_after=observe_after,
                                        click=lambda p: _click_target(handle, {**p, "outward": True}),
                                        page_text=page_text, payload=payload, gate=gate)
            if isinstance(pressed, dict) and pressed.get("executed"):
                task_binding.clear_unsent(task_binding.task_key())
            if pressed.get("success") and pressed.get("verified"):
                try:
                    from app.agent import cancellation as _cancel
                    from app.social import replies

                    replies.spend(_cancel.active() or "")
                except Exception:  # noqa: BLE001 - bookkeeping never undoes a verified press
                    pass
            return pressed
        # What this runtime could not do is not handed to another way of doing it on a
        # platform with accounts: the debug-port and extension paths have none of the
        # checks above (P0b S4). Looking is not acting.
        if action not in _LOOKS_ONLY and handle and _on_account_platform(handle):
            return _err(action, "needs_richer_page_access",
                        "這一步在這個頁面上我做不到，也不會改用別的方式去做；先重新看一次頁面，或由你自己操作這一步。")
        # other DOM ops: optional CDP, then optional extension, else honest.
        if _cdp_available():
            os.environ.setdefault("XIAOYAN_BROWSER_MODE", "system")
            return worker_service.execute(action, payload)
        if _use_extension():
            from app.browser import extension_bridge
            if extension_bridge.available():
                return _extension_execute(action, payload)
        return _err(action, "needs_richer_page_access",
                    "這一步需要更精細的頁面結構；我已用可見方式盡力，若仍不行會誠實說明卡在哪。")
    return _err(action, "unsupported_in_uia_mode",
                f"這個動作（{action}）目前在可見瀏覽器模式下尚未支援。")


_FILE_DIALOG_HINTS = ("開啟", "Open", "上傳", "選擇檔案", "選擇要上傳", "檔案上傳", "Choose File")


def _upload_image_uia(payload: dict, action: str = "upload_image") -> dict:
    """Upload an image in the user's normal browser (no bundled Chromium).

    Reliable path: if the browser exposes a CDP debug port, attach and set the
    file input directly (verified). Otherwise drive the OS file-open dialog with
    the desktop tools — but only when the dialog is actually open, and report
    honestly (executed, NOT verified) when a thumbnail can't be confirmed here."""
    import os.path

    noun = "圖片" if action == "upload_image" else "檔案"
    local_path = (payload.get("local_path") or "").strip()
    if not local_path or not os.path.isfile(local_path):
        return _err(action, "file_not_found", f"找不到要上傳的{noun}：{local_path}")

    if _press_checks_step_aside():
        if _cdp_available():
            os.environ.setdefault("XIAOYAN_BROWSER_MODE", "system")
            return worker_service.execute(action, payload)
        with _LOCK:
            job = str(_NORMAL_HANDLE.get("handle") or "")
        # Only a dialog of the job's own window (P0f F6).
        return _desktop_file_dialog_upload(local_path, action, owner_handle=job)
    from app.safety import action_authorization as aa

    # A file handed to a website has left the computer: this task's own window, the account
    # the owner agreed to, this very file - checked now, before ANY way of handing it over
    # (criteria R5 / R8).
    if not task_binding.mark_consequential(task_binding.task_key(), "upload"):
        return _err(action, "browser_in_use_by_another_task", "瀏覽器正被另一件有對外動作的工作使用，我沒有上傳。")
    win = _ensure_normal_window()
    if not win.get("ok"):
        return _err(action, str(win.get("reason") or "no_browser_window"),
                    str(win.get("error_message") or "找不到要上傳的瀏覽器視窗，我沒有上傳。"))
    verdict = _authorize_outward(win["handle"], (aa.UPLOAD,), file_path=local_path,
                                 elements=_controls_read_again(win["handle"]))
    if not verdict.get("ok"):
        return _refusal(action, verdict)
    if _cdp_available():
        os.environ.setdefault("XIAOYAN_BROWSER_MODE", "system")
        done = worker_service.execute(action, payload)
    else:
        done = _desktop_file_dialog_upload(local_path, action, owner_handle=str(win["handle"]))
    if isinstance(done, dict) and (done.get("executed") or done.get("success")):
        _spend(verdict)
    return done


def _own_work_tab_in_front(handle: str) -> bool:
    """`handle` is the active task's own work window and the tab selected in it is one the
    task opened (work_window.problem_now finds nothing wrong)."""
    try:
        from app.browser import work_window

        me = task_binding.task_key()
        w = work_window.of(me)
        return bool(w and str(w.get("handle")) == str(handle) and not work_window.problem_now(me, str(handle)))
    except Exception:  # noqa: BLE001 - unknown: a new tab, as before
        return False


def _front_tab_address(handle: str) -> str:
    try:
        from app.browser import windows_uia_bridge as _bridge

        return str(_bridge.address_bar_url(handle).get("url") or "")
    except Exception:  # noqa: BLE001 - unreadable: no reuse, the old behaviour stands
        return ""


def _reuse_our_front_tab(handle: str, url: str) -> Optional[dict]:
    """The tab in front is one 小言 opened lately for this same site: navigate it
    instead of opening another (three Facebook tabs for one post, 2026-11-05). The
    owner's own tabs are never taken - only a site 小言 itself opened in the last 15
    minutes, and only while that site is what the front tab shows."""
    from app.browser import existing_browser_executor as _ex

    if not url or url.lower().startswith("file:") or not _ex.opened_lately(url):
        return None
    shown = _front_tab_address(handle)
    if not shown or not _ex.same_site(shown, url):
        return None
    if not _ex.ours_in_front(url, uia.verify_foreground(handle).get("window_title", "")):
        return None                      # the front tab of that site is the owner's own
    if shown.rstrip("/").lower() == url.rstrip("/").lower():
        logger.info("reuse front tab: %s is already open in front", url)
        return {"success": True, "action": "open_url_new_tab", "actual_url": shown,
                "title": uia.verify_foreground(handle).get("window_title", ""),
                "reused_tab": True}
    r = uia.open_url(handle, url, same_tab=True)
    if not r.get("success"):
        return None                      # could not reuse it: a new tab, as before
    _ex.note_opened(url, uia.verify_foreground(handle).get("window_title", ""))
    logger.info("reuse front tab: navigated the tab 小言 opened to %s", url)
    return {"success": True, "action": "open_url_new_tab", "reused_tab": True,
            "actual_url": _front_tab_address(handle) or "",
            "title": str(r.get("window_title") or ""),
            "loaded_by_title": not _front_tab_address(handle)}


def _open_my_profile_uia(payload: dict) -> dict:
    """Enter the CURRENT logged-in user's OWN profile in the normal browser.

    SECURITY: only ever the current browser's own login — no externally-given or
    remembered URL is accepted or navigated to (cross-user safety). Prefer CDP (real
    DOM clicking via the worker, current user only); otherwise locate the entry
    VISUALLY (avatar / account menu / 「查看你的個人檔案」), click and verify, with a
    session-self-alias navigation fallback. Honest FAILED if none works."""
    if _cdp_available():
        os.environ.setdefault("XIAOYAN_BROWSER_MODE", "system")
        return worker_service.execute("open_my_profile", {})  # current user only, no URL
    return _visual_open_my_profile((payload.get("platform") or "").strip())


def _visual_open_my_profile(platform: str) -> dict:
    """Vision-locate + click the current user's profile entry, then a session
    self-alias fallback. All I/O is real here; the orchestration/verification logic
    lives in profile_entry_locator (unit-tested)."""
    from app.browser import existing_browser_executor as uia
    from app.browser import profile_entry_locator as pel
    from app.browser import site_profiles
    from app.browser import visual_element_locator as vel

    prof = site_profiles.get_profile(platform=platform) if platform else site_profiles.GENERIC
    profile_hints = list(prof.profile_link_hints) or list(site_profiles.GENERIC.profile_link_hints)
    menu_hints = list(prof.account_menu_hints) or list(site_profiles.GENERIC.account_menu_hints)

    def observe() -> dict:
        return _vision_observe("進入我自己的個人檔案頁")

    def click_center(target: dict) -> None:
        pt = _screen_point(target) or _screen_point(vel.click_point(target))
        if pt:
            uia.click_at(*pt)

    navigate_self = None
    if prof.self_profile_alias:
        def navigate_self() -> bool:
            # Refresh the handle for every attempt. A cached HWND can point at a
            # closed/recreated Chrome window after sleep, update, or restart.
            handle = _ensure_normal_window().get("handle", "")
            if not handle:
                return False
            # Navigate the self-alias in a CLEAN NEW TAB, not the current (possibly
            # stuck / expired / off-target) tab. The alias resolves to the CURRENT
            # login — never an account / stored URL.
            # A tab 小言 opened for this same site moments ago and still in front is
            # used instead of a third one (2026-11-05).
            reused = _reuse_our_front_tab(handle, prof.self_profile_alias)
            if reused is not None:
                return True
            r = uia.new_tab(handle, url=prof.self_profile_alias)
            # UIA can send Ctrl+L + URL successfully while Facebook's heavy SPA has
            # not changed the window title within 600 ms. Continue to real visual
            # verification in that case; arrival is still never assumed here.
            return bool(r.get("success") or r.get("error") == "navigation_not_verified")

    from app.agent import cancellation

    import time

    res = pel.open_my_profile(observe=observe, click_center=click_center,
                              profile_hints=profile_hints, menu_hints=menu_hints,
                              navigate_self=navigate_self,
                              prefer_self_navigation=bool(navigate_self),
                              is_cancelled=cancellation.active_cancelled,
                              wait_before_observe=lambda: time.sleep(0.7),
                              verification_attempts=4)
    if res.get("reason") == "cancelled":
        return _err("open_my_profile", "cancelled", "已停止進入個人頁。")
    if res.get("ok"):
        if res.get("via") == "already_on_own_profile":
            # Reinforce: when we were ALREADY on our own page, skipping the entry flow
            # and reading directly worked — learn to prefer that next time.
            _exp_record("open_profile",
                        {"role": "already_on_own_profile", "type": "skip_navigation"},
                        "entered_profile")
        return {"success": True, "action": "open_my_profile", "executed": True,
                "verified": True, "via": res["via"], "active_backend": "existing_uia",
                "verification_evidence": ["entered_own_profile", res["via"]]}

    # Honest failure — preserve the actual stage instead of collapsing a delayed
    # navigation into "entry not located".
    if res.get("last_error_type") == "vision_unavailable" and navigate_self is None:
        return _err("open_my_profile", "profile_entry_needs_vision",
                    "我看得到你的畫面，但目前沒有可用的視覺模型可以辨識並點到『進入你個人檔案』的入口；"
                    "設定支援視覺的 AI 後，我就能自己看、自己點。")
    if res.get("reason") == "profile_nav_unverified":
        return _err("open_my_profile", "profile_nav_unverified",
                    "我已在一般瀏覽器開啟目前登入者的 Facebook 個人頁入口，但頁面載入後仍無法看到"
                    "『編輯個人檔案／活動紀錄』等本人專屬控制項，因此沒有讀取貼文。"
                    "若畫面停在登入或安全驗證，請先在瀏覽器親自完成。")
    return _err("open_my_profile", "profile_entry_not_located",
                "我用視覺試著點你的頭像/個人檔案入口，也試了從目前登入身分導到個人頁，"
                "但都沒能可靠進到你自己的個人頁。我沒有亂編內容。")


# The class Windows gives every standard dialog, the common file-open dialog included.
_DIALOG_CLASS = "#32770"


def _find_file_dialog(windows: list) -> dict | None:
    """The open file-picker dialog, or None.

    Matched by window CLASS first and title second. It used to be title alone -- any
    window whose title contained 開啟 / Open / 上傳 -- and a browser window is titled
    by its page: 「上傳影片 - YouTube Studio - Google Chrome」 contains 上傳. The next
    two lines focused whatever matched, typed the file path into it and pressed Enter,
    so on exactly the page where a video is uploaded the path could be typed into the
    page itself. A dialog is identified by being a dialog.
    """
    dialogs = [w for w in windows or []
               if str(w.get("class_name") or "") == _DIALOG_CLASS]
    return next((w for w in dialogs
                 if any(h in (w.get("title", "") or "") for h in _FILE_DIALOG_HINTS)), None)


def _desktop_file_dialog_upload(local_path: str, action: str = "upload_image", *,
                                owner_handle: str = "") -> dict:
    """Type the path into an already-open OS file dialog and confirm. Honest:
    needs the model to have clicked the 相片/圖片 button first; never fakes success."""
    from app.desktop import service as desktop

    bound = task_binding.get(task_binding.task_key())
    if bound is not None and (bound.lost or str(bound.identity.hwnd) != str(owner_handle)):
        # The task is bound to a window, and this is not it (or it is gone): its agreement
        # does not travel to another window, however alike.
        return _err(action, "file_dialog_not_the_tasks_window",
                    "這個檔案視窗不屬於這件工作的瀏覽器視窗，所以沒有把檔案放進去。")
    wins = (desktop.execute("list_windows", {"max_windows": 60}) or {}).get("windows", [])
    if owner_handle:
        # Only a dialog of the browser window this task works in.
        wins = [w for w in wins or [] if str(w.get("class_name") or "") != _DIALOG_CLASS
                or _dialog_is_of(w, owner_handle)]
    dialog = _find_file_dialog(wins)
    if not dialog:
        return _err(action, "file_dialog_not_open",
                    "目前沒有開啟的檔案選擇視窗。請先點頁面上的上傳按鈕叫出檔案視窗，我再把檔案放進去。")
    from app.desktop.drivers import windows_uia as dialog_driver

    handle = dialog.get("window_handle") or dialog.get("handle")
    page_window = (_window_we_work_in() or {}).get("window_handle") or ""
    page_before = _page_names(page_window) if page_window else None
    # The one permit to put a file into a browser's dialog: this dialog, this file, and the
    # window the owner's agreement was checked for - read again at the moment of input (P0f F6).
    from app.safety import browser_desktop_guard

    owner_window = (bound.identity if bound is not None else None) \
        or (window_identity.read(owner_handle) if owner_handle else None)
    if owner_window is None:
        return _err(action, "file_dialog_owner_unknown",
                    "讀不到這個檔案視窗屬於哪一個瀏覽器視窗，所以沒有把檔案放進去。")
    with browser_desktop_guard.dialog_permit(str(handle), local_path, owner_window):
        filled = dialog_driver.fill_file_dialog(handle, local_path)
    if not filled.get("filled"):
        return {"success": False, "action": action, "executed": False, "verified": False,
                "error_type": "file_dialog_fill_failed", "active_backend": "existing_uia",
                "error_message": "找到了檔案選擇視窗，但沒辦法把檔案放進去"
                                 f"（{filled.get('reason')}）。"}
    if not filled.get("closed"):
        return {"success": False, "action": action, "executed": True, "verified": False,
                "error_type": "file_dialog_refused", "active_backend": "existing_uia",
                "verification_evidence": ["file_dialog_filled"],
                "error_message": "檔案路徑放進去了，但檔案視窗沒有接受它；可能跳出了錯誤訊息。"}
    # The picker took the file and closed: that is the OS boundary crossed. The page's
    # side is read too: a page that moved on (Instagram went to its crop step, a
    # thumbnail or a file name appeared) took the file. It was never looked at, and a
    # picture Instagram had taken was reported 「upload_unverified」 (2026-10-19).
    if page_window and page_before is not None:
        import time as _time

        for _ in range(10):
            _time.sleep(0.5)
            if _page_changed(page_before, _page_names(page_window)):
                return {"success": True, "action": action, "executed": True, "verified": True,
                        "active_backend": "existing_uia",
                        "verification_evidence": ["file_dialog_filled", "file_dialog_accepted",
                                                  "page_changed_after_upload"],
                        "error_message": ""}
    return {"success": True, "action": action, "executed": True, "verified": False,
            "active_backend": "existing_uia",
            "verification_evidence": ["file_dialog_filled", "file_dialog_accepted"],
            "error_message": ""}


def _read_page_uia(handle: str, payload: dict):
    """Read the page's readable prose from the normal browser via the UIA Document
    subtree (local, no screenshot/cloud/click). Returns a success dict on real text,
    or None to fall through to CDP/extension/honest degradation — never fabricates."""
    from app.browser import windows_uia_bridge as bridge

    if not handle:
        return None
    r = bridge.read_page_text(handle, max_chars=int(payload.get("max_chars", 12000) or 12000))
    if not r.get("available") or not (r.get("text") or "").strip():
        return None
    title = ""
    try:
        from app.browser import existing_browser_executor as ebx
        title = ebx.verify_foreground(handle).get("window_title", "") or ""
    except Exception:  # noqa: BLE001
        title = ""
    return {"success": True, "action": "read_page", "executed": True, "verified": True,
            "active_backend": "existing_uia", "source": r.get("source", "uia_document_text"),
            "title": title, "text": r["text"], "text_len": r["text_len"],
            "truncated": r.get("truncated", False),
            "verification_evidence": ["uia_document_text", f"chars:{r['text_len']}"]}


def _observe_page(handle: str, payload: dict) -> dict:
    """Adapt the ONE perception hub to the stable browser_snapshot contract."""
    from app.browser import perception_hub

    # A read that only has to find controls by name (browser_steps) needs no look.
    want_vision = payload.get("want_vision", True) is not False and picture_model_allowed()
    fused = perception_hub.observe(handle, goal=payload.get("goal", ""),
                                   include_internal=True, want_vision=want_vision)
    layers = fused.get("_layers") or {}
    a = layers.get("uia") or {}
    vision = layers.get("vision") or {}
    prefer = fused.get("preferred_action_source", "")
    perception_state = {
        "available": fused.get("available", False),
        "fused_elements": fused.get("elements", []),
        "perception_confidence": fused.get("perception_confidence", 0.0),
        "perception_decision": fused.get("perception_decision", "retry"),
        "perception_conflicts": fused.get("perception_conflicts", []),
        "preferred_action_source": prefer,
        "source_scores": fused.get("source_scores", {}),
        "observation_goal": payload.get("goal", ""),
        # Whether the page read is ALL of what is on screen (UIA identity fix, 2026-11-28).
        "read_complete": bool(a.get("complete")),
        "read_info": a.get("read_info") or {},
    }

    _uia_useful = bool(handle and a.get("available")
                       and _uia_snapshot_useful(a, payload.get("goal", "")))
    if (want_vision and handle and not _uia_useful and not vision.get("available")
            and not fused.get("vision_used")):
        # The hub skipped vision because UIA returned a few points to click; here those
        # same few elements are judged not enough to act on - so nobody answered and a
        # sign-in hand-off page (one real button, 「開啟 Claude」) came back
        # page_understanding_unavailable. Look at it.
        fused = perception_hub.observe(handle, goal=payload.get("goal", ""), include_internal=True,
                                       force_vision=True)
        layers = fused.get("_layers") or {}
        a = layers.get("uia") or a
        vision = layers.get("vision") or {}
        prefer = fused.get("preferred_action_source", "")
        perception_state.update({
            "available": fused.get("available", False), "fused_elements": fused.get("elements", []),
            "perception_confidence": fused.get("perception_confidence", 0.0),
            "perception_decision": fused.get("perception_decision", "retry"),
            "perception_conflicts": fused.get("perception_conflicts", []),
            "preferred_action_source": prefer, "source_scores": fused.get("source_scores", {}),
            "read_complete": bool(a.get("complete")), "read_info": a.get("read_info") or {}})
    # Named page controls UIA did read are never thrown away (M9-B, 2026-11-16): a page
    # whose only controls were two named buttons (「切換身分」「在想些什麼？」) was judged
    # 「not useful」, the look that replaced it found only unnamed rectangles (no picture
    # model), and the buttons on the page were lost - the job stopped 「找不到發文框」.
    # A few named controls are less than a full read, but they are what the page says.
    _uia_named = bool(handle and a.get("available") and any(
        str(e.get("name") or "").strip() for items in (a.get("groups") or {}).values() for e in (items or [])))
    if handle and prefer != "vision":
        if _uia_useful or (_uia_named and not vision.get("available")):
            _OBS.record(task_id=_active_task_id(), revision=a["revision"], targets=[],
                        source="uia", groups=a["groups"], **perception_state)
            res = {"success": True, "action": "snapshot", "source": "uia",
                   "groups": a["groups"], "relevant_elements_count": a["relevant_elements_count"],
                   "revision": a["revision"],
                   "just_appeared": a.get("just_appeared") or [],
                   "read_complete": bool(a.get("complete")),
                   "truncated": not a.get("complete"),
                   **_perception_summary(fused)}
            # Generic obstruction surfacing (通用 Web Agent §三): tell the caller if a
            # cookie/announcement/consent/login/CAPTCHA blocker is on the page so it is
            # handled before the task continues (no per-site logic).
            from app.browser import obstruction_detector as od
            det = od.detect([{"label": e.get("name", ""), "role": e.get("role", ""),
                              "clickable_point": e.get("clickable_point")}
                             for e in (a.get("elements") or [])])
            if det["present"]:
                res["obstruction"] = {k: det[k] for k in
                                      ("obstructions", "blocking", "needs_user_attention", "reason")}
            return res
    if vision.get("available"):
        rev = int(_OBS.get("revision", 0)) + 1
        _OBS.record(task_id=_active_task_id(), revision=rev,
                    targets=vision.get("clickable_targets", []),
                    capture=vision.get("capture", {}), source="vision",
                    page_type=vision.get("page_type", ""),
                    player_state=vision.get("player_state", {}),
                    groups=(a.get("groups") if (_uia_useful or _uia_named) else {}), **perception_state)
        res = {"success": True, "action": "snapshot", "source": "vision", "revision": rev,
               "page_type": vision.get("page_type", ""),
               "player_state": vision.get("player_state", {}),
               "clickable_targets": vision.get("clickable_targets", []),
               **_perception_summary(fused)}
        # Preferring vision decides how to ACT, not what the page contains. This
        # branch used to return only the vision targets, so a page UIA had mapped in
        # full - 106 real controls on ChatGPT, the prompt box among them - was
        # handed over as a couple of inferred rectangles. The refs resolve either
        # way: both branches store the same fused element list under this revision,
        # which is what act_by_ref looks in.
        if _uia_useful or _uia_named:
            res["groups"] = a["groups"]
            res["relevant_elements_count"] = a.get("relevant_elements_count", 0)
        return res
    # Optional CDP / extension only if explicitly enabled; else honest (never
    # "load extension" / "you click it yourself").
    if _cdp_available():
        os.environ.setdefault("XIAOYAN_BROWSER_MODE", "system")
        return worker_service.execute("snapshot", payload)
    if _use_extension():
        from app.browser import extension_bridge
        if extension_bridge.available():
            return _extension_execute("snapshot", payload)
    return _err("snapshot", "page_understanding_unavailable",
                "我用視窗無障礙資訊和畫面理解都沒能讀到這頁的可操作內容；"
                "若已設定支援圖片的 AI 我會再用畫面辨識，否則請告訴我你想怎麼做。")


def _perception_summary(observation: dict) -> dict:
    """Only expose compact diagnostics; internal layer payloads stay local."""
    return {key: observation.get(key) for key in (
        "perception_sources", "dom_candidates_count", "uia_candidates_count",
        "vision_candidates_count", "perception_confidence", "perception_decision",
        "goal_coverage", "perception_conflicts", "needs_fallback",
        "preferred_action_source")}


def _uia_snapshot_useful(snapshot: dict, goal: str = "") -> bool:
    """UIA can return only browser chrome controls (e.g. 2 buttons) and still claim
    available. That is not page understanding. Use UIA only when it exposes real page
    semantics; otherwise fall through to Vision instead of stopping with
    needs_richer_page_access."""
    groups = snapshot.get("groups") or {}
    if any(groups.get(k) for k in ("forms", "result_links", "media", "dialogs")):
        return True
    primary = groups.get("primary_actions") or []
    if not primary:
        return False
    names = " ".join(str(e.get("name") or "") for e in primary).lower()
    # Generic action words only. This list used to carry Facebook's own phrasing
    # (「在想」, 「what's on your mind」, 「建立貼文」) - per-site text, which this
    # project forbids. What those were reaching for is 「the page has somewhere to
    # write」, and that is the forms check above, which now sees a UIA `edit` too.
    useful_words = ("撰寫", "compose", "send", "post", "publish",
                    "搜尋", "查詢", "search", "送出", "提交", "確認", "確定",
                    "儲存", "保存", "登入", "繼續", "下一步", "下載", "上傳",
                    "submit", "confirm", "save", "login", "continue", "download", "upload")
    if any(w.lower() in names for w in useful_words):
        return True
    # A richer set of page actions is still useful; one or two buttons are often just
    # browser chrome or a feed-card close/menu, not enough to guide an agent.
    return int(snapshot.get("relevant_elements_count", 0) or 0) >= 5


def _other_browser_windows(handle: str) -> list[str]:
    """The other windows of the browser 小言 works in (same program, real windows with
    tabs), in the order Windows lists them."""
    try:
        from app.browser import system_browser_discovery as disc
        from app.desktop.drivers import windows_uia as win_driver

        rows = win_driver.list_windows(max_windows=200)
        mine = next((w for w in rows if str(w.get("window_handle")) == str(handle)), None)
        if not mine:
            return []
        program = str(mine.get("process_name") or "").lower()
        return [str(w.get("window_handle")) for w in rows
                if str(w.get("window_handle")) != str(handle)
                and str(w.get("process_name") or "").lower() == program
                and not disc._is_test_window(w)]  # noqa: SLF001
    except Exception:  # noqa: BLE001 - not knowing the others is the old behaviour
        return []


def _tabs_in_other_windows(handle: str) -> list[tuple[str, dict]]:
    """(window, its tab strip) for every other window of the browser whose strip reads
    whole. The owner had nine Chrome windows: the song 小言 had started was playing in
    one, the tab list and 「close that tab」 read another, and the reply said the tab
    「已經不在了」 (installed log, 2026-11-14)."""
    from app.browser import tab_strip_reader

    out = []
    for other in _other_browser_windows(handle):
        try:
            read = tab_strip_reader.read_tabs(other)
        except Exception:  # noqa: BLE001
            continue
        if read.get("full") and read.get("tabs"):
            out.append((other, read))
    return out


def _list_tabs(handle: str) -> dict:
    from app.browser import tab_strip_reader
    r = tab_strip_reader.read_tabs(handle)
    tabs = list(r.get("tabs", []))
    others = 0
    if r.get("available"):
        # Every window of the browser, the one in use first: a tab in another window is
        # still open, and a list of one window read as 「that tab is gone」.
        for n, (_other, read) in enumerate(_tabs_in_other_windows(handle), start=2):
            others += 1
            tabs += [{**t, "tab_ref": f"w{n}-{t.get('tab_ref', '')}", "window": n,
                      "in_another_window": True} for t in read.get("tabs", [])]
    return {"success": bool(r.get("available")), "action": "list_tabs",
            "full": r.get("full", False), "tabs": tabs, "windows": 1 + others,
            "error_type": "" if r.get("available") else "tabs_unavailable"}


def _playing_tab(handle: str, word: str) -> Optional[tuple[str, dict]]:
    """(window, tab) of a tab on `word`'s site that the browser marks as playing sound,
    the window in use first; None when there is none, or more than one (which to replace
    is then not known)."""
    from app.browser import tab_strip_reader

    word = (word or "").casefold()
    found: list[tuple[str, dict]] = []
    # Another window is opened INTO only while the owner can see it: one that is minimised,
    # hidden or unreadable would be restored and brought forward to type the address (P0e).
    others = [(win, read) for win, read in _tabs_in_other_windows(handle)
              if window_choice.presence_of(win) == window_choice.ON_DESKTOP]
    windows = [(handle, tab_strip_reader.read_tabs(handle))] + others
    for win, read in windows:
        for t in read.get("tabs", []):
            title = str(t.get("title") or "")
            notes = tab_strip_reader.tab_notes(title)
            if (t.get("tab_id") and not t.get("protected") and "播放" in notes
                    and word in tab_strip_reader.without_tab_notes(title).casefold()):
                found.append((win, t))
    return found[0] if len(found) == 1 else None


def _open_in_the_playing_tab(handle: str, url: str, word: str, task_id) -> Optional[dict]:
    """Open `url` in the tab already playing on that site (selected by its own
    SelectionItem, then the address typed there). None when there is no such tab or it
    could not be used - the caller opens as before."""
    from app.browser import existing_browser_executor as uia
    from app.browser import windows_uia_bridge as bridge

    try:
        found = _playing_tab(handle, word)
    except Exception:  # noqa: BLE001 - not readable: open as before
        return None
    if not found or not url:
        return None
    win, tab = found
    if not bridge.select_tab_item(win, str(tab["tab_id"])).get("success"):
        return None
    r = uia.open_url(win, url, task_id=task_id, same_tab=True)
    logger.info("open_url: into the tab already playing (window=%s) ok=%s", win, bool(r.get("success")))
    if not r.get("success"):
        return None
    _note_opened_tab(win, url)
    return {**r, "action": "open_url", "opened_in": "playing_tab", "tab_id": str(tab["tab_id"]),
            "reused_playing_tab": True}


def matching_tabs(tabs: list, words: str) -> list:
    """Tabs whose title holds every word asked for (case-insensitive), never the
    小言 control tab."""
    wanted = [w for w in str(words or "").casefold().split() if w]
    if not wanted:
        return []
    return [t for t in tabs if not t.get("protected")
            and all(w in str(t.get("title") or "").casefold() for w in wanted)]


# Tabs 小言 opened, by their own identity (windows_uia_bridge.tab_identity): window, the
# address asked for, when. A title changes under a tab (YouTube's next song); this does not.
_OPENED_TABS: dict[str, dict] = {}
_OPENED_TABS_KEPT = 40


def open_in_own_work_window(url: str, *, action: str = "open_url",
                            payload: Optional[dict] = None) -> Optional[dict]:
    """The owner asked, in their own words this turn, to open this site, and the task has no
    window yet: the task opens a window of its own in the owner's signed-in browser
    (browser.work_window) BEFORE any of the owner's windows is chosen, read or maximized -
    even when one of them is in front (owner's choice A, 2026-12-04, after the live run
    f6e7440e: the web preflight chose the owner's front Chrome window and read its page
    before the work window could be asked for). A failure is returned as it is: the caller
    stops; it never falls back to an owner window.

    None: this path does not apply and the ordinary one decides - the task already works in
    a window, a job window is pinned, another task holds the browser, the owner's own tab is
    being looked at, the owner's words do not ask to open this site, or one of 小言's media
    routes brings its own tab rule (a song goes INTO the YouTube tab already playing, which
    the owner asked for on 2026-11-20); for those the work window is opened only when no
    window can be chosen, as before."""
    from app.browser import work_window

    me = task_binding.task_key()
    with _LOCK:
        pinned = bool(_NORMAL_HANDLE.get("pinned"))
    if pinned or task_binding.get(me) is not None or task_binding.blocked_by(me) or window_kept_as_is():
        return None
    if work_window.lost(me):
        # Never a second work window in one request (2026-12-04 live run).
        return {"success": False, "action": action, "error_type": "work_window_lost", "opened_in": "work_window",
                "error_message": _WORK_WINDOW_LOST["error_message"]}
    if work_window.allowed(url):
        return None
    from app.agent import cancellation

    if cancellation.mine_cancelled():
        # Asked to stop before the window was opened: nothing is opened (P0, 2026-12-04).
        return {"success": False, "action": action, "error_type": "task_stopped", "opened_in": "work_window",
                "error_message": "工作已經停下來了，我沒有開瀏覽器視窗。"}
    payload = payload or {}
    if payload.get("reuse_playing_on") or payload.get("reuse_if_title"):
        pick = window_choice.decide()
        if pick["window"] is not None or pick["how"] not in ("none", "ambiguous", "not_on_desktop", "unverifiable"):
            return None
        logger.info("task %s: no browser window chosen (%s); opening its own work window", me, pick["how"])
    else:
        logger.info("task %s: the owner asked to open %s; opening its own work window first", me,
                    work_window.site_of(url))
    opened = work_window.open_for_task(url)
    return None if opened is None else {**opened, "action": action}


def _open_in_own_work_window(action: str, url: str, payload: Optional[dict] = None) -> Optional[dict]:
    return open_in_own_work_window(url, action=action, payload=payload)


def _note_opened_tab(handle: str, url: str) -> str:
    """The tab in front of `handle` right after 小言 opened something there; its identity."""
    from app.browser import tab_strip_reader

    try:
        front = [t for t in tab_strip_reader.read_tabs(handle).get("tabs", []) if t.get("selected")]
    except Exception:  # noqa: BLE001 - not known: titles remain the fallback
        return ""
    tab_id = str(front[0].get("tab_id") or "") if len(front) == 1 else ""
    if tab_id:
        _OPENED_TABS[tab_id] = {"window": str(handle), "url": url, "at": time.time()}
        from app.browser import work_window

        work_window.note_tab(task_binding.task_key(), handle, tab_id)
        while len(_OPENED_TABS) > _OPENED_TABS_KEPT:
            _OPENED_TABS.pop(next(iter(_OPENED_TABS)))
    return tab_id


def opened_by_us(tab_id: str) -> bool:
    return bool(tab_id) and tab_id in _OPENED_TABS


def _the_tab_meant(found: list) -> Optional[dict]:
    """Of several tabs that fit (「關閉這個網站」 with three Facebook tabs open), the one
    meant: the tab in front of the window 小言 works in, else the one 小言 itself opened
    and left on its title; None when that cannot be told. The turn had asked 「要關哪一個」,
    then tried the keyboard, and handed the closing back (installed log, 2026-11-15)."""
    front = [t for t in found if t.get("selected")]
    if len(front) == 1:
        return front[0]
    ours_by_id = [t for t in found if opened_by_us(str(t.get("tab_id") or ""))]
    if len(ours_by_id) == 1:
        return ours_by_id[0]
    try:
        from app.browser import existing_browser_executor as ebx

        left = {title for _at, title in ebx._OPENED_BY_US.values() if title}
        ours = [t for t in found if str(t.get("title") or "") in left]
        if len(ours) == 1:
            return ours[0]
    except Exception:  # noqa: BLE001
        pass
    return None


def _close_named_tab(handle: str, payload: dict) -> dict:
    """Close the one tab the owner named (「把 YouTube 分頁關掉」), by its own close
    button, then read the tab strip again: reported closed only when it is gone.

    Generic closing stays forbidden (_is_forbidden_close_action): this closes only a
    tab whose title matches what was asked, exactly one, never the control tab."""
    import time as _time

    from app.browser import tab_strip_reader
    from app.browser import windows_uia_bridge as bridge

    if payload.get("tab_id"):
        return _close_tab_by_identity(handle, str(payload["tab_id"]))
    r = tab_strip_reader.read_tabs(handle)
    if not r.get("full"):
        return _err("close_named_tab", "tabs_unreadable",
                    "這台電腦讀不到完整的分頁列，我不能確定要關的是哪一個，所以沒有關。")
    found = matching_tabs(r.get("tabs", []), payload.get("title", ""))
    titles = [t.get("title", "") for t in r.get("tabs", []) if not t.get("protected")]
    if not found or payload.get("all"):
        # Not in the window 小言 works in (or 「all of them」): the browser's other windows
        # are looked through before saying it is not there. In ONE other window, that
        # window is the one worked on below; in several, the owner is asked which.
        elsewhere = [(other, read, matching_tabs(read.get("tabs", []), payload.get("title", "")))
                     for other, read in _tabs_in_other_windows(handle)]
        elsewhere = [e for e in elsewhere if e[2]]
        if payload.get("all") and elsewhere:
            places = ([(handle, r, found)] if found else []) + elsewhere
            done = [_close_every(where, hits, read.get("tabs", [])) for where, read, hits in places]
            closed = [d["closed"] for d in done if d.get("success") and d.get("closed")]
            if not closed:
                return _err("close_named_tab", "close_not_verified", "按了關閉，但那些分頁看起來都還在。")
            left = [t for d in done for t in (d.get("not_closed") or [])]
            left += [t.get("title", "") for d, (_w, _r, hits) in zip(done, places)
                     if not d.get("success") for t in hits]
            return {"success": True, "action": "close_named_tab", "closed": "、".join(closed),
                    "closed_count": sum(int(d.get("closed_count") or 0) for d in done),
                    "not_closed": left, "verified": not left}
        if not found and len(elsewhere) > 1:
            return {**_err("close_named_tab", "ambiguous_tab", "有好幾個視窗裡都有符合的分頁，要關哪一個？"),
                    "candidates": [t.get("title", "") for _o, _r, hits in elsewhere for t in hits]}
        if not found and elsewhere:
            handle, r, found = elsewhere[0]
            logger.info("close tab: found in another window of the browser")
    if not found:
        return {**_err("close_named_tab", "tab_not_found",
                       f"沒有標題含「{payload.get('title', '')}」的分頁（瀏覽器的每個視窗都看過了）。"),
                "tabs": titles}
    if len(found) > 1 and not payload.get("all"):
        one = _the_tab_meant(found)
        if one is None:
            return {**_err("close_named_tab", "ambiguous_tab",
                           "有好幾個分頁符合，要關哪一個？"), "candidates": [t.get("title", "") for t in found]}
        found = [one]
    if payload.get("all"):
        return _close_every(handle, found, r.get("tabs", []))
    target = found[0]
    if target.get("tab_id"):
        # Pressed and checked by the tab itself: two tabs of one title and a title that
        # changes while it closes (a song moving on) no longer get in the way.
        return _close_tab_by_identity(handle, str(target["tab_id"]))
    title = target.get("title", "")
    before = sum(1 for t in r.get("tabs", []) if t.get("title") == title)
    band = None
    b = target.get("bounds")
    if b and len(b) == 4:
        band = int(b[3]) + 4
    pressed = bridge.close_tab_item(handle, title, band_bottom=band)
    if not pressed.get("success"):
        # A COM call into Chrome's tab strip can fail once while the strip redraws (a
        # tab whose title just changed); the second press closed it (2026-10-18).
        _time.sleep(1.0)
        pressed = bridge.close_tab_item(handle, title, band_bottom=band)
    if not pressed.get("success"):
        return _err("close_named_tab", pressed.get("error", "close_failed"),
                    "我找到那個分頁了，但按不到它的關閉鈕，所以沒有關。")
    for _ in range(10):
        _time.sleep(0.25)
        after = tab_strip_reader.read_tabs(handle)
        if sum(1 for t in after.get("tabs", []) if t.get("title") == title) < before:
            return {"success": True, "action": "close_named_tab", "closed": title, "verified": True}
    return {**_err("close_named_tab", "close_not_verified",
                   "按了關閉，但分頁看起來還在。"), "closed": "", "title": title}


def _close_tab_by_identity(handle: str, tab_id: str) -> dict:
    """Close ONE tab by its own identity, in whichever window of the browser holds it,
    and check that identity is gone from the strip (whatever the tab was called)."""
    import time as _time

    from app.browser import tab_strip_reader
    from app.browser import windows_uia_bridge as bridge

    def holds(window: str) -> Optional[dict]:
        try:
            tabs = tab_strip_reader.read_tabs(window).get("tabs", [])
        except Exception:  # noqa: BLE001
            return None
        return next((t for t in tabs if str(t.get("tab_id") or "") == tab_id), None)

    remembered = str((_OPENED_TABS.get(tab_id) or {}).get("window") or "")
    windows = [w for w in dict.fromkeys([remembered, str(handle)] + list(_other_browser_windows(handle))) if w]
    where, tab = next(((w, t) for w in windows if (t := holds(w)) is not None), ("", None))
    if tab is None:
        _OPENED_TABS.pop(tab_id, None)
        return {**_err("close_named_tab", "tab_not_found", "那個分頁已經不在了（瀏覽器的每個視窗都看過了）。"),
                "already_gone": True}
    if tab.get("protected"):
        return _err("close_named_tab", "protected_tab", "那是小言自己的控制分頁，不會關。")
    pressed = bridge.close_tab_item(where, "", tab_id=tab_id)
    if not pressed.get("success"):
        _time.sleep(1.0)                    # the strip may be redrawing (a title just changed)
        pressed = bridge.close_tab_item(where, "", tab_id=tab_id)
    if not pressed.get("success"):
        return _err("close_named_tab", pressed.get("error", "close_failed"),
                    "我找到那個分頁了，但按不到它的關閉鈕，所以沒有關。")
    for _ in range(10):
        _time.sleep(0.25)
        if holds(where) is None:
            _OPENED_TABS.pop(tab_id, None)
            return {"success": True, "action": "close_named_tab", "closed": tab.get("title", ""),
                    "verified": True, "by": "tab_identity"}
    return {**_err("close_named_tab", "close_not_verified", "按了關閉，但分頁看起來還在。"),
            "closed": "", "title": tab.get("title", "")}


def _close_every(handle: str, found: list, tabs: list) -> dict:
    """「把剛剛開的地圖分頁都關掉」: every matching tab, one at a time, each confirmed
    gone by reading the tab strip again (identical titles go one by one)."""
    import time as _time

    from app.browser import tab_strip_reader
    from app.browser import windows_uia_bridge as bridge

    closed, failed = [], []
    for target in found:
        title = target.get("title", "")
        before = sum(1 for t in tab_strip_reader.read_tabs(handle).get("tabs", []) if t.get("title") == title)
        b = target.get("bounds")
        band = (int(b[3]) + 4) if b and len(b) == 4 else None
        pressed = bridge.close_tab_item(handle, title, first_of_same=True, band_bottom=band)
        if not pressed.get("success"):
            # The strip redraws after every close and a COM call into it can fail for a
            # moment: the single-tab path retried, this one did not, and 「把YouTube都關閉」
            # stopped half way twice (owner's log, 2026-11-05).
            _time.sleep(1.0)
            pressed = bridge.close_tab_item(handle, title, first_of_same=True, band_bottom=band)
        gone = False
        if pressed.get("success"):
            for _ in range(10):
                _time.sleep(0.25)
                now = sum(1 for t in tab_strip_reader.read_tabs(handle).get("tabs", []) if t.get("title") == title)
                if now < before:
                    gone = True
                    break
        (closed if gone else failed).append(title)
    if not closed:
        return _err("close_named_tab", "close_not_verified", "按了關閉，但那些分頁看起來都還在。")
    return {"success": True, "action": "close_named_tab", "closed": "、".join(closed),
            "closed_count": len(closed), "not_closed": failed, "verified": not failed}


def _switch_tab(handle: str, payload: dict) -> dict:
    """Switch to a tab found by the tab-strip reader. If the tab has UIA bounds we
    click it; otherwise we use Chrome/Edge's Ctrl+<n> shortcut by index. The 小言AI
    control tab is never switched away to be overwritten (it's just selected)."""
    from app.browser import existing_browser_executor as uia_exec
    from app.browser import tab_strip_reader

    r = tab_strip_reader.read_tabs(handle)
    tabs = r.get("tabs", [])
    ref = payload.get("tab_ref", "")
    idx = payload.get("index")
    domain = (payload.get("probable_domain") or payload.get("domain") or "").lower()
    target = None
    if ref:
        target = next((t for t in tabs if t.get("tab_ref") == ref), None)
    if target is None and domain:
        matching = [t for t in tabs if domain in (t.get("probable_domain") or "")]
        if len(matching) > 1:
            # Two tabs of that site: which one is not known; it took the first (UIA identity
            # fix, 2026-11-28).
            return _err("switch_tab", "ambiguous_tab",
                        f"有 {len(matching)} 個這個網站的分頁，要指定是哪一個（tab_ref 或 index）。")
        target = matching[0] if matching else None
    if target is None and isinstance(idx, int) and 0 <= idx < len(tabs):
        target = tabs[idx]
    if target is None:
        return _err("switch_tab", "tab_not_found", "找不到要切換的分頁，我先重新看一次分頁列。")
    if not uia_exec.focus(handle).get("foreground"):
        return _err("switch_tab", "browser_not_foreground", "瀏覽器沒有在最前面，我沒有點分頁。")
    b = target.get("bounds")
    if b and len(b) == 4:
        from app.desktop import input_controller
        clicked = input_controller.click_screen(int((b[0] + b[2]) / 2), int((b[1] + b[3]) / 2),
                                                expect_window=handle)
        if not clicked.get("success"):
            return _err("switch_tab", clicked.get("reason") or "click_failed",
                        "分頁那個位置被別的視窗蓋住，我沒有點。")
        return _switched(handle, target, "click")
    # No bounds: the index shortcut Ctrl+<n>, only from a FULL tab list - from a partial
    # one (just the active tab) Ctrl+1 jumped to the window's first tab.
    pos = tabs.index(target) + 1
    if r.get("full") and 1 <= pos <= 8:
        uia_exec.press(f"Ctrl+{pos}")
        return _switched(handle, target, f"ctrl+{pos}")
    return _err("switch_tab", "switch_unsupported", "目前無法精確切換到該分頁。")


def _switched(handle: str, target: dict, method: str) -> dict:
    """What the window shows after the switch is the evidence - echoing the requested
    title back was reported as verified even when another tab came up."""
    from app.browser import existing_browser_executor as uia_exec

    wanted = str(target.get("title") or "").strip()
    shown = ""
    for _ in range(6):
        time.sleep(0.25)
        shown = str(uia_exec.verify_foreground(handle).get("window_title") or "")
        if wanted and wanted in shown:
            break
    return {"success": True, "action": "switch_tab", "switched_to": wanted, "method": method,
            "title": shown, "verified": bool(wanted and wanted in shown)}


def _find_candidates_uia(handle: str, payload: dict) -> dict:
    """Build a REAL candidate_pool from the live page via accessibility (UIA → MSAA →
    keyboard), so the model/controller can select+click a result instead of
    re-searching (開發指令: 低資源本機瀏覽器). Honest empty pool falls through to
    Vision; never a mock."""
    from app.browser import web_candidates

    pool = web_candidates.build_pool(handle, query=payload.get("query", ""),
                                     intent=payload.get("intent", "play_media"))
    if not pool.get("available"):
        # last resort: CPU/remote vision (honest if no provider) — never fabricate.
        vobs = _vision_observe(payload.get("goal", "") or payload.get("query", ""))
        if vobs.get("success") and vobs.get("clickable_targets"):
            vcands = [{"candidate_id": t.get("id"), "ref": t.get("id"),
                       "name": t.get("label", ""), "text": t.get("label", ""),
                       "href": "", "role": t.get("role", "link"),
                       "visible": t.get("visible", True), "in_viewport": True,
                       "enabled": True, "is_ad_like": t.get("is_ad", False),
                       "clickable_point": None, "bounds": t.get("bounds")}
                      for t in vobs["clickable_targets"]]
            _CANDIDATES.update(revision=int(_CANDIDATES["revision"]) + 1,
                               by_id={c["candidate_id"]: c for c in vcands}, ranked=vcands,
                               source="vision", confidence=0.0, needs_clarification=True,
                               query=payload.get("query", ""))
            return {"success": True, "action": "find_candidates", "candidates": vcands,
                    "count": len(vcands), "revision": _CANDIDATES["revision"], "source": "vision"}
        return _err("find_candidates", "no_candidates",
                    "我已用無障礙資訊與畫面理解找過，目前頁面上沒有可用的結果可點。",
                    reason=pool.get("reason"))
    ranked_by_id = {c.get("candidate_id"): c for c in pool.get("ranked", [])}
    candidates = [{**c, **ranked_by_id.get(c.get("candidate_id"), {})}
                  for c in pool["candidates"]]
    _CANDIDATES.update(revision=int(_CANDIDATES["revision"]) + 1,
                       by_id={c["candidate_id"]: c for c in candidates},
                       ranked=pool["ranked"], source=pool.get("source", ""),
                       confidence=pool.get("confidence", 0.0),
                       needs_clarification=pool.get("needs_clarification", False),
                       query=payload.get("query", ""))
    return {"success": True, "action": "find_candidates", "candidates": candidates,
            "count": pool["count"], "revision": _CANDIDATES["revision"],
            "source": pool.get("source", ""), "confidence": pool.get("confidence", 0.0)}


def _candidate_observation() -> dict:
    confidence = float(_CANDIDATES.get("confidence", 0.0) or 0.0)
    needs_clarification = bool(_CANDIDATES.get("needs_clarification", False))
    decision = "ready" if confidence >= 0.72 and not needs_clarification else (
        "cautious" if confidence >= 0.5 and not needs_clarification else "retry")
    return {"available": bool(_CANDIDATES.get("by_id")),
            "perception_confidence": confidence,
            "perception_decision": decision, "perception_conflicts": [],
            "preferred_action_source": "uia", "source_scores": {"uia": confidence}}


def _action_gate_error(observation: dict, target: dict, *, goal: str,
                       source: str, action: str, chosen_from_read: bool = False) -> Optional[dict]:
    from app.browser import action_confidence_gate

    verdict = action_confidence_gate.evaluate(
        observation, target, goal=goal, requested_source=source, chosen_from_read=chosen_from_read)
    if verdict["allowed"]:
        return None
    return _err(action, "perception_gate_blocked",
                "The observed target is not reliable enough to click. Take a fresh snapshot.",
                reason=verdict["reason"], needs_new_snapshot=True,
                perception_confidence=observation.get("perception_confidence", 0.0))


def _can_confirm_focus() -> bool:
    """Can we tell which element has keyboard focus? Without this, pressing Enter
    in someone's browser is a blind side effect - it could submit a form they never
    asked to send."""
    try:
        from app.browser import windows_uia_bridge

        return bool(windows_uia_bridge.comtypes_available())
    except Exception:  # noqa: BLE001
        return False


def _page_names(handle: str) -> frozenset | None:
    """What the page shows, as (role, name) pairs - None when it cannot be read.

    A dialog opened in the page (YouTube's 「上傳影片」 window, a menu, a form step)
    leaves the window title as it was; judged by the title alone such a click read as
    「nothing happened」 and the recovery ladder clicked again."""
    try:
        from app.browser import windows_uia_bridge as bridge

        r = bridge._read_uia_document_tree(handle, max_elements=300)
    except Exception:  # noqa: BLE001 - unreadable is "no evidence", never a crash
        return None
    if not r.get("available"):
        return None
    # Each repeat counted (the second 「問題」 field is its own entry): as a plain set, a
    # form's 「新增問題」 added nothing new and every working click read as none.
    seen: dict = {}
    out = []
    for e in r.get("elements") or []:
        pair = (str(e.get("role") or "").lower(), str(e.get("name") or ""))
        seen[pair] = seen.get(pair, 0) + 1
        out.append((*pair, seen[pair]))
    return frozenset(out)


# A field appearing or going is the page answering a click; a tooltip is never one.
_FIELD_ROLES = frozenset({"edit", "textbox", "combobox", "list", "listbox", "checkbox", "radio",
                          "radiobutton", "slider", "spinner", "document"})


def _page_changed(before: frozenset | None, after: frozenset | None, *,
                  new_words_count: bool = False) -> bool:
    """Something opened or went: a dialog, a menu, a new step, a field added or removed.
    A hover tooltip adds a name or two and is not a change - it made a click that opened
    nothing read as one.

    `new_words_count`: the control was pressed through accessibility (no pointer went over
    it, so no tooltip): a line of words that was not on the page before is the page
    answering - 「已建立：…」, 「已儲存」, 「請填寫必填欄位」. Read as nothing, such a press
    waited ten seconds and was then pressed again by the recovery clicks (live, 2026-11-10)."""
    if before is None or after is None:
        return False
    added, gone = after - before, before - after
    if len(added) >= 3 or len(gone) >= 5:
        return True
    if new_words_count:
        # Pressed through accessibility no tooltip comes up, so words the page did not show
        # anywhere before are the page answering - a status line replaced (「就緒」 ->
        # 「已完成」, three characters, read as nothing in the held-out run, 2026-11-30) counts
        # as much as a long notice. A name already on the page (a button's own label exposed
        # again as text) is not new words.
        shown = {"".join(str(e[1]).split()) for e in before}
        if any(_says_something(e) and "".join(str(e[1]).split()) not in shown for e in added):
            return True
    return any(e[0] in _FIELD_ROLES for e in added | gone)


def _says_something(entry) -> bool:
    role, name = str(entry[0]), "".join(str(entry[1]).split())
    return role not in ("tooltip",) and len(name) >= 2


class _VisibleClickOps:
    """The window operations behind visible_click_recovery, on a real window."""

    def __init__(self, handle: str, candidate: dict, title_before: str,
                 names_before: frozenset | None = None) -> None:
        self.handle = handle
        self.candidate = candidate
        self.before = title_before
        self.names_before = names_before

    def _title(self) -> str:
        from app.browser import existing_browser_executor as uia_exec

        return uia_exec.verify_foreground(self.handle).get("window_title", "") or ""

    def _changed(self, *, wait_s: float = 2.0) -> bool:
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            time.sleep(0.4)
            title = self._title()
            if title and title != self.before:
                return True
            if self.names_before is not None and _page_changed(self.names_before,
                                                               _page_names(self.handle)):
                return True
        return False

    def _click(self, point) -> bool:
        from app.desktop import input_controller

        return bool(input_controller.click_screen(int(point[0]), int(point[1]),
                                                  expect_window=self.handle).get("success"))

    def execute_step(self, step: str) -> dict:
        from app.browser import existing_browser_executor as uia_exec
        from app.browser import visible_click_recovery as vcr

        point = self.candidate.get("clickable_point")
        if step == vcr.SETTLE_AND_RECHECK:
            # No new action: the page may simply have been slower than the first look.
            return {"executed": False, "verified": self._changed(wait_s=3.0),
                    "evidence": ["title_changed_after_settling"]}
        if step == vcr.SCROLL_INTO_VIEW:
            # Scrolling moves the page under the old coordinates: the click that followed
            # landed on whatever had moved there, and any change counted as success.
            # Every later step would use stale positions too - the page has to be read
            # again, which is the model's next step.
            return {"executed": False, "verified": False, "note": "positions_move_when_scrolled",
                    "needs_new_snapshot": True}
        if step == vcr.OFFSET_CLICK:
            # An overlay over the centre of a wide control still leaves its edges.
            bounds = self.candidate.get("bounds") or []
            if len(bounds) != 4:
                return {"executed": False, "verified": False, "note": "no_bounds"}
            from app.browser import point_check

            if not point_check.still_there(self.handle, self.candidate).get("ok"):
                # Something lies over it (or it is gone): a click beside the cover lands on
                # what the page shows there now, not on a confirmed control (UIA identity
                # fix, 2026-11-28).
                return {"executed": False, "verified": False, "note": "target_not_confirmed"}
            left, top, right, bottom = bounds
            offset = (int(left + (right - left) * 0.25), int((top + bottom) / 2))
            if not self._click(offset):
                return {"executed": False, "verified": False, "note": "point_covered_by_other_window"}
            return {"executed": True, "verified": self._changed(),
                    "evidence": ["clicked_off_centre"]}
        if step == vcr.KEYBOARD_ACTIVATE:
            from app.browser import windows_uia_bridge

            focused = windows_uia_bridge.focused_value(self.handle)
            name = str(self.candidate.get("name") or "").strip()
            # The focused control's NAME (a button's value is usually empty, and an empty
            # value passed the old check, so Enter went to whatever had focus).
            seen = str(focused.get("name") or "").strip()
            if (not focused.get("available") or not name or not seen
                    or (name not in seen and seen not in name)):
                # Not demonstrably on the control we meant: a blind Enter here could
                # send a form. Refuse rather than guess.
                return {"executed": False, "verified": False,
                        "note": "focus_not_confirmed_on_target"}
            uia_exec.press("Enter")
            return {"executed": True, "verified": self._changed(),
                    "evidence": ["keyboard_activated"]}
        return {"executed": False, "verified": False, "note": "unknown_step"}


def _plain_page_read(handle: str) -> dict | None:
    """Whatever accessibility lists on the page, operable or not, in a snapshot's shape -
    for a check that only needs to know what is (still) there. None when nothing is read."""
    try:
        from app.browser import windows_uia_bridge as bridge

        els = bridge.page_elements_for_window(str(handle), attempts=2, settle_s=0.3).get("elements") or []
    except Exception:  # noqa: BLE001
        return None
    if not els:
        return None
    listed = [{"ref": e.get("ref"), "role": str(e.get("role") or "").lower(), "name": str(e.get("name") or ""),
               "value": e.get("value"), "bounds": e.get("bounds"), "enabled": e.get("enabled", True)}
              for e in els if e.get("ref")]
    return {"success": True, "action": "snapshot", "source": "uia_plain", "revision": _OBS.get("revision"),
            "groups": {"other": listed}, "relevant_elements_count": 0}


def _inspect_dialogs_uia(handle: str) -> dict:
    """What stands in the way on the page, read through accessibility: dialog windows the
    page opened, and what the obstruction detector names (a cookie banner, a sign-in wall,
    a confirmation). It answered needs_richer_page_access in the owner's browser, which
    counted as a failed step and ended a finished form job 「部分完成」 (live, 2026-11-12)."""
    from app.browser import obstruction_detector as od
    from app.browser import windows_uia_bridge as bridge

    read = bridge.page_elements_for_window(str(handle), attempts=2, settle_s=0.3)
    els = read.get("elements") or []
    if not els:
        return _err("inspect_dialogs", "page_understanding_unavailable",
                    "這一頁現在讀不到內容，看不出有沒有擋住操作的視窗；先重新看一次頁面。")
    dialogs = [{"name": str(e.get("name") or ""), "ref": e.get("ref")} for e in els
               if str(e.get("role") or "").lower() in ("window", "dialog", "alertdialog") and e.get("visible", True)]
    found = od.detect([{"label": e.get("name", ""), "role": e.get("role", ""),
                        "clickable_point": e.get("clickable_point")} for e in els])
    kinds = [str(k) for k in (found.get("obstructions") or [])] if found.get("present") else []
    cookie = [k for k in kinds if "cookie" in k.lower()]
    confirm = [k for k in kinds if "confirmation" in k.lower()]
    other = [k for k in kinds if k not in cookie and k not in confirm]
    return {"success": True, "action": "inspect_dialogs", "browser_permission_prompts": [],
            "page_dialogs": dialogs, "modals": dialogs, "overlays": [{"kind": k} for k in other],
            "confirmation_dialogs": [{"kind": k} for k in confirm],
            "cookie_banners": [{"kind": k} for k in cookie],
            "needs_user_attention": bool(found.get("needs_user_attention")), "reason": found.get("reason", "")}


_OPENS_OR_GOES = frozenset({"link", "hyperlink", "tab", "tabitem", "menuitem", "treeitem"})


def _harmless_to_press_again(cand: dict) -> bool:
    return str(cand.get("role") or "").lower() in _OPENS_OR_GOES


# A press through accessibility that was accepted and changed nothing may be followed by ONE
# checked real click (2026-12-07; Facebook's category list ignores Invoke and takes the mouse).
# Only for kinds of control whose second activation cannot do a second thing - choosing an
# item that is already chosen leaves it chosen - and never by kind alone: the control's own
# name must not say it sends, publishes, creates, deletes, pays or confirms anything. A
# checkbox is not here (a second press undoes the first), nor a button or a link.
_SAFE_TO_CLICK_AGAIN = frozenset({"listitem", "option", "radio", "tabitem", "treeitem", "menuitem"})
_RISKY_NAME_RE = re.compile(
    r"付款|結帳|購買|下單|訂購|刪除|移除|捨棄|丟棄|清除|發佈|發布|發文|分享|轉發|送出|提交|傳送|寄出|確認|確定|"
    r"建立|新增|上傳|登出|封鎖|檢舉|追蹤|退出|離開|取消訂閱|"
    r"\b(?:pay|buy|order|checkout|delete|remove|discard|clear|publish|post|share|submit|send|confirm|create|"
    r"upload|log ?out|sign ?out|block|report|follow|leave|unsubscribe)\b", re.I)
SETTLE_BEFORE_CLICK_AGAIN_S = 1.0       # one more quiet look before deciding Invoke did nothing


def _why_not_click_again(cand: dict, payload: dict) -> str:
    """'' when this control may get one checked real click after an Invoke that changed
    nothing; otherwise why not. Decided per control - its kind AND its own name - never by
    the site alone."""
    role = str(cand.get("role") or "").lower()
    if role not in _SAFE_TO_CLICK_AGAIN:
        return "not_a_control_safe_to_press_twice"
    if payload.get("outward"):
        return "outward_press"
    from app.browser import page_element as _pe

    name = " ".join(_pe.name_of(cand).split())
    if not name:
        return "unnamed_control"
    try:
        from app.agent import safety
        from app.browser import commit_action
        from app.safety import outward_controls

        if outward_controls.kind_of(name, role) or commit_action.is_destructive(name) or safety.commit_word(name):
            return "risky_name"
    except Exception:  # noqa: BLE001 - not knowing whether it is risky is a no
        return "risk_unknown"
    if _RISKY_NAME_RE.search(name):
        return "risky_name"
    return ""


def _press_way_key(handle: str, cand: dict, container: str) -> str:
    """Where this press is kept in press_ways: the site in the window's address bar, the
    control's kind and the kind of what holds it ('' when the site cannot be read)."""
    from app.browser import press_ways

    try:
        from app.browser import windows_uia_bridge as _bridge

        site = press_ways.site_of(_bridge.address_bar_url(handle).get("url") or "")
    except Exception:  # noqa: BLE001
        site = ""
    return press_ways.key_for(site, str(cand.get("role") or ""), container)


def _own_state_now(handle: str, cand: dict, payload: dict) -> dict | None:
    from app.browser import page_element as _pe
    from app.browser import windows_uia_bridge as _bridge

    seen = _bridge.page_element_state(handle, name=_pe.name_of(cand), role=_pe.role_of(cand),
                                      bounds=cand.get("bounds"), moved_ok=bool(payload.get("relocate")),
                                      automation_id=_pe.automation_id_of(cand), runtime_id=_pe.runtime_id_of(cand))
    return seen if seen.get("ok") else None


def _click_again_for_real(handle: str, cand: dict, payload: dict, names_before, state_before: dict,
                          title_before: str) -> dict:
    """After an Invoke that was accepted and showed nothing: ONE checked real click - only once
    it is shown that the Invoke did nothing (one more quiet look: the page the same as before
    the press and not still changing, the window title the same, the control still there with
    its own state unchanged). A late effect of the Invoke is never pressed over.
    Returns {late_effect} | {refused: why} | {clicked, changed, after, why}."""
    from app.browser import existing_browser_executor as uia_exec
    from app.browser import page_element as _pe
    from app.browser import windows_uia_bridge as _bridge

    time.sleep(SETTLE_BEFORE_CLICK_AGAIN_S)
    first = _page_names(handle)
    if first is None:
        return {"refused": "page_not_readable"}
    if _page_changed(names_before, first, new_words_count=True):
        return {"late_effect": "page_changed"}
    title = uia_exec.verify_foreground(handle).get("window_title", "")
    if title and title_before and title != title_before:
        return {"late_effect": "title_changed"}
    now = _own_state_now(handle, cand, payload)
    if now is None:
        return {"refused": "control_not_found_again"}       # gone or changed: maybe the Invoke's doing
    if (now.get("state") or {}) != (state_before or {}):
        return {"late_effect": "control_state_changed"}
    time.sleep(0.25)
    second = _page_names(handle)
    if second is None or second != first:
        return {"refused": "page_still_changing"}
    clicked = _bridge.real_click_page_element(
        handle, name=_pe.name_of(cand), role=_pe.role_of(cand), bounds=cand.get("bounds"),
        moved_ok=bool(payload.get("relocate")), automation_id=_pe.automation_id_of(cand),
        runtime_id=_pe.runtime_id_of(cand))
    if not clicked.get("success"):
        return {"refused": clicked.get("why") or clicked.get("error") or "not_clicked",
                "reason": clicked.get("reason")}
    after = title_before
    for gap in (0.25, 0.25, 0.5, 0.5, 0.5, 0.5, 0.5):
        time.sleep(gap)
        after = uia_exec.verify_foreground(handle).get("window_title", "") or after
        if after and title_before and after != title_before:
            return {"clicked": True, "changed": True, "after": after, "why": "title_changed"}
        if _page_changed(names_before, _page_names(handle), new_words_count=True):
            return {"clicked": True, "changed": True, "after": after, "why": "page_content_changed"}
        latest = _own_state_now(handle, cand, payload)
        if latest is not None and (latest.get("state") or {}) != (state_before or {}):
            return {"clicked": True, "changed": True, "after": after, "why": "control_state_changed"}
    return {"clicked": True, "changed": False, "after": after, "why": "no_effect"}


def _note_press_way(key: str, pressed_by: str, changed: bool, dpi: int | None) -> None:
    """What this press showed about how the control takes a press. Refusals and presses whose
    effect is unknown teach nothing."""
    from app.browser import press_ways

    if not key:
        return
    if pressed_by == "uia_invoke" and changed:
        press_ways.note(key, press_ways.INVOKE_OK)
    elif pressed_by == "mouse_after_invoke":
        if changed:
            press_ways.note(key, press_ways.INVOKE_IGNORED)
            press_ways.note(key, press_ways.MOUSE_OK, dpi=dpi)
        else:
            press_ways.note(key, press_ways.MOUSE_NO_EFFECT)
    elif pressed_by == "mouse_known_way":
        press_ways.note(key, press_ways.MOUSE_OK if changed else press_ways.MOUSE_NO_EFFECT,
                        dpi=dpi if changed else None)


def _window_dpi(handle: str) -> int | None:
    try:
        from app.desktop import dpi_scaling

        return int(dpi_scaling.dpi_for_window(int(handle)))
    except Exception:  # noqa: BLE001
        return None


_QUICK_LOOK_S = 0.6
_FIELD_ROLES_CLICKED = frozenset({"edit", "textbox", "searchbox", "combobox"})


def _cursor_went_into(handle: str, cand: dict) -> bool:
    """Is the keyboard's cursor now in the field that was clicked (an editable control of
    that name, in this window)?"""
    try:
        from app.browser import windows_uia_bridge as _bridge

        focus = _bridge.focused_value(handle)
    except Exception:  # noqa: BLE001 - not knowing is not evidence
        return False
    if not (focus.get("available") and focus.get("editable")):
        return False
    wanted = str(cand.get("name") or cand.get("label") or "").strip()
    if wanted and str(focus.get("name") or "").strip() != wanted:
        return False
    # The same NAME is not the same field: with the cursor still in the first 「問題」, a
    # click on the second that did not land read as landed, and the next typing replaced
    # the first one's words. The field that has the cursor has to be where the click went.
    at, box = focus.get("bounds"), cand.get("bounds")
    if not (isinstance(at, (list, tuple)) and isinstance(box, (list, tuple)) and len(at) == len(box) == 4):
        return False
    cx, cy = (at[0] + at[2]) / 2.0, (at[1] + at[3]) / 2.0
    return box[0] - 6 <= cx <= box[2] + 6 and box[1] - 6 <= cy <= box[3] + 6


def _click_accessibility_candidate(handle: str, cand: dict, payload: dict,
                                   observation: dict | None = None) -> dict:
    """Click a REAL accessibility candidate by its clickable screen point (DPI-mapped),
    then verify a page change. Site-agnostic; no hard-coded coordinates."""
    from app.browser import existing_browser_executor as uia_exec
    from app.desktop import input_controller

    pt = cand.get("clickable_point")
    of_the_page = cand.get("source") == "uia" or str(cand.get("ref") or "").startswith("page:")
    if not pt and not of_the_page:
        return _err("act_by_ref", "no_click_point", "The candidate has no usable click point.")
    gate_error = _action_gate_error(
        observation or _candidate_observation(), cand,
        goal=payload.get("goal", "") or _CANDIDATES.get("query", ""),
        source="uia", action="act_by_ref", chosen_from_read=bool(observation and observation.get("chosen_from_read")))
    if gate_error:
        return gate_error
    uia_exec.focus(handle)
    before = uia_exec.verify_foreground(handle).get("window_title", "")
    read_started = time.monotonic()
    names_before = _page_names(handle)
    # How long one look at the page takes decides how often the click's effect is looked for.
    quick_looks = (time.monotonic() - read_started) < _QUICK_LOOK_S
    # The page read twice before the press: what changes by itself (a clock, a ticker, a
    # rotating notice) is never taken for the press's effect (2026-11-30, v4).
    view_before = _page_view(handle)
    volatile: list = []
    if view_before is not None:
        time.sleep(BASELINE_GAP_S)
        second = _page_view(handle)
        if second is not None:
            volatile = _pa.volatile_boxes(view_before, second)
            view_before = second
    # A control that may get one checked real click after an Invoke that changed nothing: its
    # own state is read first, so a change of that state counts as the press's effect.
    may_click_again = bool(of_the_page and pt) and not _why_not_click_again(cand, payload)
    state_before: dict = {}
    way_key = ""
    if may_click_again:
        seen = _own_state_now(handle, cand, payload)
        if seen is None:
            may_click_again = False
        else:
            state_before = seen.get("state") or {}
            way_key = _press_way_key(handle, cand, seen.get("container") or "")
    pressed_at = time.monotonic()
    pressed_by = "mouse"
    known_way: dict = {}
    if may_click_again and way_key:
        from app.browser import press_ways

        if press_ways.prefers_real_click(way_key):
            # Invoke has been ignored on this kind of control here: the checked real click
            # first (all its checks run; a refusal leaves the ordinary press below).
            from app.browser import page_element as _pe
            from app.browser import windows_uia_bridge as _bridge

            known_way = _bridge.real_click_page_element(
                handle, name=_pe.name_of(cand), role=_pe.role_of(cand), bounds=cand.get("bounds"),
                moved_ok=bool(payload.get("relocate")), automation_id=_pe.automation_id_of(cand),
                runtime_id=_pe.runtime_id_of(cand))
            if known_way.get("success"):
                pressed_by = "mouse_known_way"
    if pressed_by == "mouse_known_way":
        pass        # clicked for real, the way known to work for this kind of control here
    elif of_the_page and not pt:
        # Read and named, but with no rectangle of its own (an option laid out through its
        # children): the one control of that name is pressed, never a guessed point.
        from app.browser import windows_uia_bridge as _bridge

        from app.browser import page_element as _pe

        pressed = _bridge.press_boxless_page_element(
            handle, name=_pe.name_of(cand), role=_pe.role_of(cand),
            automation_id=_pe.automation_id_of(cand), runtime_id=_pe.runtime_id_of(cand))
        if not pressed.get("success") and pressed.get("error") == "target_not_available":
            return _err("act_by_ref", "target_not_reachable",
                        "這個項目現在不能操作（被蓋住、在別的對話框後面，或看不出它在不在），我沒有按，也沒有改用別的方式。",
                        needs_new_snapshot=True, reason=pressed.get("reason"))
        if not pressed.get("success"):
            return _err("act_by_ref", "no_click_point",
                        "這個項目在頁面上沒有可以點的位置，用名字也找不到唯一的一個；"
                        "先重新看一次頁面，清單選項可以改用 browser_select_option 帶選項文字來選。",
                        needs_new_snapshot=True)
        pressed_by = "uia_invoke" if pressed.get("how") == "invoke" else "boxless_click"
    elif of_the_page:
        # The page's own control, pressed through accessibility: a mouse event on
        # YouTube Studio's 「上傳影片」 only hovered it. Scoped to the page content
        # and matched by name, type and position (windows_uia_bridge).
        from app.browser import page_element as _pe
        from app.browser import windows_uia_bridge as _bridge

        # Found AGAIN in the whole page as it is now, and it must be THIS control (its
        # RuntimeId; else kind, name, AutomationId and place): nothing is pressed otherwise,
        # and never by a mouse event at the read's old point - that point is where the
        # control WAS (UIA identity fix, 2026-11-28).
        invoked = _bridge.invoke_page_element(handle, name=_pe.name_of(cand), role=_pe.role_of(cand),
                                              bounds=cand.get("bounds"),
                                              moved_ok=bool(payload.get("relocate")),
                                              automation_id=_pe.automation_id_of(cand),
                                              runtime_id=_pe.runtime_id_of(cand))
        if invoked.get("success"):
            pressed_by = "uia_invoke"
        elif invoked.get("error") == "target_not_available":
            # Covered, behind an open dialog, off screen, disabled, or not knowable: not
            # pressed - and never clicked at a point instead (2026-11-30, G6).
            return _err("act_by_ref", "target_not_reachable",
                        "這個控制項現在不能操作（被蓋住、在別的對話框後面，或看不出它在不在），我沒有按，也沒有改用別的方式；先重新看一次頁面。",
                        needs_new_snapshot=True, reason=invoked.get("reason"),
                        on_top=invoked.get("on_top"), blocked_by=invoked.get("by"))
        elif invoked.get("error") == "not_invokable" and invoked.get("point"):
            # The very control, confirmed, with no Invoke of its own (a div that listens for
            # the mouse): clicked where it is NOW, and only when it is what lies on top there.
            top = _bridge.what_is_on_top(handle, invoked.get("bounds"), _pe.name_of(cand),
                                         runtime_id=str(invoked.get("runtime_id") or ""))
            if top.get("state") != "clear":
                return _err("act_by_ref", "target_not_reachable",
                            "這個控制項現在被別的東西蓋住，或看不出最上層是不是它，我沒有點；先重新看一次頁面。",
                            needs_new_snapshot=True, on_top=top)
            pt = list(invoked["point"])
            cand = {**cand, "bounds": invoked.get("bounds"), "clickable_point": pt}
        elif invoked.get("error") in ("ambiguous_page_element",):
            return _err("act_by_ref", "ambiguous_element",
                        "頁面上符合這個控制項的不只一個，我沒有點；先重新看一次頁面再指定。",
                        needs_new_snapshot=True)
        else:
            # Gone, changed, moved, or not knowable: the read's point may now be something
            # else. Never clicked there.
            return _err("act_by_ref", "stale_element_ref",
                        "這個控制項在頁面上已經找不到原本那一個（可能已經變動），我沒有點；先重新看一次頁面。",
                        needs_new_snapshot=True, reason=invoked.get("error"))
    elif payload.get("relocate"):
        return _err("act_by_ref", "stale_element_ref",
                    "頁面變動過，這個目標不能再用舊的位置點；先重新看一次頁面。", needs_new_snapshot=True)
    else:
        # A candidate from another reading (links found by name, MSAA, the focus walk): a
        # point on the page as it was. Clicked only when what lies on top there now is that
        # candidate - by its name; one with no name cannot be confirmed and is not clicked.
        from app.browser import page_element as _pe
        from app.browser import windows_uia_bridge as _bridge

        cname = _pe.name_of(cand)
        top = (_bridge.what_is_on_top(handle, cand.get("bounds"), cname)
               if cname else {"state": "unknown", "reason": "no_name_to_confirm"})
        if top.get("state") == "clear" and _bridge.dialog_blocks_box(handle, cand.get("bounds")):
            top = {"state": "covered", "reason": "blocked_by_dialog"}
        if top.get("state") != "clear":
            return _err("act_by_ref", "target_not_reachable",
                        "這個目標現在無法確認還在原處（或被蓋住），我沒有點；先重新找一次。",
                        needs_new_snapshot=True, on_top=top)
    if pressed_by == "mouse":
        clicked = input_controller.click_screen(int(pt[0]), int(pt[1]), expect_window=handle)
        if not clicked.get("success"):
            return _err("act_by_ref", clicked.get("reason") or "click_failed",
                        "要點的位置被別的視窗蓋住了，我沒有點；先把瀏覽器移到前面再試。")
    # Navigation (page load + title update) can take longer than a single short sleep,
    # so poll for the change over a bounded window instead of reading once too early —
    # otherwise a click that really DID navigate is wrongly reported unverified.
    after = before
    changed = False
    content_changed = False
    cursor_in = False
    is_field = str(cand.get("role") or "").lower() in _FIELD_ROLES_CLICKED
    # Up to ~4 s. A look at the page used to cost seconds, so the page was compared only
    # three times and the first look came a second after the click; with a quick read it
    # is looked at every time, the first a quarter of a second in (a click that worked
    # was reported after 1.8-2.3 s; one that changed nothing visible took 10-12 s).
    gaps = (0.25, 0.25, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5) if quick_looks else (0.5,) * 8
    for attempt, gap in enumerate(gaps):
        time.sleep(gap)
        after = uia_exec.verify_foreground(handle).get("window_title", "") or after
        if after and after != before:
            changed = True
            break
        if is_field and _cursor_went_into(handle, cand):
            # Clicking into a field changes nothing on the page: the cursor being in it
            # is the effect. Read as 「nothing happened」, such a click waited four
            # seconds and was then clicked again by the recovery ladder.
            changed = cursor_in = True
            break
        if (quick_looks or attempt in (1, 3, 6)) and _page_changed(
                names_before, _page_names(handle), new_words_count=pressed_by == "uia_invoke"):
            changed = content_changed = True
            break
    state_changed = False
    if not changed and may_click_again:
        # The control's own state (chosen / opened) is its effect too, when the page around it
        # reads the same.
        now = _own_state_now(handle, cand, payload)
        if now is not None and (now.get("state") or {}) != state_before:
            changed = state_changed = True
    clicked_again: dict = {}
    if not changed and pressed_by == "uia_invoke" and may_click_again:
        clicked_again = _click_again_for_real(handle, cand, payload, names_before, state_before, before)
        if clicked_again.get("late_effect"):
            changed = True
            state_changed = clicked_again["late_effect"] == "control_state_changed"
            content_changed = clicked_again["late_effect"] == "page_changed"
        elif clicked_again.get("clicked"):
            pressed_by = "mouse_after_invoke"
            changed = bool(clicked_again.get("changed"))
            after = clicked_again.get("after") or after
            state_changed = clicked_again.get("why") == "control_state_changed"
            content_changed = clicked_again.get("why") == "page_content_changed"
    recovery = {}
    if not changed and not payload.get("relocate") and not payload.get("outward") and pt and not clicked_again and (
            pressed_by == "mouse" or (pressed_by == "uia_invoke" and _harmless_to_press_again(cand))):
        # (A relocated press has no trustworthy old point to recover at.)
        # (A button pressed through accessibility was pressed. When nothing visibly changed
        # there was nothing to change: 「建立表單」 on a form already made. The ladder below
        # would click it again by other means - ten more seconds, and a second form, a
        # second question, a second order. Only what merely opens or goes somewhere - a
        # link, a tab, a menu item - keeps the ladder: pressed twice it is where it was.)
        # The click ran and nothing moved. On the bundled browser this is where the
        # recovery ladder runs; on the user's own window there was nothing, so it
        # stopped here - the gap between deciding correctly and getting it done.
        from app.browser import visible_click_recovery as vcr

        recovery = vcr.recover(
            _VisibleClickOps(handle, cand, before, names_before),
            has_bounds=bool(cand.get("bounds")),
            can_confirm_focus=_can_confirm_focus(),
            initial_error="no_effect")
        changed = bool(recovery.get("verified"))
        if changed:
            after = uia_exec.verify_foreground(handle).get("window_title", "") or after
    evidence = (["page_content_changed"] if content_changed else ["cursor_in_field"] if cursor_in
                else ["window_title_changed"] if changed else [])
    if pressed_by == "uia_invoke":
        evidence.insert(0, "uia_invoke")
    elif pressed_by == "mouse_after_invoke":
        evidence.insert(0, "real_click_after_invoke")
    elif pressed_by == "mouse_known_way":
        evidence.insert(0, "real_click_known_way")
    if state_changed:
        evidence.append("control_state_changed")
    if recovery.get("verification_evidence"):
        evidence = list(recovery["verification_evidence"])
    # What the page shows now, against before: a changed screen is not proof that the press
    # did what it was for (2026-11-30, G7: 「同步失敗」 read as 「verified」).
    added = _added_words(names_before, _page_names(handle) if changed or payload.get("expect_text") else None)
    expect = str(payload.get("expect_text") or "")
    attribution = _attributed(handle, cand, view_before, volatile, before, after, expect)
    if expect and not (attribution["matches"] or attribution["failures"]):
        # Waiting for the expected result is reading only - nothing is pressed again.
        while time.monotonic() < pressed_at + EXPECT_WAIT_S:
            time.sleep(_EXPECT_POLL_S)
            after = uia_exec.verify_foreground(handle).get("window_title", "") or after
            attribution = _attributed(handle, cand, view_before, volatile, before, after, expect)
            if attribution["matches"] or attribution["failures"]:
                break
    if attribution["matches"] and not attribution["failures"]:
        # A success shown and taken back a moment later (a delayed rejection) is a failure.
        time.sleep(SETTLE_AFTER_MATCH_S)
        settled = _attributed(handle, cand, view_before, volatile, before, after, expect)
        if settled["failures"] or settled["loose_failures"] or settled["views_available"]:
            attribution = settled
    if attribution["scope"] not in ("none", "volatile_only") and not changed:
        changed = True
    outcome = click_outcome(changed=changed, cursor_in=cursor_in, added=added,
                            title_before=before, title_after=after, expect_text=expect,
                            attribution=attribution)
    outcome = {**outcome, "dispatched": True, "path": pressed_by or "mouse",
               "confirmed": outcome["state"] == CONFIRMED_SUCCESS}
    result = {"success": True, "action": "act_by_ref",
              "resolved_by": "accessibility_candidate",
              "candidate_id": cand.get("candidate_id"), "clicked_point": pt,
              "executed": True, "verified": outcome["state"] == CONFIRMED_SUCCESS,
              "outcome": outcome, "page_changed": changed, "current_url": "",
              "verification_evidence": evidence, "title": after}
    if recovery:
        result["recovery"] = {k: recovery[k] for k in
                              ("recovered", "strategy_used", "recovery_attempts")}
    if clicked_again or known_way:
        # Which checks a second way met, for the record (never a point).
        result["second_way"] = {k: v for k, v in {
            "after_invoke": {k: clicked_again.get(k) for k in ("clicked", "changed", "refused", "late_effect", "why")
                             if clicked_again.get(k) is not None} if clicked_again else None,
            "known_way": {k: known_way.get(k) for k in ("success", "why", "error") if known_way.get(k) is not None}
            if known_way else None}.items() if v}
    if may_click_again:
        _note_press_way(way_key, pressed_by, changed, _window_dpi(handle) if changed else None)
    return result


# The states of a press (2026-11-30, G7), shared with every other page input. Only
# CONFIRMED_SUCCESS is 「verified」.
from app.browser import action_outcome as _ao  # noqa: E402
from app.browser import press_attribution as _pa  # noqa: E402
from app.browser.action_outcome import (CONFIRMED_FAILED, CONFIRMED_SUCCESS,  # noqa: E402
                                        INPUT_SENT_NO_CHANGE, STATE_CHANGED, UNCERTAIN)

_FAILURE_WORDS = re.compile(r"失敗|錯誤|無法|未能|不成功|被拒|拒絕|沒有權限|請稍後再試|發生問題|"
                            r"\b(error|failed|failure|denied|rejected|unable|cannot|couldn'?t|forbidden)\b", re.I)


def _added_words(before: frozenset | None, after: frozenset | None) -> list[str] | None:
    """The names that appeared on the page (None when it could not be read)."""
    if before is None or after is None:
        return None
    return [str(e[1]) for e in sorted(after - before) if str(e[1]).strip()]


# Pressing and waiting (v4): the expected result may show later; a success may be taken back.
BASELINE_GAP_S = 0.3          # between the two reads before a press
EXPECT_WAIT_S = 4.0           # how long after the press the expected result is looked for
_EXPECT_POLL_S = 0.3
SETTLE_AFTER_MATCH_S = 0.8    # after the expected result shows, looked at once more


def _page_view(handle: str) -> list[dict] | None:
    """The page as role / name / bounds / runtime_id - None when it cannot be read."""
    try:
        from app.browser import windows_uia_bridge as bridge

        r = bridge._read_uia_document_tree(handle, max_elements=300)
    except Exception:  # noqa: BLE001 - unreadable is "no evidence", never a crash
        return None
    if not r.get("available"):
        return None
    return [{"role": e.get("role"), "name": e.get("name"), "bounds": e.get("bounds"),
             "runtime_id": e.get("runtime_id")} for e in r.get("elements") or []]


def _attributed(handle: str, cand: dict, view_before, volatile, title_before: str, title_after: str,
                expect: str) -> dict:
    """The press's evidence, tied to the target (press_attribution)."""
    view_after = _page_view(handle) if view_before is not None else None
    available = view_before is not None and view_after is not None
    change = (_pa.changes(view_before, view_after, target=cand, volatile=volatile) if available
              else {"changed": [], "gone": [], "target_gone": False})
    ev = _pa.evidence(change, expect, title_before=title_before, title_after=title_after,
                      target_role=str(cand.get("role") or "").lower())
    return {**ev, "views_available": available}


def click_outcome(*, changed: bool, cursor_in: bool, added: list[str] | None,
                  title_before: str = "", title_after: str = "", expect_text: str = "",
                  attribution: dict | None = None) -> dict:
    """Which state a press ended in. Pure.

    With `attribution` (press_attribution.evidence of the page read before and after the
    press), only what belongs to the target counts: the expected words in the target's own
    row, its dialog or a line of the page that changed in place prove success; the same words
    in a notification that popped up elsewhere, in another record's row or inside a failure
    message do not (2026-11-30, v4). Failure words for the target are CONFIRMED_FAILED - also
    when they carry the expected words. Without attribution no word can be tied to the target,
    so the expected words never prove success."""
    want = " ".join(str(expect_text or "").split())
    if attribution is not None and not attribution.get("views_available", True) and not attribution.get("matches"):
        # Where things changed cannot be read: nothing can be tied to the target, and the
        # names alone decide (failure words fail; the expected words prove nothing).
        attribution = None
    if attribution is not None:
        m, f = attribution.get("matches") or [], attribution.get("failures") or []
        loose = attribution.get("loose_failures") or []
        scope = attribution.get("scope") or "none"
        base = {"change_scope": scope}
        if m and f:
            same = any(x is y or (x.get("rid") and x.get("rid") == y.get("rid")) for x in m for y in f)
            if same:
                return {"state": CONFIRMED_FAILED, "why": "expected_text_inside_failure_message",
                        "failure_text": str(f[0].get("name") or "")[:80], **base}
            return {"state": UNCERTAIN, "why": "success_and_failure_both_shown",
                    "failure_text": str(f[0].get("name") or "")[:80], **base}
        if f:
            return {"state": CONFIRMED_FAILED, "why": "page_reports_failure_for_target",
                    "failure_text": str(f[0].get("name") or "")[:80], **base}
        if m and loose:
            return {"state": UNCERTAIN, "why": "failure_shown_elsewhere",
                    "failure_text": str(loose[0].get("name") or "")[:80], **base}
        if m:
            return {"state": CONFIRMED_SUCCESS, "why": "expected_result_shown_for_target", "expected": want[:80], **base}
        if cursor_in:
            return {"state": CONFIRMED_SUCCESS, "why": "cursor_in_the_field", **base}
        if loose:
            return {"state": UNCERTAIN, "why": "failure_shown_elsewhere",
                    "failure_text": str(loose[0].get("name") or "")[:80], **base}
        if not attribution.get("views_available", True):
            if changed:
                return {"state": UNCERTAIN, "why": "page_unreadable_after", **base}
            return {"state": INPUT_SENT_NO_CHANGE, "why": "nothing_changed", **base}
        if scope == "volatile_only":
            return {"state": INPUT_SENT_NO_CHANGE, "why": "only_volatile_regions_changed", **base}
        if scope in ("target", "page") or changed:
            why = ("expected_text_not_attributable" if attribution.get("match_elsewhere") else
                   "changed_but_result_not_named" if not want else "expected_result_not_shown")
            return {"state": STATE_CHANGED, "why": why, **{**base, "change_scope": scope if scope != "none" else "page"}}
        return {"state": INPUT_SENT_NO_CHANGE, "why": "nothing_changed", **base}
    news = list(added or [])
    if title_after and title_after != title_before:
        news.append(str(title_after))
    failure = next((t for t in news if _FAILURE_WORDS.search(t)), "")
    matched = bool(want) and any(want in " ".join(t.split()) for t in news)
    if failure and matched:
        return {"state": UNCERTAIN, "why": "success_and_failure_both_shown", "failure_text": failure[:80]}
    if failure:
        return {"state": CONFIRMED_FAILED, "why": "page_reports_failure", "failure_text": failure[:80]}
    if cursor_in:
        return {"state": CONFIRMED_SUCCESS, "why": "cursor_in_the_field"}
    if changed:
        if added is None:
            return {"state": UNCERTAIN, "why": "page_unreadable_after"}
        return {"state": STATE_CHANGED, "why": ("expected_text_not_attributable" if matched else
                                                "changed_but_result_not_named" if not want else
                                                "expected_result_not_shown")}
    return {"state": INPUT_SENT_NO_CHANGE, "why": "nothing_changed"}


def _click_target(handle: str, payload: dict) -> dict:
    """Click a target: prefer a REAL accessibility candidate (by candidate_id /
    ref from the candidate_pool), else a Vision-located target."""
    from app.browser import browser_action_verifier as bav
    from app.browser import visual_action_executor as vae

    # 1) accessibility candidate_pool (the local-first real path)
    cid = payload.get("candidate_id") or payload.get("target_ref") or payload.get("ref", "")
    if cid:
        cand = _CANDIDATES.get("by_id", {}).get(cid) or next(
            (c for c in _CANDIDATES.get("ranked", [])
             if c.get("candidate_id") == cid or c.get("ref") == cid), None)
        if cand and cand.get("clickable_point"):
            candidate_revision = payload.get("revision")
            if candidate_revision is None:
                return _err("act_by_ref", "missing_candidate_revision",
                            "Candidate clicks require the revision returned by find_candidates.",
                            needs_new_snapshot=True)
            try:
                revision_matches = int(candidate_revision) == int(_CANDIDATES.get("revision", -1))
            except (TypeError, ValueError):
                revision_matches = False
            if not revision_matches:
                return _err("act_by_ref", "stale_candidate_revision",
                            "The candidate list is stale; find candidates again before clicking.",
                            needs_new_snapshot=True)
            return _click_accessibility_candidate(handle, cand, payload)

    # 2) a control from the page read itself (browser_snapshot's refs, page:0:70).
    # Typing already accepted these; clicking did not, so 「上傳影片」 - seen, named,
    # with a click point - answered no_target.
    ref = payload.get("target_ref") or payload.get("ref", "")
    page_el = next((e for e in (_OBS.get("fused_elements") or [])
                    if e.get("source") == "uia" and ref and e.get("ref") == ref), None)
    if page_el is not None:
        revision = _revision_of(payload)
        # A ref with no read to belong to was pressed as whatever sat at that position in the
        # latest read; it is refused like a fill without one (UIA identity fix, 2026-11-28).
        if revision is None:
            return _err("act_by_ref", "missing_snapshot_revision",
                        "點擊前需要先讀取目前頁面。", needs_new_snapshot=True)
        if not _ref_still_means(revision, ref):
            return _err("act_by_ref", "stale_element_ref",
                        "頁面已經改變，我會重新讀取後再點。", needs_new_snapshot=True)
        observation = {
            "available": True,
            "perception_confidence": _OBS.get("perception_confidence", 0.0),
            "perception_decision": _OBS.get("perception_decision", "retry"),
            "perception_conflicts": _OBS.get("perception_conflicts", []),
            "preferred_action_source": "uia",
            "source_scores": _OBS.get("source_scores", {}),
            "chosen_from_read": True,
        }
        return _click_accessibility_candidate(handle, page_el, payload, observation)

    # browser_click names its target as target_ref: without it here, a ref missing from
    # the current read fell through to a target picked automatically (review, 2026-10-21).
    target_id = payload.get("target_id") or payload.get("ref", "") or payload.get("target_ref", "")
    target = next((t for t in _OBS.get("targets", []) if t.get("id") == target_id), None)
    revision = _revision_of(payload)
    if target is not None and revision is not None and _OBS.get("revision") is not None:
        try:
            current = int(revision) == int(_OBS.get("revision", -1))
        except (TypeError, ValueError):
            current = False
        if not current:
            return _err("click_visual_target", "stale_element_ref",
                        "頁面已經改變，我會重新看一次再點。", needs_new_snapshot=True)
    if target is not None and payload.get("relocate"):
        # A batch step after the page moved: a picture target is a point on the old page.
        return _err("click_visual_target", "stale_element_ref",
                    "頁面變動過，看畫面找到的目標不能用舊位置點；先重新看一次頁面。",
                    needs_new_snapshot=True)
    if target is None and target_id:
        # The target the model chose is not in the current read: the page changed.
        # Picking another target here clicked something the model never chose.
        return _err("click_visual_target", "stale_element_ref",
                    "頁面已經改變，剛剛選的目標不在畫面上了；我會重新看一次再點。",
                    needs_new_snapshot=True)
    if target is None and _OBS.get("targets"):
        from app.browser import visual_element_locator as vel
        # Consult experience: a kind of target that drifted/failed in this situation
        # before is deprioritized (priority only — coordinate/drift/isolation logic
        # untouched; safe-degrades to no-bias on any error).
        target = vel.select_target(_OBS["targets"], prefer_roles=("video_result", "link", "button"),
                                   rejected_ids=_REJECTED.get(_active_task_id() or "_", set()),
                                   experience=_exp_prior(payload.get("goal", "")))
    if target is None:
        return _err("click_visual_target", "no_target", "我先重新看一次畫面再點。")
    fused_target = next((e for e in (_OBS.get("fused_elements") or [])
                         if e.get("source") == "vision" and (
                             e.get("ref") == target.get("id")
                             or ((e.get("label") or "").strip().lower()
                                 == (target.get("label") or "").strip().lower()
                                 and e.get("bounds") == target.get("bounds")))), None)
    gate_observation = {
        "available": _OBS.get("available", bool(_OBS.get("fused_elements"))),
        "perception_confidence": _OBS.get("perception_confidence", 0.0),
        "perception_decision": _OBS.get("perception_decision", "retry"),
        "perception_conflicts": _OBS.get("perception_conflicts", []),
        "preferred_action_source": _OBS.get("preferred_action_source", ""),
        "source_scores": _OBS.get("source_scores", {}),
    }
    gate_error = _action_gate_error(
        gate_observation, fused_target or target,
        goal=payload.get("goal", "") or _OBS.get("observation_goal", ""),
        source="vision", action="click_visual_target")
    if gate_error:
        return gate_error
    from app.agent import goal_normalizer as _goals
    from app.browser import existing_browser_executor as _ebx

    def _title() -> str:
        try:
            return str(_ebx.verify_foreground(handle).get("window_title") or "")
        except Exception:  # noqa: BLE001 - a missing title is just missing evidence
            return ""

    # Judged against the goal the click was FOR. It used to default to play_media, so
    # a click on a button drawn on a canvas -- which the page confirmed it received --
    # was graded on whether music had started, and came back no_effect. A default is
    # not a goal. And the window title is compared too: it is how most pages say
    # something changed, and verify_navigation already knew how to read it.
    _goal_text = str(payload.get("goal") or _OBS.get("observation_goal") or "")
    _verdict_goal = ("play_media" if (payload.get("goal") == "play_media"
                                      or _goals.asks_to_play(_goal_text)) else "")
    before = {"page_type": _OBS.get("page_type", ""), "player_state": _OBS.get("player_state", {}),
              "title": _title()}
    from app.browser import windows_uia_bridge as _vbridge

    if _vbridge.dialog_blocks_box(handle, target.get("bounds") if isinstance(target.get("bounds"), list) else None,
                                  screen=False):
        return _err("click_visual_target", "target_not_reachable",
                    "頁面上開著一個對話框，看畫面找到的目標在它外面，我沒有點，也不會自動關掉那個對話框。",
                    needs_new_snapshot=True)
    r = vae.click_target(target, _OBS.get("capture", {}))
    if not r.get("success"):
        return _err("click_visual_target", "click_failed", r.get("reason", ""))
    after = _observe_page(handle, payload)
    after_state = {"page_type": after.get("page_type", ""),
                   "player_state": "playing" if (after.get("player_state") or {}).get("playing") else "",
                   "title": _title()}
    verdict = bav.classify_click_result(before, after_state, goal=_verdict_goal)
    if verdict["result"] in ("dead_video", "no_effect"):
        _REJECTED.setdefault(_active_task_id() or "_", set()).add(target.get("id"))
    _exp_record(payload.get("goal", ""), target, verdict["result"])  # learn from this run
    evidence = ["mouse_event_sent"]
    if before.get("title") != after_state.get("title") and after_state.get("title"):
        evidence.append("window_title_changed")
    return {"success": verdict["result"] in ("ok", "opened_not_yet_playing"),
            "action": "click_visual_target", "result": verdict["result"],
            "next_action": verdict.get("action"), "screen_point": r.get("screen_point"),
            "clicked_target": target.get("id"), "verification_evidence": evidence}


def _options_of_target(handle: str, payload: dict) -> dict:
    """The options of a page list read by the snapshot (UIA), and what it shows now."""
    from app.browser import windows_uia_bridge as bridge

    ref = payload.get("target_ref") or payload.get("ref", "")
    revision = _revision_of(payload)
    same = revision is not None and _ref_still_means(revision, ref)
    if not same:
        return _err("get_options", "stale_element_ref",
                    "頁面已經改變，我會重新讀取選單後再看選項。", needs_new_snapshot=True)
    target = next((e for e in (_OBS.get("fused_elements") or [])
                   if e.get("source") == "uia" and e.get("ref") == ref), None)
    if not target or (target.get("role") or "").lower() not in ("list", "combobox", "listbox"):
        return _err("get_options", "wrong_interaction_type",
                    "這個目標不是下拉選單或選項清單。", needs_new_snapshot=not target)
    # A closed list may have to be opened to be read: the browser must be in front.
    if not uia.focus(handle).get("foreground"):
        return _err("get_options", "browser_not_foreground", "瀏覽器沒有在最前面，我沒有打開選單。")
    r = bridge.list_page_options(handle, target)
    if not r.get("success"):
        return _err("get_options", r.get("error", "no_options_read"),
                    "這個選單的選項讀不到；可以直接用 browser_select_option 帶選項文字選看看。")
    options = [{"label": n, "value": n} for n in r.get("options") or []]
    return {"success": True, "action": "get_options", "options": options, "count": len(options),
            "current": r.get("current", "")}


def _select_target(handle: str, payload: dict) -> dict:
    """Choose an option in a page list / dropdown read by the snapshot (UIA)."""
    from app.browser import windows_uia_bridge as bridge

    ref = payload.get("target_ref") or payload.get("ref", "")
    revision = _revision_of(payload)
    same = revision is not None and _ref_still_means(revision, ref)
    if not same:
        return _err("select_option", "stale_element_ref",
                    "頁面已經改變，我會重新讀取選單後再選。", needs_new_snapshot=True)
    target = next((e for e in (_OBS.get("fused_elements") or [])
                   if e.get("source") == "uia" and e.get("ref") == ref), None)
    if not target or (target.get("role") or "").lower() not in ("list", "combobox", "listbox"):
        return _err("select_option", "wrong_interaction_type",
                    "這個目標不是下拉選單或選項清單。", needs_new_snapshot=not target)
    label = str(payload.get("label") or payload.get("value") or "").strip()
    # Opening a closed list may take one click: the browser must be in front for it.
    if not uia.focus(handle).get("foreground"):
        return _err("select_option", "browser_not_foreground", "瀏覽器沒有在最前面，我沒有動選單。")
    r = bridge.select_in_page_list(handle, target, label)
    if (not r.get("success") and r.get("error") == "option_not_found"
            and (target.get("role") or "").lower() == "combobox"):
        # A type-ahead offers a choice only for what is typed into it: type the words,
        # give the page a moment to look them up, and choose among what it then offers.
        wrote = bridge.set_page_element_value(handle, target, label)
        if wrote.get("success") and wrote.get("suggests"):
            filled = _fill_suggesting_field(handle, ref, label, wrote)
            if filled.get("success"):
                r = bridge.select_in_page_list(handle, target, label)
                if not r.get("success") and not r.get("offered"):
                    r = {**r, "offered": filled.get("suggestions") or []}
    # What each way did (press / real click / open), kept with the answer either way.
    tries = ">".join(str(t) for t in (r.get("tries") or []))[:300]
    if not r.get("success"):
        offered = [str(n) for n in (r.get("offered") or []) if str(n).strip()][:12]
        if r.get("error") in ("option_not_found", "ambiguous_option") and offered:
            # What the site offers is the vocabulary: the caller picks one of these.
            which = "有好幾個選項都含" if r.get("error") == "ambiguous_option" else "選單裡沒有"
            out = _err("select_option", r.get("error"),
                       f"{which}「{label}」；這一頁現在提供的選項是：{'、'.join(offered)}。"
                       "從這些裡面挑最合適的一個，用它完整的文字再選一次。")
            out["offered"] = offered
            out["tries"] = tries
            return out
        out = _err("select_option", r.get("error", "select_failed"),
                   f"選單裡找不到或選不到「{label}」。", needs_new_snapshot=True)
        out["tries"] = tries
        return out
    evidence = (["selection_read_back"] if r.get("verified") else ["option_pressed"])
    if r.get("how") == "mouse":
        evidence.append("option_clicked")
    return {"success": True, "action": "select_option", "selected": label, "how": str(r.get("how") or ""), "tries": tries,
            "verified": bool(r.get("verified")), "verification_evidence": evidence}


def _set_field_target(handle: str, payload: dict) -> dict | None:
    """「Set this field to this value」 in the owner's browser: text goes into a text field,
    a choice is chosen in a list or a type-ahead. It answered needs_richer_page_access for
    every field (installed log, 2026-11-10), in the middle of a form being filled. None
    for what is not built here (a check box, a file) - said as before."""
    from app.browser import page_accessibility_service as pas

    value = payload.get("value")
    if payload.get("files") or isinstance(value, bool) or value in (None, ""):
        return None
    ref = payload.get("target_ref") or payload.get("ref", "")
    target = next((e for e in (_OBS.get("fused_elements") or [])
                   if e.get("source") == "uia" and ref and e.get("ref") == ref), None)
    if target is None:
        return None
    role = (target.get("role") or "").lower()
    chooses = role in ("list", "listbox") or (
        role == "combobox" and not pas._SEARCH_BOX_RE.search(str(target.get("name") or "")))
    if chooses:
        return _select_target(handle, {**payload, "label": str(value)})
    if role in ("edit", "textbox", "searchbox", "combobox"):
        return _fill_target(handle, {**payload, "text": str(value)})
    return None


SUGGESTIONS_WAIT_S = 2.1               # how long a type-ahead is given to look its choices up


def _fill_suggesting_field(handle: str, ref: str, text: str, wrote: dict) -> dict:
    """A type-ahead field (a category, a city, a tag): typed as a person types, then what
    the page offers for those words is read and handed back.

    Facebook's 「建立粉絲專頁」 (2026-11-10): 「類別」 was written the silent way, read back
    fine, and was empty on screen - the page looks its choices up from what is TYPED and
    keeps only a chosen one. Three minutes of typing, Down / Enter and clicks followed."""
    from app.browser import existing_browser_executor as _ex
    from app.browser import windows_uia_bridge as bridge

    if wrote.get("typed"):
        # The cursor could not be put in the field, so the value was written directly.
        verified, evidence = True, ["uia_value_pattern_readback"]
    else:
        typed = _ex.type_text(text, window=handle)
        if not typed.get("success"):
            return _err("act_by_ref", typed.get("error_type") or "field_fill_failed",
                        typed.get("error_message") or "網頁欄位沒有成功接收文字，我已停止，避免輸入到錯誤視窗。")
        verified = bool(typed.get("verified"))
        evidence = ["typed_as_keys"] + (["value_read_back"] if verified else [])
    before = set(wrote.get("offered_before") or [])
    offered: list[str] = []
    waited = 0.0
    while waited < SUGGESTIONS_WAIT_S:
        time.sleep(0.3)
        waited += 0.3
        now = bridge.offered_options(handle)
        offered = [n for n in now if n not in before] or (now if waited >= 1.2 else [])
        if offered:
            break
    return {"success": True, "action": "act_by_ref", "act": "type", "target_ref": ref,
            "executed": True, "verified": verified, "actual_value": text,
            "verification_evidence": evidence, "suggests": True, "suggestions": offered[:12]}


def _fill_target(handle: str, payload: dict) -> dict:
    """Fill a snapshot-bound UIA field; never send text to the ambient desktop focus."""
    from app.browser import windows_uia_bridge as bridge

    ref = payload.get("target_ref") or payload.get("ref", "")
    revision = _revision_of(payload)
    if revision is None:
        return _err("act_by_ref", "missing_snapshot_revision",
                    "輸入文字前需要重新讀取目前頁面。", needs_new_snapshot=True)
    if not _ref_still_means(revision, ref):
        return _err("act_by_ref", "stale_element_ref",
                    "頁面已經改變，我會重新讀取欄位後再輸入。",
                    needs_new_snapshot=True)
    target = next((element for element in (_OBS.get("fused_elements") or [])
                   if element.get("source") == "uia" and element.get("ref") == ref), None)
    if not target:
        return _err("act_by_ref", "editable_target_not_found",
                    "找不到指定的網頁輸入欄位，我不會把文字送到其他視窗。",
                    needs_new_snapshot=True)
    if (target.get("role") or "").lower() not in {"edit", "textbox", "searchbox", "combobox"}:
        return _err("act_by_ref", "wrong_interaction_type",
                    "這個目標不是可輸入文字的網頁欄位。")
    from app.safety import credential_guard

    refused = credential_guard.check(str(payload.get("text", "")),
                                     field_is_password=bool(target.get("password")),
                                     field_name=str(target.get("name") or ""),
                                     field_role=str(target.get("role") or "edit"))
    if refused:
        return _err("act_by_ref", refused["error_type"], refused["error_message"])
    focused = uia.focus(handle)
    foreground = uia.verify_foreground(handle)
    if not focused.get("foreground") or not foreground.get("foreground"):
        return _err("act_by_ref", "browser_not_foreground",
                    "正常瀏覽器沒有取得前景焦點，因此沒有輸入文字。")
    result = bridge.set_page_element_value(handle, target, payload.get("text", ""))
    if result.get("success") and result.get("suggests"):
        return _fill_suggesting_field(handle, ref, str(payload.get("text", "")), result)
    if (result.get("error") in ("value_verification_failed", "value_pattern_unavailable")
            and result.get("focus_on_target")):
        # A rich-text field (a Google Form's title and questions) takes focus but ignores a
        # written value (2026-10-16): the field now has the cursor, so type into it as a
        # person would - type_text refuses if the focus is not a field - and read it back.
        from app.browser import existing_browser_executor as _ex

        typed = _ex.type_text(payload.get("text", ""), window=handle,
                              expect_runtime_id=str(result.get("runtime_id") or ""))
        if typed.get("error_type") != credential_guard.REFUSED and typed.get("error") != credential_guard.REFUSED:
            # The keyboard's own result is the operation's result from here on - never the
            # value write that came before it (a window switch mid-way was reported as "UIA
            # write refused" or "nothing sent", v3 preparation 2026-11-30).
            return _keyboard_fill_result(ref, payload, typed, result)
        result = {**result, "error": credential_guard.REFUSED}
    if result.get("error") == credential_guard.REFUSED:
        return _err("act_by_ref", credential_guard.REFUSED, credential_guard.MESSAGE)
    if not result.get("success"):
        sent = bool(result.get("value_sent"))
        # Written and read back as something else: the field shows it was not taken. Never
        # written (not found, covered, read-only): no input went out.
        return _err("act_by_ref", result.get("error", "field_fill_failed"),
                    "網頁欄位沒有成功接收文字，我已停止，避免輸入到錯誤視窗。",
                    needs_new_snapshot=result.get("error") in {
                        "editable_target_not_found", "ambiguous_editable_target"},
                    executed=sent, actual_value=result.get("actual_value", "") if sent else "",
                    # Why the field could not be acted on (the first real fill, 2026-12-09, came
                    # back 「not available」 with nothing saying what was in the way).
                    **{k: result[k] for k in ("reason", "on_top") if result.get(k)},
                    **({"blocked_by": {"name": str(result["by"])}} if isinstance(result.get("by"), str) and result.get("by")
                       else {"blocked_by": result["by"]} if isinstance(result.get("by"), dict) else {}),
                    outcome=_ao.make(_ao.CONFIRMED_FAILED if sent else _ao.NOT_DISPATCHED,
                                     dispatched=sent, path="uia_value" if sent else "",
                                     why=str(result.get("error") or "field_fill_failed")))
    return {
        "success": True,
        "action": "act_by_ref",
        "act": "fill",
        "target_ref": ref,
        "executed": True,
        "verified": True,
        "actual_value": result.get("actual_value", ""),
        "verification_evidence": ["uia_value_pattern_readback"],
        "outcome": _ao.make(_ao.CONFIRMED_SUCCESS, dispatched=True, path="uia_value",
                            why="field_reads_back_the_text"),
    }


def keyboard_fill_outcome(typed: dict, set_value: dict | None = None) -> dict:
    """The outcome of typing key by key, from type_text's own result. Pure.

    `set_value`: the value write tried first, if any. It decides the outcome only when the
    keyboard never started; once any key went out, the keyboard's result stands."""
    sv = set_value or {}
    n = typed.get("chars")
    known = isinstance(n, int) and not isinstance(n, bool) and typed.get("chars_known", True) is not False
    path = str(typed.get("path") or "keyboard")
    stop = str(typed.get("stopped_because") or typed.get("error_type") or typed.get("error") or "")
    extra = {"set_value_tried": bool(sv), "set_value_error": str(sv.get("error") or "") if sv else ""}
    if typed.get("success") and typed.get("verified"):
        # The intended field reads back the text: confirmed, whatever the count.
        return _ao.make(_ao.CONFIRMED_SUCCESS, dispatched=True, path=path, why="field_reads_back_the_text",
                        chars_sent=n if known else None, **extra)
    if not known:
        # How many characters went out cannot be established: said as unknown, never guessed.
        return _ao.make(_ao.UNCERTAIN, dispatched="unknown", path=path, why=stop or "chars_sent_unknown",
                        chars_sent=None, chars_known=False, **extra)
    if typed.get("success"):
        reason = str((typed.get("verification") or {}).get("reason") or "")
        if typed.get("verified"):
            return _ao.make(_ao.CONFIRMED_SUCCESS, dispatched=True, path=path, why="field_reads_back_the_text",
                            chars_sent=n, **extra)
        if reason == "value_mismatch":
            # Every character went to the intended field and it reads back another value.
            return _ao.make(_ao.CONFIRMED_FAILED, dispatched=True, path=path, why="field_reads_back_another_value",
                            chars_sent=n, **extra)
        return _ao.make(_ao.UNCERTAIN, dispatched=True, path=path, why=f"typed_not_read_back:{reason or 'unknown'}",
                        chars_sent=n, **extra)
    if n > 0:
        return _ao.make(_ao.UNCERTAIN, dispatched="partial", path=path, why=stop or "stopped_part_way",
                        chars_sent=n, stopped_because=stop, **extra)
    if typed.get("select_all_sent"):
        # Select-all went out, then the focus was gone before the first character: an input
        # was sent, no text was.
        return _ao.make(_ao.INPUT_SENT_NO_CHANGE, dispatched=True, path=path,
                        why=f"stopped_before_first_character:{stop or 'unknown'}", chars_sent=0,
                        stopped_because=stop, **extra)
    if sv.get("value_sent"):
        return _ao.make(_ao.CONFIRMED_FAILED, dispatched=True, path="uia_value",
                        why=str(sv.get("error") or "value_verification_failed"), chars_sent=0,
                        keyboard_fallback=f"not_started:{stop or 'unknown'}", **extra)
    return _ao.make(_ao.NOT_DISPATCHED, dispatched=False, path="", why=stop or "keyboard_not_started",
                    chars_sent=0, **extra)


def _keyboard_fill_result(ref: str, payload: dict, typed: dict, set_value: dict) -> dict:
    """_fill_target's result after the keyboard fallback, carrying the keyboard's outcome."""
    outcome = keyboard_fill_outcome(typed, set_value)
    state, sent = outcome["state"], outcome.get("dispatched")
    common = {"act": "type", "target_ref": ref, "outcome": outcome,
              "chars": outcome.get("chars_sent"), "path": outcome.get("path") or "",
              "executed": sent not in (False, None), "partial": sent == "partial",
              "uncertain": state == _ao.UNCERTAIN}
    if state == _ao.CONFIRMED_SUCCESS:
        return {"success": True, "action": "act_by_ref", **common, "verified": True,
                "actual_value": payload.get("text", ""),
                "verification_evidence": ["focused_then_typed", "value_read_back"]}
    if state == _ao.UNCERTAIN and typed.get("success"):
        # Typed to the end, but the field cannot be read back: said as that - never as 「it is
        # in that field」 (2026-11-30, G5: half of it was in another field).
        return {"success": True, "action": "act_by_ref", **common, "verified": False,
                "verification_evidence": ["focused_then_typed"],
                "unverified_reason": (typed.get("verification") or {}).get("reason", "")}
    if state == _ao.CONFIRMED_FAILED and outcome.get("path") != "uia_value":
        return _err("act_by_ref", "value_verification_failed",
                    "每個字都打進了那個欄位，但它讀回來的不是要輸入的內容；先看一次頁面，不要直接重打。",
                    needs_new_snapshot=True, **common)
    error_type = (str(typed.get("error_type") or typed.get("error") or "")
                  if outcome.get("path") != "uia_value" else str(set_value.get("error") or ""))
    message = typed.get("error_message") or "網頁欄位沒有成功接收文字，我已停止，避免輸入到錯誤視窗。"
    return _err("act_by_ref", error_type or "field_fill_failed", message, needs_new_snapshot=True,
                stopped_because=outcome.get("stopped_because") or "", **common)


# Chrome and Edge mark the tab that is making sound in its own name (「… - 音訊播放中」).
_TAB_PLAYING_RE = re.compile(r"音訊播放中|播放音訊|playing audio|audio playing", re.I)
# How long a video just opened is given to start before anything slower is tried.
QUICK_PLAY_WAIT_S = 4.0


def _front_tab_says_playing() -> bool:
    """The tab in front of the window 小言 works in carries the browser's own 「playing
    audio」 mark: THIS tab is making sound - not the owner's music in another one."""
    try:
        from app.browser import tab_strip_reader

        win = _window_we_work_in() or {}
        handle = win.get("window_handle") or ""
        if not handle:
            return False
        tabs = tab_strip_reader.read_tabs(handle).get("tabs") or []
        # Only the browser's note at the end of the name: a paused video TITLED 「…無法播放
        # 音訊怎麼辦」 is not playing (review, 2026-11-11).
        return any(t.get("selected")
                   and _TAB_PLAYING_RE.search(tab_strip_reader.tab_notes(str(t.get("title") or "")))
                   for t in tabs)
    except Exception:  # noqa: BLE001 - not knowing is not 「playing」
        return False


def _wait_for_the_tab_to_play(wait_s: float) -> bool:
    deadline = time.monotonic() + max(0.0, wait_s)
    while True:
        if _front_tab_says_playing():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.5)


def _quick_media_signals(wait_s: float = QUICK_PLAY_WAIT_S) -> tuple[dict, dict]:
    """What can be told in a moment, with no look by the vision model: the tab's own
    mark, then the browser's sound together with the picture moving."""
    from app.audio import windows_audio_session as audio
    from app.browser import media_probe

    if _wait_for_the_tab_to_play(wait_s):
        return {"tab_says_playing": True}, {}
    aud = audio.probe_browser_audio()
    motion = media_probe.sustained_motion_probe()
    return ({"audio_session_active": bool(aud.get("audible")),
             "frame_changed": bool(motion.get("changed_intervals", 0) >= 1),
             "sustained_frame_motion": bool(motion.get("sustained"))}, aud)


def _gather_media_signals(payload: dict) -> tuple[dict, dict, dict]:
    """Collect playback evidence, using screenshots only as a last resort.

    Opening a page never needs a screenshot. Even for explicit playback checks,
    semantic player state and the Windows audio session are cheaper, faster, and
    less intrusive. Frame-motion capture is retained only when those signals
    cannot establish playback.
    """
    from app.audio import windows_audio_session as audio
    from app.browser import browser_action_verifier as bav

    # The cheap signals first: the browser's sound and the picture moving decide most
    # checks in about two seconds. The look by the vision model took 15-20 s of every
    # 「播一首音樂」 (owner, 2026-11-05: 「執行速度也要快一點」) and is asked only when
    # those two cannot tell.
    aud = audio.probe_browser_audio()
    if aud.get("audible"):
        from app.browser import media_probe

        motion = media_probe.sustained_motion_probe()
        quick = {"player_state": "", "player_visible": False, "audio_session_active": True,
                 "frame_changed": bool(motion.get("changed_intervals", 0) >= 1),
                 "sustained_frame_motion": bool(motion.get("sustained"))}
        if bav.verify_media_playing(quick)["playing"]:
            return quick, {}, aud
    obs = _observe_page("", payload)
    player = (obs.get("player_state") or {})
    aud = audio.probe_browser_audio()
    signals = {
        "player_state": "playing" if player.get("playing") else "",
        "player_visible": bool(player.get("visible")),
        "audio_session_active": bool(aud.get("audible")),
    }
    if not bav.verify_media_playing(signals)["playing"]:
        from app.browser import media_probe

        # CPU-only fallback for browsers that expose neither player state nor an
        # audio session. This is deliberately lazy because it captures several
        # frames and adds noticeable delay.
        motion = media_probe.sustained_motion_probe()
        signals.update({
            "frame_changed": bool(motion.get("changed_intervals", 0) >= 1),
            "sustained_frame_motion": bool(motion.get("sustained")),
        })
    return signals, player, aud


_VIDEO_PAGE_RE = re.compile(r"/watch|/shorts/|youtu\.be/|/live/|/video/|/videos/", re.I)


def _on_a_video_page() -> bool:
    """The browser's address bar shows a video page (a results page or a map is not)."""
    try:
        win = _window_we_work_in() or {}
        handle = win.get("window_handle") or ""
        if not handle:
            return False
        from app.browser import windows_uia_bridge as _bridge

        return bool(_VIDEO_PAGE_RE.search(str(_bridge.address_bar_url(handle).get("url") or "")))
    except Exception:  # noqa: BLE001
        return False


def _verify_media(payload: dict) -> dict:
    """Confirm playback from independent signals: the tab's own 「playing audio」 mark,
    the Windows audio session, the picture moving, and - last - a look by the vision
    model. One strong signal or two weak ones ⇒ playing=true.

    The quick signals come first. Every check used to begin with the vision look and,
    when the video had not started, press K and look AGAIN: 17-20 s for each
    「播放音樂」, during which the owner's next sentence arrived and the two tangled
    (installed log, 2026-11-11). A video that is playing is now confirmed in under a
    second; one whose autoplay was blocked is started and confirmed in a few.

    If nothing indicates playback, press the play/pause shortcut (K) ONCE and look
    again - never when something already shows it playing (which would pause it), and
    only where a video player is on screen: 「K」 pressed into a results page or a map
    does nothing useful, and into the wrong window it can start other media."""
    from app.browser import browser_action_verifier as bav

    def nothing_seen(verdict: dict) -> bool:
        return not verdict["playing"] and not [e for e in verdict["evidence"] if e != "player_visible"]

    may_press = bool(payload.get("allow_key_toggle", True))
    pressed_play = False
    signals, aud = _quick_media_signals(float(payload.get("quick_wait_s", QUICK_PLAY_WAIT_S)))
    player: dict = {}
    m = bav.verify_media_playing(signals)
    if nothing_seen(m) and may_press and _on_a_video_page():
        _uia_direct("press_key", {"key": "k"})
        pressed_play = True
        signals, aud = _quick_media_signals()
        m = bav.verify_media_playing(signals)
    if not m["playing"]:
        # The quick signals could not tell (a page that is not a plain video page, a
        # silent video, a browser with no readable tab strip): the full look.
        signals, player, aud = _gather_media_signals(payload)
        m = bav.verify_media_playing(signals)
        if nothing_seen(m) and may_press and not pressed_play and (player.get("visible") or _on_a_video_page()):
            _uia_direct("press_key", {"key": "k"})
            pressed_play = True
            time.sleep(0.4)
            signals, aud = _quick_media_signals()
            m = bav.verify_media_playing(signals)
            if not m["playing"]:
                signals, player, aud = _gather_media_signals(payload)
                m = bav.verify_media_playing(signals)

    return {"success": True, "action": "verify_media",
            "verified": bool(m["playing"]), "playing": bool(m["playing"]),
            "verification_evidence": m["evidence"], "evidence": m["evidence"],
            "audio": aud, "player_state": player, "pressed_play_key": pressed_play,
            "error_type": "" if m["playing"] else "media_not_playing"}


def _extension_execute(action: str, payload: dict) -> dict:
    """Drive the user's normal browser through the Companion extension (§五/§六)."""
    from app.browser import extension_bridge as ext

    if action in ("snapshot", "observe_visual"):
        snap = ext.snapshot(payload.get("tab_id"), goal=payload.get("goal", ""))
        if not snap.get("available"):
            return _err(action, "extension_error", snap.get("reason", ""))
        snap["success"] = True
        snap["action"] = action
        return snap
    if action == "list_tabs":
        r = ext.list_tabs()
        return {"success": bool(r.get("available")), "action": action,
                "tabs": r.get("tabs", []), "error_type": "" if r.get("available") else "extension_error"}
    if action == "verify_media":
        m = ext.media_state(payload.get("tab_id"))
        if not m.get("available"):
            return _err(action, "extension_error", m.get("reason", ""))
        playing = bool(m.get("playing")) and float(m.get("current_time", 0)) > 0
        return {"success": True, "action": action, "playing": playing, **m}
    if action == "act_by_ref":
        ref = payload.get("ref") or payload.get("target_ref", "")
        if payload.get("text") is not None:
            r = ext.type_text(ref, payload.get("text", ""))
        else:
            r = ext.click(ref)
        return {"success": bool(r.get("success")), "action": action,
                "ref": ref, **{k: v for k, v in r.items() if k != "success"}}
    if action == "get_options":
        snap = ext.snapshot(payload.get("tab_id"))
        return {"success": bool(snap.get("available")), "action": action,
                "groups": snap.get("groups", {})}
    return _err(action, "unsupported_extension_action", f"{action} 尚未支援。")


def _uia_direct(action: str, payload: dict) -> dict:
    if action in ("open_url", "open_url_new_tab"):
        opened = _open_in_own_work_window(action, str(payload.get("url") or ""), payload)
        if opened is not None:
            return opened
    win = _ensure_normal_window()
    if not win["ok"] and win.get("reason") in _NO_WINDOW_FOR_THIS_TASK:
        return _err(action, str(win["reason"]), str(win.get("error_message") or ""), why=win.get("why"),
                    needs_new_snapshot=True)
    if not win["ok"]:
        return _err(action, "normal_browser_takeover_unavailable",
                    "我找不到也無法開啟你平常使用的正常瀏覽器，所以先停下來，不會改用測試瀏覽器。",
                    reason=win.get("reason"))
    handle = win["handle"]

    if action == "detect_browser":
        return {"success": True, "action": action, "handle": handle}
    if action == "bring_to_front":
        f = uia.focus(handle)
        return {"success": bool(f.get("foreground")), "action": action, **f, "handle": str(handle)}
    if action == "open_url":
        # A song asked for while a YouTube tab is already playing goes INTO that tab, in
        # whichever window: 「放張震嶽的音樂」 with rock playing in a tab 24 minutes old
        # opened a second tab, the old one could not be closed (COMError) and both
        # played (owner, 2026-11-20: 「不會用原本有的YOUTUBE來改 會再開一個新的分頁 這樣會很吵」).
        if payload.get("reuse_playing_on") and not payload.get("new_tab"):
            into = _open_in_the_playing_tab(handle, str(payload.get("url") or ""),
                                            str(payload.get("reuse_playing_on") or ""),
                                            payload.get("task_id") or _active_task_id())
            if into is not None:
                return into
        # A song playing in the YouTube tab 小言 opened, and 「重新選擇一首音樂」 opened a
        # second YouTube page over it - two songs at once (owner's log, 2026-11-05).
        if not payload.get("same_tab") and not payload.get("new_tab"):
            reused = _reuse_our_front_tab(handle, str(payload.get("url") or ""))
            if reused is not None:
                reused["action"] = "open_url"
                return reused
        # Bind to the active task so external sites open in this task's own tab and
        # the 小言AI control page is preserved (§二/§六).
        task_id = payload.get("task_id") or _active_task_id()
        same_tab = bool(payload.get("same_tab") or payload.get("in_current_tab"))
        if not same_tab and not payload.get("new_tab") and _own_work_tab_in_front(handle):
            # The task's OWN work window, its own tab in front: every tab there is the task's,
            # so the page is opened in that tab. The tab registry did not know work-window
            # tabs (front tab role 「unknown」) and a second tab was opened beside the first
            # (live, 2026-12-07: the Page form opened in a new tab of the work window).
            same_tab = True
        r = uia.open_url(handle, payload.get("url", ""), task_id=task_id, same_tab=same_tab,
                         reuse_if_title=str(payload.get("reuse_if_title") or ""))
        logger.info("open_url: window=%s opened_in=%s ok=%s front_tab_role=%s", handle,
                    r.get("opened_in") or "new_tab", bool(r.get("success")), r.get("current_tab_role"))
        if r.get("error") == "navigation_failed_blank_tab_left_open":
            # The empty tab this open made is closed by its own close button - only when
            # it is the one tab with that title - and the reply says which happened.
            # 「我沒有留下空白分頁」 used to be said while the blank tab sat there.
            blank = str(r.get("blank_title") or "").removesuffix(" - Google Chrome").strip()
            closed = bool(blank) and bool(_close_named_tab(handle, {"title": blank}).get("success"))
            return {"success": False, "action": action, "error_type": "navigation_failed",
                    "blank_tab_closed": closed,
                    "error_message": ("這個網站沒有成功開啟；剛開的空白分頁我已經關掉了。" if closed
                                      else "這個網站沒有成功開啟，留下了一個空白分頁沒能自動關掉。"),
                    **{k: v for k, v in r.items() if k not in ("success", "error")}}
        opened = {"success": bool(r.get("success")), "action": action,
                  "actual_url": payload.get("url", ""), "title": r.get("window_title", ""), **r}
        if opened["success"]:
            opened["tab_id"] = _note_opened_tab(handle, str(payload.get("url") or ""))
        return opened
    if action == "focused_field":
        # What has the keyboard in the browser window now, and what it holds (read only).
        from app.browser import windows_uia_bridge as _bridge

        # The keyboard focus belongs to the window in front: with 小言's own chat in
        # front, the browser's box reads as 「not here」 although the cursor sits in it.
        uia.focus(handle)
        f = _bridge.focused_value(handle)
        return {"success": bool(f.get("available")), "action": action, **f}
    if action == "get_current_url":
        v = uia.verify_foreground(handle)
        return {"success": True, "action": action, "current_url": "",
                "title": v.get("window_title", ""), "note": "uia_visible_no_dom_url"}
    if action == "type":
        from app.runtime import input_gate

        def _type_here():
            focused = uia.focus(handle)
            if not focused.get("foreground"):
                return _err(action, "browser_not_foreground",
                            "正常瀏覽器沒有取得前景焦點，因此沒有輸入文字。")
            r = uia.type_text(payload.get("text", ""), replace=not bool(payload.get("append")),
                              window=handle)
            return {"success": bool(r.get("success")), "action": action, **r}

        return _in_scope("text_entry", input_gate.TEXT_ENTRY, action, _type_here)
    if action == "press_key":
        focused = uia.focus(handle)
        if not focused.get("foreground"):
            return _err(action, "browser_not_foreground",
                        "正常瀏覽器沒有取得前景焦點，因此沒有送出按鍵。")
        # A key that sends or presses something outward on a platform with accounts
        # (Enter in a box, Ctrl+Enter, Enter / Space on a focused button): the same check
        # as the click it stands for.
        sends = key_would_send(handle, payload.get("key", ""))
        outward = None
        if sends:
            from app.safety import action_authorization as aa

            if not task_binding.mark_consequential(task_binding.task_key(), "send"):
                return _err(action, "browser_in_use_by_another_task", "瀏覽器正被另一件有對外動作的工作使用，我沒有按鍵。")
            outward = _authorize_outward(handle, (aa.PRESS, aa.REPLY, aa.PUBLISH), button=str(sends["button"]),
                                         content=str(sends.get("value") or ""))
            if not outward.get("ok"):
                return _refusal(action, outward)
        r = uia.press(payload.get("key", ""))
        if outward is not None and r.get("success"):
            _spend(outward, str(sends.get("value") or ""))
            task_binding.clear_unsent(task_binding.task_key())
        return {"success": bool(r.get("success")), "action": action, **r}
    if action == "scroll":
        # PageDown goes to whatever app has the keyboard: the browser first.
        if not uia.focus(handle).get("foreground"):
            return {"success": False, "action": action, "error_type": "browser_not_foreground",
                    "error_message": "瀏覽器沒有在最前面，我沒有捲動。"}
        r = uia.scroll(direction=payload.get("direction", "down"),
                       times=int(payload.get("times", 1)))
        return {"success": bool(r.get("success")), "action": action, **r}
    if action == "open_url_new_tab":
        reused = _reuse_our_front_tab(handle, str(payload.get("url") or ""))
        if reused is not None:
            return reused
        # Generic: open a CLEAN new tab and navigate (any site), so a stuck/expired
        # current tab can't block navigation.
        r = uia.new_tab(handle, url=payload.get("url", ""))
        out = {"success": bool(r.get("success")), "action": action, **r}
        if out["success"]:
            # new_tab proves the load by the title changing and reports it as
            # navigated_to / window_title; the tool reads actual_url / title, so every
            # new tab since 2026-09 was 「opened, not verified」 with an empty address
            # (installed log, 2026-10-15). Read what the address bar really shows.
            shown = ""
            try:
                from app.browser import windows_uia_bridge as _bridge

                shown = str(_bridge.address_bar_url(handle).get("url") or "")
            except Exception:  # noqa: BLE001 - the title change already proved the load
                shown = ""
            out["title"] = str(r.get("window_title") or "")
            from app.browser import site_profiles as _sites

            wanted = _sites.host_of(str(payload.get("url") or "")).removeprefix("www.")
            landed = _sites.host_of(shown) if shown else ""
            if landed and wanted and wanted not in landed:
                # The front tab shows another site (measured: the owner's ChatGPT tab
                # while the new tab sat empty). Opened, not verified - a redirect
                # (fb.com → facebook.com) reads the same, so it is not called a failure.
                out["actual_url"] = ""
                out["landed_on"] = shown
            else:
                # Only an address actually read counts as where the tab is: the asked-for
                # URL echoed back was reported as 「address_bar_matches」. With the address
                # unreadable, the title change new_tab waited for still proves a page
                # loaded - said as that.
                out["actual_url"] = shown
                if not shown and r.get("navigated_to"):
                    out["loaded_by_title"] = True
            out["tab_id"] = _note_opened_tab(handle, str(payload.get("url") or ""))
        return out
    if action == "wait":
        from app.agent import cancellation

        ms = max(0, min(int(payload.get("ms", 500)), 15000))
        waited = 0
        cancelled = False
        while waited < ms:
            if cancellation.active_cancelled():
                cancelled = True
                break
            time.sleep(min(0.25, (ms - waited) / 1000))
            waited += 250
        if cancelled:
            return {"success": False, "action": action, "waited_ms": waited,
                    "status": "cancelled", "error_type": "task_cancelled"}
        return {"success": True, "action": action, "waited_ms": waited}
    if action == "screenshot":
        try:
            from app.desktop import service as desktop

            return desktop.execute("screenshot")
        except Exception as e:  # noqa: BLE001
            return _err(action, "screenshot_failed", str(e))
    return _err(action, "unsupported_in_uia_mode", f"動作 {action} 尚未支援。")


# --- handing a sign-in over to the owner -------------------------------------------
_OWNER_WALLS = ("login_required", "two_factor_required", "captcha_detected")


def _owner_wall(handle: str) -> str:
    """The sign-in / verification wall on the page in front, or "" (accessibility only:
    waiting costs no model call)."""
    from app.browser import obstruction_detector
    from app.browser import windows_uia_bridge as bridge

    els = bridge.page_elements_for_window(str(handle), attempts=2, settle_s=0.3).get("elements") or []
    reason = str(obstruction_detector.detect(els).get("reason") or "")
    return reason if reason in _OWNER_WALLS else ""


def _stop_waiting_for_a_verification(handle: str, wall: str) -> Optional[dict]:
    """Waiting for the owner to sign in is for a plain sign-in page. A wall that is an account
    security verification (a code, 2FA, a security check) is not waited through:
    the wait ends, the window is held, the platform is paused, and work there goes on only
    after the owner says so and the account has been checked again (2026-12-08: the wait used
    to go on, and once the owner had typed the code the task simply continued)."""
    from app.browser import account_challenge
    from app.social import account_guard, pacing

    # A CAPTCHA is not an account verification: the owner solves it and the wait goes on.
    if wall not in account_guard.CHALLENGE_REASONS or wall in ("captcha_detected", "captcha"):
        return None
    try:
        address = current_address() or ""
    except Exception:  # noqa: BLE001
        address = ""
    seen = {"challenge": True, "kind": account_challenge.CODE, "evidence": wall}
    account_challenge.note_page(str(handle), seen, address)
    platform = (account_guard.platform_of_host(pacing.host_of(address)) if address
                else _PLATFORM_OF_WINDOW.get(str(handle), ""))
    if platform:
        account_guard.pause_for_wall(platform, wall, wall)
    return {**account_challenge.refusal(seen), "action": "wait_for_signin", "wall": wall}


def wait_for_owner_signin(*, timeout_s: float = 240.0, poll_s: float = 2.0,
                          report=None, is_cancelled=None) -> dict:
    """Hand a sign-in wall to the owner and wait until it is gone.

    A login page used to end the turn with 「請先登入，登入後跟我說」 - the owner
    signed in and then had to ask again. 小言 never types a password or a code; it
    fronts the window, says what it is waiting for, and reads the page every few
    seconds until the wall has been gone twice in a row (Open-AutoGLM's Take_over,
    Apache-2.0, as an idea)."""
    win = _ensure_normal_window()
    if not win.get("ok"):
        return _err("wait_for_signin", "normal_browser_takeover_unavailable", "找不到瀏覽器視窗。")
    handle = win["handle"]
    started = time.monotonic()
    wall = _owner_wall(handle)
    if not wall:
        return {"success": True, "action": "wait_for_signin", "waited_s": 0.0, "wall": "",
                "verified": True, "note": "no_wall"}
    stopped = _stop_waiting_for_a_verification(handle, wall)
    if stopped is not None:
        return {**stopped, "waited_s": 0.0}
    try:
        uia.focus(handle)
    except Exception:  # noqa: BLE001 - the owner can still find the window
        pass
    clear = 0
    while time.monotonic() - started < timeout_s:
        if is_cancelled and is_cancelled():
            return _err("wait_for_signin", "cancelled", "已停止等待登入。",
                        waited_s=round(time.monotonic() - started, 1))
        time.sleep(poll_s)
        now = _owner_wall(handle)
        stopped = _stop_waiting_for_a_verification(handle, now) if now else None
        if stopped is not None:
            # The sign-in turned into a verification while waiting (a code after the password).
            return {**stopped, "waited_s": round(time.monotonic() - started, 1)}
        if report:
            report(f"等你在瀏覽器完成登入（{int(time.monotonic() - started)} 秒）")
        clear = clear + 1 if not now else 0
        if clear >= 2:
            return {"success": True, "action": "wait_for_signin", "wall": wall, "verified": True,
                    "waited_s": round(time.monotonic() - started, 1)}
    return _err("wait_for_signin", "signin_timeout", "等了一段時間，登入頁還在。",
                wall=wall, waited_s=round(time.monotonic() - started, 1))
