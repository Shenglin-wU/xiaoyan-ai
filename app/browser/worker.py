"""BrowserWorker — the single daemon thread that owns the Playwright lifecycle.

Why a dedicated thread: sync Playwright page/context objects are bound to the
greenlet/thread that created them. FastAPI sync routes run on a threadpool, so
operating one page across threads fails. Solution: all Playwright objects are
created and used only inside this worker thread; callers submit commands over a
thread-safe queue and wait on a Future; only serializable dicts cross threads.

Ported from the legacy worker, keeping its lifecycle + recovery + profile-lock
handling. All site-specific helpers (search submit, relevance ranking, playback
verification, click-first-result) were dropped — the LLM decides what to do via
generic primitives: navigate, snapshot, act_by_ref (click/fill), press_key,
wait, get_current_url, screenshot.
"""

from __future__ import annotations

import logging
import os
import queue
import threading
import time
from pathlib import Path
from typing import Any, Optional

from app import paths
from app.browser.element_refs import ElementRegistry

logger = logging.getLogger("app.browser.worker")

# OUR OWN isolated browser may autoplay media WITH sound (no user gesture required), so
# background 「播 X」 actually plays sound. Scoped to the bundled launch ONLY — never
# added to the user's real Chrome (system mode keeps the browser's normal policy).
_BUNDLED_AUTOPLAY_ARGS = ["--autoplay-policy=no-user-gesture-required"]

# Lower the automation fingerprint of OUR bundled browser so a logged-in site (e.g.
# Facebook) does not flag it as a bot purely for being automated. This only removes
# the `navigator.webdriver=true` tell via Blink; it does NOT spoof identity, evade
# detection of real misuse, or touch the user's real Chrome (system mode keeps its
# normal policy). The bundled browser runs headful, so its User-Agent is already a
# real Chrome UA (no "HeadlessChrome") — we deliberately do NOT spoof a fixed UA
# string, because a UA whose version drifts from the actual engine is itself a louder
# fingerprint than the genuine headful UA.
_BUNDLED_ANTIFP_ARGS = ["--disable-blink-features=AutomationControlled"]

# Fixed debug port for the bundled browser so a RESTARTED worker can re-attach to an
# already-open window instead of stealing its profile lock (which would CLOSE the user's
# window and lose their tabs — the "打開 FB 把現有瀏覽器關閉" data-loss bug).
_BUNDLED_DEBUG_PORT = 9333


def bundled_launch_args(base_args: list) -> list:
    return list(base_args) + _BUNDLED_AUTOPLAY_ARGS + _BUNDLED_ANTIFP_ARGS


_RECOVERABLE = (
    "targetclosed", "target closed", "contextclosed", "context closed",
    "connectionclosed", "connection closed", "websocket", "greenlet",
    "has been closed", "browser has been closed", "different thread",
    "thread", "event loop", "object has been collected",
)

# 讀取頁面『可讀正文』:挑 article/main/body,去掉 script/style/nav/aside/footer,壓縮空白。
_READ_PAGE_JS = r"""
() => {
  const pick = document.querySelector('article') || document.querySelector('main') || document.body;
  if (!pick) return '';
  const clone = pick.cloneNode(true);
  clone.querySelectorAll('script,style,noscript,template,nav,aside,footer,svg,iframe')
       .forEach(e => e.remove());
  let t = clone.innerText || clone.textContent || '';
  return t.replace(/[ \t\r\f\v]+/g, ' ').replace(/\n\s*\n\s*/g, '\n\n').trim();
}
"""


def _css_escape(value: str) -> str:
    """Escape an id for use in a CSS id selector (#...). No nth-of-type ever."""
    out = []
    for ch in (value or ""):
        if ch.isalnum() or ch in "-_":
            out.append(ch)
        else:
            out.append("\\" + ch)
    return "".join(out)


def _css_escape_attr(value: str) -> str:
    """Escape a value for a double-quoted CSS attribute selector."""
    return (value or "").replace("\\", "\\\\").replace('"', '\\"')


class _Cmd:
    __slots__ = ("action", "payload", "future")

    def __init__(self, action: str, payload: dict):
        self.action = action
        self.payload = payload or {}
        self.future: "queue.Queue" = queue.Queue(maxsize=1)


class BrowserWorker:
    """Owns Playwright on a single thread. Public: execute/state/start/shutdown."""

    def __init__(self) -> None:
        self._q: "queue.Queue[_Cmd]" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._thread_id: Optional[int] = None
        self._lock = threading.Lock()
        # Below only touched inside the worker thread.
        self._pw = None
        self._context = None
        self._page = None
        self._mode = "none"
        # DPI 由 _ensure_process_dpi_aware() 在啟動瀏覽器前設好 PerMonitor 感知處理,
        # 不再需要 force-device-scale-factor 量測/校正(那會白邊或太大)。
        self._state = "cold"  # cold | warming | ready | recovering | failed
        self._last_error_type: Optional[str] = None
        self._last_error_msg: Optional[str] = None
        self._last_health_at: Optional[float] = None
        self._last_url: Optional[str] = None
        self._registry = ElementRegistry()
        self._candidates: dict[str, dict] = {}  # candidate_id -> {token, frame_index, ...}

    # ---------- public (any thread) ----------
    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._thread = threading.Thread(
                target=self._run, name="xiaoyan-browser-worker", daemon=True
            )
            self._thread.start()

    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def installed(self) -> bool:
        try:
            import playwright  # noqa: F401

            return True
        except Exception:  # noqa: BLE001
            return False

    def execute(self, action: str, payload: Optional[dict] = None, timeout: float = 30.0) -> dict:
        if os.environ.get("XIAOYAN_BROWSER_DISABLE", "").strip().lower() in ("1", "true", "on"):
            return self._err("browser_disabled", "Browser control disabled via XIAOYAN_BROWSER_DISABLE.")
        if not self.installed():
            return self._err("browser_not_installed", "Playwright/Chromium is not installed.")
        self.start()
        caller = threading.get_ident()
        cmd = _Cmd(action, dict(payload or {}, _caller_thread=caller))
        self._q.put(cmd)
        try:
            _, data = cmd.future.get(timeout=timeout)
        except queue.Empty:
            return self._err("action_timeout", f"Action timed out: {action}")
        return data

    def _context_alive(self) -> bool:
        """Is the browser context ACTUALLY usable — not just non-None? A context the user
        closed (closing the bundled/background window) stays a non-None but dead object, so
        a None-only check would keep using it and fail every op. MUST be called on the worker
        thread only (it touches Playwright). Probes BOTH the browser connection AND the context
        itself (a browser can stay connected while a new_context/CDP context is already dead)."""
        ctx = self._context
        if ctx is None:
            return False
        try:
            br = ctx.browser                       # persistent context / CDP → Browser handle
            if br is not None and not br.is_connected():
                return False
            _ = ctx.pages                          # probe the CONTEXT itself (raises if closed)
            return True
        except Exception:  # noqa: BLE001
            return False

    def state(self) -> dict[str, Any]:
        # SNAPSHOT only — state() is called from non-worker threads (service/health/api), so it
        # must NOT touch Playwright objects (thread affinity; a cross-thread call could even
        # mis-flag a live context as dead). The REAL liveness probe + relaunch happens on the
        # worker thread in _ensure_ready (_context_alive) — that is what actually fixes a closed
        # browser, regardless of this reported snapshot.
        context_alive = self._context is not None
        page_alive = self._page is not None
        connected = context_alive and page_alive
        return {
            "installed": self.installed(),
            "worker_running": self.is_running(),
            "initialized": self._pw is not None,
            "context_alive": context_alive,
            "page_alive": page_alive,
            "connected": bool(connected),
            "healthy": self._state == "ready",
            "state": self._state,
            "mode": self._mode,
            "worker_thread_id": self._thread_id,
            "active_page_url": self._last_url,
            "last_error_type": self._last_error_type,
            "last_error_message": self._last_error_msg,
            "last_health_check_at": self._last_health_at,
        }

    def prewarm(self) -> None:
        if os.environ.get("XIAOYAN_BROWSER_DISABLE", "").strip().lower() in ("1", "true", "on"):
            return
        if not self.installed():
            self._state = "failed"
            self._last_error_type = "browser_not_installed"
            return
        self.start()
        threading.Thread(
            target=lambda: self.execute("warm", timeout=30),
            name="xiaoyan-browser-warm", daemon=True,
        ).start()

    def shutdown(self) -> None:
        if self.is_running():
            cmd = _Cmd("shutdown", {})
            self._q.put(cmd)
            try:
                cmd.future.get(timeout=10)
            except Exception:  # noqa: BLE001
                pass

    # ---------- worker thread ----------
    def _run(self) -> None:
        self._thread_id = threading.get_ident()
        logger.info("browser-worker started thread_id=%s", self._thread_id)
        while True:
            cmd = self._q.get()
            if cmd.action == "shutdown":
                self._teardown()
                cmd.future.put((True, {"success": True, "action": "shutdown"}))
                return
            t0 = time.monotonic()
            try:
                data = self._dispatch(cmd.action, cmd.payload)
            except Exception as e:  # noqa: BLE001 worker must never die
                data = self._err("worker_exception", f"{type(e).__name__}: {e}")
            elapsed = int((time.monotonic() - t0) * 1000)
            data.setdefault("elapsed_ms", elapsed)
            logger.info(
                "browser action=%s worker_thread=%s success=%s elapsed_ms=%s",
                cmd.action, self._thread_id, data.get("success"), elapsed,
            )
            cmd.future.put((data.get("success", False), data))

    def _dispatch(self, action: str, payload: dict) -> dict:
        if action not in ("ensure_ready", "state", "shutdown", "ping", "warm", "detect_browser"):
            r = self._ensure_ready()
            if not r.get("success"):
                return r
        fn = getattr(self, f"_do_{action}", None)
        if fn is None:
            return self._err("unknown_action", f"Unknown action: {action}")
        return self._with_recovery(action, lambda: fn(payload))

    def _with_recovery(self, action: str, run) -> dict:
        try:
            return run()
        except Exception as e:  # noqa: BLE001
            msg = f"{type(e).__name__}: {e}"
            if any(k in msg.lower() for k in _RECOVERABLE):
                logger.info("browser recovery=start action=%s reason=%s", action, msg[:80])
                self._reset()
                rr = self._ensure_ready()
                if not rr.get("success"):
                    return self._err("browser_recovery_failed", rr.get("error_message", msg))
                try:
                    out = run()
                    logger.info("browser recovery=success action=%s", action)
                    return out
                except Exception as e2:  # noqa: BLE001 no infinite retry
                    return self._err("browser_recovery_failed", f"{type(e2).__name__}: {e2}")
            return self._err("action_failed", msg)

    # --- lifecycle ---
    def _profile_dir(self) -> str:
        p = paths.BROWSER_PROFILE_PATH
        p.mkdir(parents=True, exist_ok=True)
        return str(p)

    def _browser_mode(self) -> str:
        """`system` = take over the user's normal installed browser (real profile);
        `bundled` = the isolated automation Chromium (tests / explicit isolation).
        Defaults to bundled so existing tests + offline runs are unaffected; flips
        to system when XIAOYAN_BROWSER_MODE=system (or the runtime setting)."""
        return os.environ.get("XIAOYAN_BROWSER_MODE", "bundled").strip().lower()

    def _browser_plan(self) -> dict:
        """Discovery -> session choice -> connection plan for the user's NORMAL
        browser. Read-only; never launches. Used by detect + system-mode launch."""
        from app.browser import (browser_session_manager as bsm,
                                  system_browser_discovery as disc,
                                  user_profile_connector as upc)

        d = disc.discover_all()
        session = bsm.choose(d)
        plan = upc.connection_plan(session)
        return {"discovery": d, "session": session, "connection": plan}

    def _do_detect_browser(self, payload: dict) -> dict:
        info = self._browser_plan()
        return {"success": True, "action": "detect_browser", **info}

    def _launch_system_or_attach(self, args: list) -> bool:
        """Attach to / launch the user's NORMAL browser (§二/§三). Returns True on
        success. Never launches bundled Chromium here; the caller falls back."""
        plan = self._browser_plan()["connection"]
        strat = plan.get("strategy")
        if strat == "uia_visible" and plan.get("cdp_endpoint"):
            # A normal browser is already open AND debuggable → attach to IT.
            browser = self._pw.chromium.connect_over_cdp(plan["cdp_endpoint"])
            self._context = browser.contexts[0] if browser.contexts else browser.new_context()
            self._mode = "cdp_attached_normal_browser"
            return True
        if strat == "launch_system_channel" and plan.get("profile_path"):
            # SAFETY (資料流失防護): if the user's normal browser is ALREADY open on this
            # profile, launching a persistent_context on it steals the lock and CLOSES their
            # window. Refuse rather than destroy their tabs — the caller reports honestly.
            try:
                from app.browser import system_browser_discovery as _disc
                if _disc._running_windows():
                    logger.warning("system launch refused: user's browser already open "
                                   "(launching on its profile would close it)")
                    self._mode = "system_refused_browser_open"
                    return False
            except Exception:  # noqa: BLE001
                pass
            # Launch the installed Chrome/Edge with the user's REAL profile (real
            # logins). channel= uses the system browser, NOT bundled Chromium.
            self._context = self._pw.chromium.launch_persistent_context(
                plan["profile_path"], channel=plan.get("channel") or "chrome",
                headless=False, viewport=None, args=args + plan.get("args", []))
            self._mode = f"system_{plan.get('browser') or 'chrome'}"
            return True
        return False

    def _ensure_ready(self, payload: Optional[dict] = None) -> dict:
        payload = payload or {}
        from app.browser import foreground_guard

        prev_fg = None   # the user's foreground window, restored after a bundled launch
        try:
            if self._pw is None:
                self._state = "warming"
                from playwright.sync_api import sync_playwright

                self._pw = sync_playwright().start()
            # The user may have CLOSED the bundled/background browser window — then
            # self._context is non-None but DEAD. Detect it and reset so we RE-LAUNCH a
            # fresh browser instead of failing every op on the closed context
            # (使用者回報：關掉後台瀏覽器就卡住、救不回來).
            if self._context is not None and not self._context_alive():
                logger.info("browser context dead (window closed?) → relaunching fresh")
                self._page = None
                self._context = None
            if self._context is None:
                self._state = "browser_starting"
                # Deny website notifications by default (§7) so Chrome permission
                # prompts never steal focus / block automation. Site-agnostic; does
                # not touch camera/mic/location (those keep their explicit flow).
                # DPI:預設『不強制縮放』,讓 bundled Chromium 用它自己的原生 DPI 感知——跟使用者的
                # 正常 Chrome 一樣,自動依每台螢幕的縮放渲染(填滿+正常大小),不是寫死、每台都對。
                # (強制 --force-device-scale-factor 反而會 100% 渲染 → 視口太寬 → FB 右側一大塊白。)
                # 想手動覆寫可設 XIAOYAN_BROWSER_DSF;Win32 DPI API 在部分機器不可靠,故不自動偵測。
                self._ensure_process_dpi_aware()
                args = ["--disable-notifications", "--no-first-run",
                        "--no-default-browser-check"]
                _dsf = os.environ.get("XIAOYAN_BROWSER_DSF")
                if _dsf:
                    args.append("--force-device-scale-factor=" + _dsf)
                args += [
                        # 全螢幕:--start-maximized 讓視窗『一開始就最大化』(第一幀就滿版,避免先小後大留白邊)，
                        # 之後 _maximize_window 的 CDP 再保證一次(雙保險)。不傳 --window-size:它在高 DPI
                        # (如150%)會被當 DIP→視窗過寬→右側白邊(使用者回報)。
                        "--start-maximized",
                        "--window-position=0,0",
                        # §7: never show the "要還原網頁嗎？Chromium 未正確關閉" restore
                        # bubble / session-restore after an unclean shutdown. This is a
                        # Browser Chrome prompt, NOT a page DOM dialog, so it must be
                        # suppressed at launch — never handed to a DOM locator.
                        "--hide-crash-restore-bubble",
                        "--disable-session-crashed-bubble",
                        "--disable-features=InfiniteSessionRestore",
                        "--disable-infobars"]
                # Belt-and-braces: also rewrite the profile's last exit state to
                # "Normal" so Chromium has no reason to offer a restore at all.
                self._sanitize_profile_exit_state()
                if payload.get("minimize"):
                    args.append("--start-minimized")
                # §二/§三: in system mode, take over the user's NORMAL installed /
                # running browser (real profile, real logins). On failure we DO NOT
                # silently fall back to the bundled test Chromium (that would be
                # "啟動另一個瀏覽器卻說是使用者瀏覽器"): stop and report honestly. Only an
                # explicit isolated/bundled mode uses the bundled browser.
                if self._browser_mode() == "system":
                    try:
                        if self._launch_system_or_attach(args):
                            self._page = (self._context.pages[0] if self._context.pages
                                          else self._context.new_page())
                            self._last_url = self._page.url
                            self._state = "ready"
                            self._last_health_at = time.time()
                            return {"success": True, "action": "ensure_ready",
                                    "mode": self._mode, "worker_thread_id": self._thread_id}
                        reason = "找不到可接管的正常瀏覽器（未開啟除錯連線或未啟動）"
                    except Exception as se:  # noqa: BLE001
                        reason = f"{type(se).__name__}: {se}"
                    self._state = "failed"
                    self._last_error_type = "normal_browser_takeover_unavailable"
                    self._last_error_msg = reason
                    logger.warning("system-browser takeover failed: %s (NOT falling back "
                                   "to bundled; honest stop)", reason)
                    return self._err("normal_browser_takeover_unavailable",
                                     "我無法接管你正在使用的正常瀏覽器，所以先停下來，不會改開測試用的瀏覽器。"
                                     "若你要我用獨立的隔離瀏覽器處理，再明確告訴我。")
                # Background launch (§ open an independent browser, not a foreground
                # one): capture the user's foreground window NOW so we can hand focus
                # back after Chromium grabs it on start — the bundled browser stays
                # visible but does not seize the window the user is typing in.
                if foreground_guard.background_enabled():
                    prev_fg = foreground_guard.capture_foreground()
                # RE-ATTACH FIRST (資料流失防護): a previous bundled window may still be open
                # (e.g. the server restarted but Chromium stayed up). Launching a fresh
                # persistent_context on the SAME profile would steal its lock and CLOSE that
                # window — losing the user's tabs. So the bundled browser always runs with a
                # fixed debug port; here we first try to connect to the already-open window and
                # only launch anew if nothing answers.
                reattached = self._try_attach_bundled()
                if reattached is not None:
                    self._context = reattached
                    self._mode = "reattached_bundled"
                else:
                    bundled_args = bundled_launch_args(args) + [
                        f"--remote-debugging-port={_BUNDLED_DEBUG_PORT}"]
                    try:
                        self._context = self._pw.chromium.launch_persistent_context(
                            self._profile_dir(), headless=False, viewport=None, args=bundled_args
                        )
                    except Exception as le:  # noqa: BLE001
                        if any(k in str(le).lower() for k in
                               ("singletonlock", "already in use", "targetclosed", "profile")):
                            # Lock present but nothing answered the debug port → STALE lock
                            # (a real crash), safe to clear and relaunch.
                            self._clean_profile_locks()
                            self._context = self._pw.chromium.launch_persistent_context(
                                self._profile_dir(), headless=False, viewport=None, args=bundled_args
                            )
                        else:
                            raise
                    self._mode = "persistent_context"
            if self._page is None or self._page.is_closed():
                self._page = (
                    self._context.pages[0] if self._context.pages else self._context.new_page()
                )
            self._maximize_window()   # 使用者:背景瀏覽器要全螢幕(--start-maximized 在 persistent 常失效)
            self._last_url = self._page.url
            self._state = "ready"
            self._last_health_at = time.time()
            self._last_error_type = None
            self._last_error_msg = None
            # Hand focus back to whatever the user was doing (only after a bundled
            # launch we captured for; no-op otherwise). Best-effort, never fatal.
            if prev_fg:
                foreground_guard.restore_foreground(prev_fg)
            return {"success": True, "action": "ensure_ready", "mode": self._mode,
                    "worker_thread_id": self._thread_id}
        except Exception as e:  # noqa: BLE001
            self._state = "failed"
            self._last_error_type = "ensure_ready_failed"
            self._last_error_msg = f"{type(e).__name__}: {e}"
            return self._err("ensure_ready_failed", self._last_error_msg)

    def _sanitize_profile_exit_state(self) -> None:
        """Mark the persistent profile as having exited cleanly so Chromium does
        not show the crash-restore bubble (§7). Only touches the two exit flags;
        never deletes the user's cookies / logins / granted permissions."""
        import json

        try:
            prefs = Path(self._profile_dir()) / "Default" / "Preferences"
            if not prefs.exists():
                return
            data = json.loads(prefs.read_text(encoding="utf-8"))
            profile = data.get("profile")
            if not isinstance(profile, dict):
                return
            changed = False
            if profile.get("exit_type") != "Normal":
                profile["exit_type"] = "Normal"
                changed = True
            if profile.get("exited_cleanly") is not True:
                profile["exited_cleanly"] = True
                changed = True
            if changed:
                prefs.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                logger.info("browser profile exit-state sanitized (no restore bubble)")
        except Exception:  # noqa: BLE001 — never block launch on this
            pass

    def _clean_profile_locks(self) -> None:
        try:
            prof = Path(self._profile_dir())
            for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
                p = prof / name
                try:
                    if p.exists() or p.is_symlink():
                        p.unlink()
                except OSError:
                    pass
            logger.info("browser profile-lock cleaned dir=%s", prof)
        except Exception:  # noqa: BLE001
            pass

    def _try_attach_bundled(self):
        """If a bundled browser is already open on our fixed debug port (e.g. it survived a
        server restart), connect to it and reuse it — instead of launching a fresh
        persistent_context that would steal the profile lock and CLOSE the user's window
        (losing their tabs). Returns a Playwright context, or None if nothing is there."""
        try:
            import json as _json
            import urllib.request as _u
            with _u.urlopen(f"http://127.0.0.1:{_BUNDLED_DEBUG_PORT}/json/version",
                            timeout=1.0) as r:
                _json.loads(r.read().decode("utf-8"))     # something is listening + is CDP
        except Exception:  # noqa: BLE001 — nothing there → caller launches fresh
            return None
        try:
            browser = self._pw.chromium.connect_over_cdp(
                f"http://127.0.0.1:{_BUNDLED_DEBUG_PORT}")
            ctx = browser.contexts[0] if browser.contexts else None
            if ctx is not None:
                logger.info("re-attached to existing bundled browser on port %d "
                            "(profile lock NOT stolen; user's tabs preserved)",
                            _BUNDLED_DEBUG_PORT)
            return ctx
        except Exception as e:  # noqa: BLE001
            logger.info("bundled re-attach failed (%s) -> launch fresh", type(e).__name__)
            return None

    def _reset(self) -> None:
        self._state = "recovering"
        # 只關『已經死掉』的 context。context 還活著就『絕不』關它——關 alive 的會把使用者
        # 所有分頁一起關掉(使用者回報:出錯就把所有網頁關掉)。活著就保留瀏覽器+分頁,
        # 只丟掉 page 參照,_ensure_ready 會從現有分頁重新接上,不重啟、不丟分頁。
        alive = False
        try:
            alive = self._context is not None and self._context_alive()
            if self._context is not None and not alive:
                self._context.close()      # 只有死掉的才關(無害)
        except Exception:  # noqa: BLE001
            alive = False
        if not alive:
            self._context = None
        self._page = None

    def _teardown(self) -> None:
        try:
            if self._context is not None:
                self._context.close()
            if self._pw is not None:
                self._pw.stop()
        except Exception:  # noqa: BLE001
            pass
        self._pw = self._context = self._page = None
        self._state = "cold"

    # --- actions (all run inside worker thread) ---
    def _do_ping(self, payload: dict) -> dict:
        return {"success": True, "action": "ping", "worker_thread_id": self._thread_id}

    def _do_warm(self, payload: dict) -> dict:
        try:
            from playwright.sync_api import sync_playwright

            if self._pw is None:
                self._pw = sync_playwright().start()
            exe = None
            try:
                exe = self._pw.chromium.executable_path
            except Exception:  # noqa: BLE001
                pass
            ok = bool(exe) and Path(exe).exists()
            self._state = "worker_ready" if ok else "failed"
            if not ok:
                self._last_error_type = "chromium_not_installed"
            return {"success": ok, "action": "warm", "state": self._state,
                    "chromium_executable": exe,
                    "error_type": None if ok else "chromium_not_installed"}
        except Exception as e:  # noqa: BLE001
            self._state = "failed"
            self._last_error_type = "warm_failed"
            self._last_error_msg = f"{type(e).__name__}: {e}"
            return self._err("warm_failed", self._last_error_msg)

    def _do_ensure_ready(self, payload: dict) -> dict:
        return self._ensure_ready(payload)

    def _do_state(self, payload: dict) -> dict:
        title = self._safe(lambda: self._page.title()) if self._page else None
        st = self.state()
        st.update(success=True, action="state", active_page_title=title)
        return st

    def _do_open_url(self, payload: dict) -> dict:
        url = (payload.get("url") or "").strip()
        if not url:
            return self._err("navigation_failed", "No URL provided.")
        # 開不同網站不要蓋掉現有分頁(使用者:開 FB 把 YouTube 關掉了)。
        # 現有分頁在「別的網站」且非空白頁 → 開新分頁保住它;同網站續用、空白頁直接導航。
        # 明確要 same_tab 才在原分頁導航。
        same_tab = bool(payload.get("same_tab") or payload.get("in_current_tab"))
        if not same_tab and self._page is not None:
            try:
                cur = self._page.url or ""
                from urllib.parse import urlparse

                def _reg(u: str) -> str:
                    from app.browser import site_profiles

                    return site_profiles.registrable((urlparse(u).hostname or "").lower())

                if (cur and not cur.startswith(("about:", "chrome:", "data:", "edge:"))
                        and _reg(cur) and _reg(url) and _reg(cur) != _reg(url)):
                    return self._do_open_url_new_tab(payload)
            except Exception:  # noqa: BLE001 — 判斷失敗就照舊導航,不擋路
                pass
        self._page.goto(url, wait_until="domcontentloaded",
                        timeout=int(payload.get("timeout_ms", 10000)))
        self._last_url = self._page.url
        self._registry.invalidate()
        return {"success": True, "action": "open_url", "actual_url": self._page.url,
                "title": self._safe(lambda: self._page.title())}

    def _active_tab_index(self) -> int:
        try:
            return list(self._context.pages).index(self._page)
        except Exception:  # noqa: BLE001
            return 0

    def _do_open_url_new_tab(self, payload: dict) -> dict:
        """Open a URL in a REAL second tab (the persistent context supports many pages; the
        worker simply never used that before). The new tab becomes the active page, so later
        snapshot/click/type act on it. Lets a task open a reference page without losing the
        current one — switch back with switch_tab."""
        url = (payload.get("url") or "").strip()
        if not url:
            return self._err("navigation_failed", "No URL provided.")
        page = self._context.new_page()
        page.goto(url, wait_until="domcontentloaded",
                  timeout=int(payload.get("timeout_ms", 10000)))
        self._page = page
        self._last_url = self._page.url
        self._registry.invalidate()            # refs are per-page → invalidate on tab change
        return {"success": True, "action": "open_url_new_tab", "actual_url": self._page.url,
                "title": self._safe(lambda: self._page.title()),
                "tab_index": self._active_tab_index(), "tab_count": len(self._context.pages)}

    def _do_list_tabs(self, payload: dict) -> dict:
        """List every open tab in the bundled browser (index / url / title / which is active)."""
        tabs = []
        for i, p in enumerate(list(self._context.pages)):
            tabs.append({"index": i,
                         "url": self._safe(lambda p=p: p.url) or "",
                         "title": self._safe(lambda p=p: p.title()) or "",
                         "active": p is self._page})
        return {"success": True, "action": "list_tabs", "tabs": tabs, "count": len(tabs),
                "active_index": self._active_tab_index()}

    def _do_switch_tab(self, payload: dict) -> dict:
        """Make an existing tab active (by `index` or by `domain` substring of its URL). All
        subsequent operations then act on it. Never closes a tab."""
        pages = list(self._context.pages)
        if not pages:
            return self._err("no_tabs", "目前沒有開啟的分頁。")
        target = None
        idx = payload.get("index")
        domain = (payload.get("domain") or payload.get("tab_ref") or "").strip().lower()
        if isinstance(idx, int) and 0 <= idx < len(pages):
            target = pages[idx]
        elif domain:
            for p in pages:
                if domain in (self._safe(lambda p=p: p.url) or "").lower():
                    target = p
                    break
        if target is None:
            return self._err("tab_not_found", "找不到符合的分頁。")
        self._safe(lambda: target.bring_to_front())
        self._page = target
        self._last_url = self._safe(lambda: target.url) or ""
        self._registry.invalidate()
        return {"success": True, "action": "switch_tab",
                "switched_to": self._safe(lambda: target.url) or "",
                "title": self._safe(lambda: target.title()),
                "tab_index": self._active_tab_index(), "method": "index_or_domain"}

    def _do_bring_to_front(self, payload: dict) -> dict:
        # Raise the active tab within the browser (§7). OS-level window foreground
        # is done by the tool layer via the desktop driver, using this title.
        self._safe(lambda: self._page.bring_to_front())
        return {"success": True, "action": "bring_to_front",
                "title": self._safe(lambda: self._page.title()),
                "current_url": self._page.url}

    def _do_get_current_url(self, payload: dict) -> dict:
        self._last_url = self._page.url
        return {"success": True, "action": "get_current_url", "current_url": self._page.url,
                "title": self._safe(lambda: self._page.title())}

    def _do_read_page(self, payload: dict) -> dict:
        """讀出目前頁面的『可讀正文』(給 AI 理解內容用,不是操作元素清單)。
        會挑主要內容(article/main/body),去掉 script/style/nav/aside,壓縮空白。
        對 JS 動態頁、需登入的頁都有效(因為是讀已渲染的 DOM 文字)。"""
        max_chars = int(payload.get("max_chars", 12000) or 12000)
        title = self._safe(lambda: self._page.title()) or ""
        url = self._page.url or ""
        text = self._safe(lambda: self._page.evaluate(_READ_PAGE_JS)) or ""
        text = (text or "").strip()
        if not text:
            # 讀不到正文=失敗,不能回 success 讓上層以為「已讀取」(誠實原則)。
            return {"success": False, "action": "read_page", "title": title, "url": url,
                    "error_type": "no_page_text",
                    "error_message": "這個頁面讀不到可用的正文內容。"}
        truncated = len(text) > max_chars
        return {"success": True, "action": "read_page", "title": title, "url": url,
                "text": text[:max_chars], "text_len": min(len(text), max_chars),
                "truncated": truncated}

    def _click_text_like(self, hints: list) -> bool:
        """Click the first visible link/button/text matching any hint (generic, no
        site selectors). Returns True on a successful click."""
        for h in hints:
            if not h:
                continue
            for getter in (
                lambda h=h: self._page.get_by_role("link", name=h),
                lambda h=h: self._page.get_by_role("button", name=h),
                lambda h=h: self._page.get_by_text(h),
            ):
                try:
                    loc = getter().first
                    if loc.count() > 0 and loc.is_visible():
                        loc.click(timeout=2000)
                        return True
                except Exception:  # noqa: BLE001
                    continue
        return False

    def _reached_profile(self, platform: str) -> bool:
        """True only if the CURRENT page is the user's own profile of the requested
        platform (host + own-profile signal) — never on 「網址變了」alone."""
        from app.browser import profile_entry_locator as pel

        return pel.reached_expected_profile(
            self._page.url,
            self._safe(lambda: self._page.title()) or "",
            self._safe(lambda: self._body_text()) or "",
            platform)

    def _do_open_my_profile(self, payload: dict) -> dict:
        """Enter the CURRENT login's OWN profile. S2-1 (navigation consistency): navigate
        DIRECTLY to the REQUESTED platform's self-profile URL (facebook.com/me — always
        resolves to whoever is logged into THIS browser), like _do_open_url's goto, rather
        than only clicking a link on whatever page happens to be loaded. Resolve the site
        by the REQUESTED platform, not the current page. Verify REAL arrival (host +
        own-profile signal); never claim arrival on 「網址變了」alone.

        Login itself is S2-2: with no session the goto lands on the platform's login page,
        and this honestly reports 「到了 FB，但沒到你本人頁（很可能還沒登入）」."""
        from app.agent import cancellation
        from app.browser import site_profiles

        platform = (payload.get("platform") or "").strip()
        plan = site_profiles.open_profile_plan(platform, self._page.url)
        profile_hints, menu_hints = plan["profile_hints"], plan["menu_hints"]

        # 1) Direct navigation to the platform's own-profile URL (consistent with open_url).
        if plan["goto_url"]:
            self._safe(lambda: self._page.goto(plan["goto_url"],
                                               wait_until="domcontentloaded", timeout=20000))
            # FB 是重型 SPA:標題/內容是『非同步』載入的,只等 600ms 常常還沒好 → 看到「無標題」
            # 就誤判沒進到你的個人頁(使用者實測)。改成輪詢等個人頁真的渲染出來(最多 ~5s),
            # 一確認到就提早結束;沒登入的情況一樣會等完再誠實回報(不會假成功)。
            for _ in range(10):
                if cancellation.active_cancelled():
                    return {"success": False, "action": "open_my_profile",
                            "executed": True, "verified": False,
                            "error_type": "cancelled",
                            "error_message": "已停止進入個人頁。"}
                self._safe(lambda: self._page.wait_for_timeout(500))
                if self._reached_profile(platform):
                    break

        # 2) Fallback (sites with no self-alias, or goto didn't land on the profile): click
        # the 「查看你的個人檔案」entry, else the avatar/account menu then the item.
        if not self._reached_profile(platform):
            if self._click_text_like(profile_hints):
                self._safe(lambda: self._page.wait_for_load_state("domcontentloaded", timeout=6000))
                self._safe(lambda: self._page.wait_for_timeout(500))
            if not self._reached_profile(platform) and self._click_text_like(menu_hints):
                self._safe(lambda: self._page.wait_for_timeout(400))
                self._click_text_like(profile_hints)
                self._safe(lambda: self._page.wait_for_load_state("domcontentloaded", timeout=6000))
                self._safe(lambda: self._page.wait_for_timeout(500))

        after = self._page.url
        self._last_url = after
        if self._reached_profile(platform):
            return {"success": True, "action": "open_my_profile", "executed": True,
                    "verified": True, "via": "navigated_to_profile", "current_url": after,
                    "title": self._safe(lambda: self._page.title()),
                    "verification_evidence": ["reached_own_profile", after]}
        # Honest failure — classify the four-state login outcome (S2-2) so 「沒到平台」
        # never hides inside 「存疑」. Never a fake arrival.
        from app.browser import login_state as ls

        body = self._safe(lambda: self._body_text()) or ""
        title = self._safe(lambda: self._page.title()) or ""
        st = ls.classify_login_state(url=after, title=title, text=body, platform=platform)
        state = st["state"]
        site = plan["platform"] or "該平台"
        # Diagnostic tail: the page we actually landed on. The own-profile confirmation is
        # the hard FB-specific part; surfacing the real url/title lets the user report exactly
        # what 小言 saw so the matcher can be fixed against the real page (not blind guessing).
        diag = f"（我到的頁面：「{(title or '無標題')[:50]}」｜{after}）"
        if state == ls.LOGIN_REQUIRED:
            # On the platform, page is an auth gate → very likely not logged in. The
            # user logs in by hand; 小言 never touches the account/password (S2-2).
            error_type, msg = "login_required", (
                f"我有到 {site}，但看起來這個瀏覽器還沒登入（停在登入頁，沒到你本人的"
                "個人檔案頁）。請你親手登入後再讓我繼續；我不會碰你的帳號密碼，也沒亂讀別的頁。" + diag)
        elif state == ls.UNKNOWN:
            # On the platform but genuinely doubtful — neither confirmed own-profile
            # nor an auth gate. Reported honestly, never faked as success.
            error_type, msg = "login_state_unknown", (
                f"我有到 {site}，但沒能可靠確認這是不是你本人的個人檔案頁（不是只看『網址變了』"
                "就算數），所以不當作成功，也沒去亂讀別的頁。" + diag)
        else:
            # off_platform — 「連平台都沒到」: the original profile_not_reached semantics.
            error_type, msg = "profile_not_reached", (
                "頁面雖然有變動，但我沒有可靠確認到你本人的個人檔案頁"
                "（不是只看『網址變了』就算數），所以不當作成功，也不會去亂讀別的頁。" + diag)
        return {"success": False, "action": "open_my_profile", "executed": True, "verified": False,
                "error_type": error_type, "login_state": state, "current_url": after,
                "page_title": title, "error_message": msg}

    # JS that extracts the user's OWN-ORIGINAL posts from the CURRENT view. Generic +
    # site-agnostic (ARIA role=article, not FB CSS classes). A post is treated as NOT
    # the user's own original — and therefore EXCLUDED — when it nests another
    # role=article (a reshare/quoted post) or its header matches share phrasing; when
    # in doubt we exclude (S2-4: 不確定就排除，絕不學別人的內容). Pure read: NO click,
    # NO expand of 「查看更多」(truncated posts are returned as-is, flagged).
    # FB profile posts live in [dir=auto] text blocks, NOT [role=article] (only ~2 of those exist,
    # usually the composer/intro). So read substantial [dir=auto] blocks directly — accurate (the
    # page's real text, no vision drift) + fast (no AI calls). Dedup nested blocks (keep the whole
    # post), drop UI/composer/short noise, exclude reshares by an explicit share phrase. Pure read.
    _PROFILE_POSTS_JS = r"""
    () => {
      const ownerRaw = ((document.querySelector('h1') || {}).innerText || '').trim();
      const SHARE = ['分享了','分享貼文','轉貼','轉發',
                     'shared a post','shared a link','shared a memory','shared a photo',
                     'shared their','shared his','shared her'];
      const COMPOSER = ['你在想什麼','在想些什麼','想些什麼','發生什麼事',"what's on your mind",'在想什麼','寫點什麼'];
      const UI = new Set(['讚','留言','分享','說讚','回應','心情','其他','編輯','刪除','更多',
                          '查看更多','顯示更多','顯示較少','See more','Like','Comment','Share',
                          '最相關','Most relevant','追蹤','追蹤中','公開','朋友','寫留言…','留言…']);
      const blocks = Array.prototype.slice.call(document.querySelectorAll('[dir=auto]'));
      const picked = [];
      for (const b of blocks) {
        const text = (b.innerText || '').replace(/ /g, ' ').trim();
        if (text.replace(/\s/g, '').length < 20) continue;
        if (UI.has(text)) continue;
        if (COMPOSER.some(c => text.indexOf(c) !== -1)) continue;
        let contained = false;
        for (let i = 0; i < picked.length; i++) {
          if (picked[i].el.contains(b)) { contained = true; break; }
          if (b.contains(picked[i].el)) { picked.splice(i, 1); i--; }
        }
        if (contained) continue;
        picked.push({ el: b, text: text });
      }
      const out = [];
      const seen = new Set();
      for (const p of picked) {
        const key = p.text.replace(/\s/g, '').slice(0, 60);
        if (seen.has(key)) continue;
        seen.add(key);
        // Reshare detection, scoped to THIS post's block: walk up only while the ancestor is
        // still roughly this post (a 「分享了」 elsewhere on the page must NOT taint it), and a body
        // nested inside ANOTHER [role=article] is a quoted/original post → reshare.
        let isShare = false, cont = p.el, hops = 0;
        const limit = p.text.length * 2 + 120;
        while (cont && hops < 10) {
          const ct = (cont.innerText || '');
          if (ct.length > limit) break;                 // ancestor now spans more than this post
          if (SHARE.some(s => ct.indexOf(s) !== -1)) { isShare = true; break; }
          cont = cont.parentElement; hops++;
        }
        if (!isShare && p.el.closest) {
          const a = p.el.closest('[role=article]');
          if (a && a.parentElement && a.parentElement.closest('[role=article]')) isShare = true;
        }
        out.push({ text: p.text.slice(0, 4000),
                   authored_by_user: !isShare,
                   truncated: /查看更多|顯示更多|see more/i.test(p.text) });
      }
      return out;
    }
    """

    # Expand truncated post text so style learning sees the FULL post (使用者要求點開「查看更多」).
    # Tightly bounded to a NON-MUTATING text reveal, NOT a generic in-article button click:
    #   • only a [role=button] whose text is EXACTLY 「查看更多/顯示更多/See more」 (so 「查看更多留言」
    #     comment-expanders, 讚/留言/分享/發布 are excluded);
    #   • only inside the TOP-LEVEL post article (skip nested reshare/comment articles);
    #   • never a link (<a>/href), never inside a dialog/form/composer/editable/textbox;
    #   • visible only;
    #   • BAIL immediately if a click changes location.href (a real text-reveal never navigates).
    # Returns {clicked, navigated} so the caller can verify nothing mutated.
    _EXPAND_SEE_MORE_JS = r"""
    () => {
      const SEE = ['查看更多', '顯示更多', 'See more', 'See More', 'see more',
                   '… 查看更多', '... 查看更多'];
      const beforeUrl = location.href;
      let clicked = 0;
      const arts = Array.prototype.slice.call(document.querySelectorAll('[role=article]'));
      for (const a of arts) {
        if (a.parentElement && a.parentElement.closest('[role=article]')) continue; // top-level only
        const cands = a.querySelectorAll('[role=button]');
        for (const c of cands) {
          const na = c.closest('[role=article]');
          if (na && na !== a) continue;                              // skip nested article/comment
          if (c.tagName === 'A' || c.getAttribute('href') || c.closest('a[href]')) continue; // not a link
          if (c.closest('[role=dialog],form,[contenteditable=true],[role=textbox]')) continue;
          const r = c.getBoundingClientRect();
          if (r.width < 1 || r.height < 1) continue;                 // visible only
          const t = (c.innerText || c.textContent || '').replace(/\s+/g, ' ').trim();
          if (SEE.indexOf(t) === -1) continue;
          try { c.click(); clicked++; } catch (e) {}
          if (location.href !== beforeUrl) return {clicked, navigated: true};  // bail on nav
        }
      }
      return {clicked, navigated: location.href !== beforeUrl};
    }
    """

    # Page-wide variant for the VISION read: FB profile posts are mostly NOT wrapped in
    # [role=article], so the article-scoped expander above misses them. Same safety (exact
    # 「查看更多/See more」 text, never a link / dialog / form / composer / comment-expander,
    # visible only, bail on navigation) but scans the whole page so the screenshot the vision
    # model reads contains the FULL post text.
    _EXPAND_SEE_MORE_PAGE_JS = r"""
    () => {
      const SEE = ['查看更多', '顯示更多', 'See more', 'See More', 'see more',
                   '… 查看更多', '... 查看更多'];
      const beforeUrl = location.href;
      let clicked = 0;
      const cands = document.querySelectorAll('[role=button]');
      for (const c of cands) {
        if (c.tagName === 'A' || c.getAttribute('href') || c.closest('a[href]')) continue;
        if (c.closest('[role=dialog],form,[contenteditable=true],[role=textbox]')) continue;
        const r = c.getBoundingClientRect();
        if (r.width < 1 || r.height < 1) continue;
        const t = (c.innerText || c.textContent || '').replace(/\s+/g, ' ').trim();
        if (SEE.indexOf(t) === -1) continue;     // exact match excludes 「查看更多留言」
        try { c.click(); clicked++; } catch (e) {}
        if (location.href !== beforeUrl) return {clicked, navigated: true};
        if (clicked >= 20) break;                // never frantic
      }
      return {clicked, navigated: location.href !== beforeUrl};
    }
    """

    # Diagnostic probe (server log only): STRUCTURE COUNTS so a 0-posts run is debuggable
    # (wrong page vs FB structure vs not-loaded). Counts only — NO post text in the log
    # (privacy; FB now reads fine, so the text dump used for the initial diagnosis is gone).
    _PROFILE_DIAG_JS = r"""
    () => {
      const arts = document.querySelectorAll('[role=article]');
      let nestedArts = 0;
      for (const a of arts) {
        if (a.parentElement && a.parentElement.closest('[role=article]')) nestedArts++;
      }
      return {url: location.href, title: document.title,
              article: arts.length, nestedArticle: nestedArts,
              feed: document.querySelectorAll('[role=feed]').length,
              main: document.querySelectorAll('[role=main]').length,
              iframe: document.querySelectorAll('iframe').length,
              dirAuto: document.querySelectorAll('[dir=auto]').length,
              bodyLen: ((document.body && document.body.innerText) || '').length};
    }
    """

    # Generic feed scroll: FB's timeline usually scrolls an INNER container, not the window,
    # so `window.scrollBy` never triggers lazy-load (the 0-posts bug). Find the scrollable
    # ancestor that holds the most [role=article] and scroll IT; fall back to window. Returns
    # metrics (article count + scroll position) so the caller detects real progress — NOT
    # body.scrollHeight, which a virtual list keeps constant. Read-only: no clicks.
    _SCROLL_FEED_JS = r"""
    () => {
      const arts = Array.prototype.slice.call(
        document.querySelectorAll('[role=article],[role=feed]'));
      let best = null, bestScore = -1;
      for (const a of arts) {
        let el = a.parentElement, hops = 0;
        while (el && el !== document.body && hops < 12) {
          const cs = window.getComputedStyle(el);
          if (el.scrollHeight > el.clientHeight + 40 && /(auto|scroll)/.test(cs.overflowY)) {
            // Rank: most [role=article] first, then the TALLER container (a real feed beats a
            // small nested scroller with the same article count); a role=feed ancestor wins ties.
            const c = el.querySelectorAll('[role=article]').length;
            const isFeed = (el.getAttribute('role') === 'feed') ? 1 : 0;
            const score = c * 1e7 + el.clientHeight * 10 + isFeed;
            if (score > bestScore) { bestScore = score; best = el; }
            break;
          }
          el = el.parentElement; hops++;
        }
      }
      const artCount = document.querySelectorAll('[role=article]').length;
      // ALWAYS scroll the window too (belt + suspenders): FB's profile timeline often scrolls
      // the document, while some layouts use an inner container. Doing both maximises the
      // chance of triggering lazy-load. Also nudge document scrollers.
      const winBefore = window.scrollY || window.pageYOffset || 0;
      window.scrollBy(0, window.innerHeight || 700);
      try {
        const se = document.scrollingElement || document.documentElement;
        if (se) se.scrollTop = se.scrollTop + (window.innerHeight || 700);
      } catch (e) {}
      if (best) {
        const before = best.scrollTop;
        best.scrollTop = before + best.clientHeight;
        const winAfter = window.scrollY || window.pageYOffset || 0;
        return { mode: 'container+window', before, after: best.scrollTop,
                 moved: (best.scrollTop > before) || (winAfter > winBefore),
                 height: best.scrollHeight, articles: artCount };
      }
      const winAfter = window.scrollY || window.pageYOffset || 0;
      return { mode: 'window', before: winBefore, after: winAfter, moved: winAfter > winBefore,
               height: document.body.scrollHeight, articles: artCount };
    }
    """

    def _ensure_process_dpi_aware(self) -> None:
        """DPI 根治:啟動 bundled Chromium 之前,把這個行程設為 PerMonitor「DPI 感知」。

        病根:行程沒設 DPI 感知 → Chromium 在 150% 螢幕被當成不感知/虛擬化,視窗用實體尺寸、內容用
        邏輯尺寸 → 右側白邊。過去用 --force-device-scale-factor 硬湊,只能在「白邊」與「太大」二選一
        (還會跟自動校正打架)。設好 DPI 感知後,Chromium 就跟使用者的正常 Chrome 一樣:自然填滿、
        清晰、正常大小,完全不需要強制縮放。只需設一次(重複呼叫會被系統忽略,無害)。
        """
        try:
            from app.desktop import dpi_scaling

            dpi_scaling.process_dpi_aware()
        except Exception as e:  # noqa: BLE001 — 設不了就照舊,不擋瀏覽器啟動
            logger.info("process dpi-aware setup skipped: %s", e)

    def _maximize_window(self) -> None:
        """Make the bundled browser FILL the screen so the user sees + logs in comfortably.

        Robust across DPI: do NOT pass explicit pixel bounds (CDP treats them inconsistently under
        Windows display scaling → a 1280×720 'full' size became a small window at 150% DPI, the
        使用者『無法放大』report). Instead reset to normal then let the OS window manager maximise
        (DPI-correct, always full-screen), and CLEAR any device-metrics override so the page viewport
        reflows to the whole window — that stray override is what left the narrow right-edge white
        band. Best-effort: cosmetic, never fails launch."""
        try:
            sess = self._context.new_cdp_session(self._page)
            win = sess.send("Browser.getWindowForTarget") or {}
            wid = win.get("windowId")
            if wid is None:
                return
            # reset → maximise (OS-level, DPI-correct; no hand-computed pixel size)
            self._safe(lambda: sess.send("Browser.setWindowBounds",
                                         {"windowId": wid, "bounds": {"windowState": "normal"}}))
            sess.send("Browser.setWindowBounds",
                      {"windowId": wid, "bounds": {"windowState": "maximized"}})
            # kill the narrow-viewport white band: drop any emulated metrics so the page fills the window
            self._safe(lambda: sess.send("Emulation.clearDeviceMetricsOverride"))
            got = (sess.send("Browser.getWindowForTarget") or {}).get("bounds") or {}
            logger.info("bundled window maximised (state=%s %sx%s)",
                        got.get("windowState"), got.get("width"), got.get("height"))
            # 診斷:頁面實際視口 + dpr(用來確認縮放對齊正常 Chrome;innerWidth 越大=內容越小/越多)
            mm = self._safe(lambda: self._page.evaluate(
                "()=>({iw:innerWidth,dpr:devicePixelRatio,sw:screen.width})")) or {}
            logger.info("bundled page metrics: innerWidth=%s dpr=%s screenWidth=%s",
                        mm.get("iw"), mm.get("dpr"), mm.get("sw"))
        except Exception as e:  # noqa: BLE001 — maximise is cosmetic
            logger.info("maximise window failed: %s", e)

    def _do_read_profile_posts(self, payload: dict) -> dict:
        """S2-4 read-only style source: read the user's OWN-ORIGINAL post TEXT from the
        CURRENT profile page via page.evaluate (innerText of role=article containers).

        Conservative by contract:
          - NON-MUTATING ONLY: page.evaluate for text + JS scroll, plus ONE bounded text
            reveal — clicking a top-level post's EXACT 「查看更多/See more」 [role=button] to
            un-truncate its OWN text (`_EXPAND_SEE_MORE_JS`), verified to NOT navigate/mutate.
            Still NO like/comment/share/post, NO link/dialog/composer click, NO comment-expand.
          - CHECKPOINT GUARD: before reading and after every scroll, classify the page
            (url+text). Any checkpoint/anomaly/verification → STOP immediately, read
            nothing more (絕不硬衝).
          - HUMAN-LIKE + SMALL: random pause between scrolls; only this page; no frantic
            scrolling.
          - OWN ORIGINAL ONLY: reshares/others' content excluded at source; uncertain
            → excluded.
          - HARD CAP: stop as soon as `max_posts` (default 8, max 12) own-original posts
            are collected.

        Returns the collected posts + the checkpoint verdict + why it stopped. It never
        saves or learns — the caller (style tool) decides, and refuses on checkpoint.
        """
        import random
        from app.agent import cancellation
        from app.browser import checkpoint_detector as cp

        max_posts = max(1, min(int(payload.get("max_posts") or 8), 12))   # up to 12 (user wants ~10)
        # FB's profile feed loads posts LAZILY as you scroll — 4 scrolls left the worker at the
        # top (only intro/composer rendered, bodyLen ~1.5k). Give it many more scrolls + a real
        # settle wait so the timeline actually renders before we give up.
        max_scrolls = max(0, min(int(payload.get("max_scrolls") or 12), 15))
        pause_lo = int(payload.get("scroll_min_ms", 1200))
        pause_hi = int(payload.get("scroll_max_ms", 3000))

        def _cancelled_result(scrolls: int) -> dict:
            return {
                "success": False, "action": "read_profile_posts", "executed": True,
                "verified": False, "error_type": "cancelled",
                "error_message": "已停止讀取，沒有繼續學習或儲存新的風格資料。",
                "posts": [], "own_posts": [], "own_post_count": 0,
                "stopped_reason": "cancelled", "scrolls": scrolls,
            }

        if cancellation.active_cancelled():
            return _cancelled_result(0)
        platform = (payload.get("platform") or "").strip()
        if platform and not self._reached_profile(platform):
            return {
                "success": False, "action": "read_profile_posts", "executed": False,
                "verified": False, "error_type": "not_own_profile",
                "error_message": "目前頁面不是已驗證的本人個人頁，我已停止，沒有讀取貼文。",
                "posts": [], "own_posts": [], "own_post_count": 0,
                "stopped_reason": "wrong_profile", "scrolls": 0,
            }

        def _checkpoint() -> dict:
            url = self._safe(lambda: self._page.url) or ""
            text = self._safe(lambda: self._body_text()) or ""
            return cp.detect(url=url, text=text)

        nav_detected = {"v": False}   # a see-more click that navigated → ABORT the whole read

        def _expand_see_more() -> None:
            # Reveal truncated post text BEFORE reading. Posts live page-wide (not in [role=article]),
            # so use the page-wide 「查看更多」 expander (same safety: exact text, no link/dialog, no nav).
            url_before = self._safe(lambda: self._page.url) or ""
            res = self._safe(lambda: self._page.evaluate(self._EXPAND_SEE_MORE_PAGE_JS)) or {}
            clicked = int(res.get("clicked") or 0) if isinstance(res, dict) else 0
            if not clicked:
                return
            time.sleep(0.4)   # let the expanded text render before we read it
            # Post-verify the reveal did NOT mutate/navigate: a real 「查看更多」 only shows text.
            url_after = self._safe(lambda: self._page.url) or ""
            if (isinstance(res, dict) and res.get("navigated")) or url_after != url_before:
                nav_detected["v"] = True
                logger.info("see_more expand navigated unexpectedly (%s -> %s) — aborting read",
                            url_before, url_after)

        def _read_view() -> list[dict]:
            _expand_see_more()
            if nav_detected["v"]:   # an expand navigated → do NOT read the page we left
                return []
            raw = self._safe(lambda: self._page.evaluate(self._PROFILE_POSTS_JS)) or []
            return [r for r in raw if isinstance(r, dict) and (r.get("text") or "").strip()]

        collected: list[dict] = []
        seen: set[str] = set()

        def _merge(items: list[dict]) -> None:
            for it in items:
                key = " ".join((it.get("text") or "").split())[:200]
                if key and key not in seen:
                    seen.add(key)
                    collected.append({"text": it.get("text", ""),
                                      "authored_by_user": bool(it.get("authored_by_user", True)),
                                      "truncated": bool(it.get("truncated"))})

        def _own_count() -> int:
            return sum(1 for c in collected if c["authored_by_user"])

        # Guard BEFORE reading anything.
        ck = _checkpoint()
        if ck["checkpoint"]:
            return self._read_posts_result(collected, ck, "checkpoint", 0)

        # Settle wait: FB renders the timeline progressively after navigation. Poll (read-only)
        # until real post articles appear or a budget elapses, so we don't read an empty top.
        def _article_count() -> int:
            return int(self._safe(lambda: self._page.evaluate(
                "() => document.querySelectorAll('[role=article]').length")) or 0)
        for _ in range(12):                       # up to ~6s waiting for the feed to render
            if cancellation.active_cancelled():
                return _cancelled_result(0)
            if _article_count() >= 2:
                break
            time.sleep(0.5)

        # Structure probe (server log only): what page are we actually on + what selectors
        # exist? Pins down a 0-posts run — wrong page object vs FB structure (iframe / different
        # role) vs not-loaded. Never sent to the model.
        try:
            diag = self._safe(lambda: self._page.evaluate(self._PROFILE_DIAG_JS)) or {}
            logger.info("profile_struct_probe: %r | pages=%d", diag,
                        len(self._context.pages) if self._context else -1)
        except Exception:  # noqa: BLE001
            pass

        # DOM read of [dir=auto] post blocks (fast + accurate). Vision is NO LONGER the primary
        # path: it was slow (multiple AI calls → ~140s action_timeout) and, after the model
        # upgrade, often yielded too few grounded posts and fell back here anyway. _PROFILE_POSTS_JS
        # now reads the posts straight from the page text, which is where they actually live.
        _merge(_read_view())
        if nav_detected["v"]:                          # a see-more click navigated → abort honestly
            return self._read_nav_aborted_result(collected, ck, 0)
        scrolls = 0
        stagnant = 0
        stopped = "enough" if _own_count() >= max_posts else "bottom"
        while _own_count() < max_posts and scrolls < max_scrolls:
            if cancellation.active_cancelled():
                return _cancelled_result(scrolls)
            prev_count = len(collected)
            # Container-aware JS scroll (no mouse/key that could hit a control). Returns
            # whether the feed actually moved + the current article count.
            sc = self._safe(lambda: self._page.evaluate(self._SCROLL_FEED_JS)) or {}
            scrolls += 1
            if pause_hi > 0:
                deadline = time.monotonic() + random.uniform(
                    max(0, pause_lo) / 1000.0, pause_hi / 1000.0)
                while time.monotonic() < deadline:
                    if cancellation.active_cancelled():
                        return _cancelled_result(scrolls)
                    time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
            ck = _checkpoint()
            if ck["checkpoint"]:
                return self._read_posts_result(collected, ck, "checkpoint", scrolls)
            _merge(_read_view())
            if nav_detected["v"]:                      # see-more navigated mid-scroll → abort
                return self._read_nav_aborted_result(collected, ck, scrolls)
            if _own_count() >= max_posts:
                stopped = "enough"
                break
            # Progress = more posts collected OR the feed visibly scrolled. A virtual list
            # keeps body height constant, so judge by post-count + scroll position — never
            # body.scrollHeight (the concrete 0-posts/早收 bug).
            moved = isinstance(sc, dict) and (sc.get("moved")
                                              or sc.get("after", 0) > sc.get("before", -1))
            grew = len(collected) > prev_count
            if grew or moved:
                stagnant = 0
                stopped = "max_scrolls"
            else:
                stagnant += 1
                if stagnant >= 2:           # two rounds, no new posts AND no movement → bottom
                    stopped = "bottom"
                    break
                stopped = "max_scrolls"
        return self._read_posts_result(collected, ck, stopped, scrolls)

    def _read_nav_aborted_result(self, collected: list, checkpoint: dict, scrolls: int) -> dict:
        """A 「查看更多」 reveal unexpectedly navigated — STOP, do not claim a verified read.
        Honest failure so the caller never learns from a page we accidentally left."""
        return {
            "success": False, "action": "read_profile_posts", "executed": True,
            "verified": False, "error_type": "read_navigated_away",
            "error_message": "讀取時頁面意外跳轉，我已停止，沒有繼續讀也沒有編造。",
            "posts": [], "own_posts": [], "own_post_count": 0,
            "checkpoint": checkpoint, "stopped_reason": "navigated", "scrolls": scrolls,
            "current_url": self._safe(lambda: self._page.url) or "",
        }

    def _read_posts_result(self, collected: list, checkpoint: dict, stopped: str,
                           scrolls: int) -> dict:
        if not collected:   # 0 posts → dump the post-scroll structure so we see what's there now
            try:
                diag = self._safe(lambda: self._page.evaluate(self._PROFILE_DIAG_JS)) or {}
                logger.info("profile_struct_probe_after: %r", diag)
            except Exception:  # noqa: BLE001
                pass
        own = [c for c in collected if c.get("authored_by_user")]
        # Diagnostic (server log only — never to the model): COUNTS only, no post text (privacy).
        # Lengths of the first few posts let us tell 'read real content' from 'UI noise' without
        # logging what the user actually wrote.
        try:
            lengths = [len((c.get("text") or "")) for c in collected[:8]]
            logger.info("profile_posts_read: total=%d own=%d reshare=%d stopped=%s scrolls=%d "
                        "checkpoint=%s post_lengths=%r", len(collected), len(own),
                        len(collected) - len(own), stopped, scrolls,
                        bool(checkpoint.get("checkpoint")), lengths)
        except Exception:  # noqa: BLE001 — logging must never break the read
            pass
        return {
            "success": True, "action": "read_profile_posts", "executed": True,
            "verified": (not checkpoint.get("checkpoint")) and len(own) > 0,
            "posts": collected, "own_posts": own, "own_post_count": len(own),
            "checkpoint": checkpoint, "stopped_reason": stopped, "scrolls": scrolls,
            "current_url": self._safe(lambda: self._page.url) or "",
            "title": self._safe(lambda: self._page.title()) or "",
        }

    def _do_upload_image(self, payload: dict) -> dict:
        """Attach a local image to a file <input> on the page (CDP/isolated path)."""
        return self._upload_to_file_input(payload, "upload_image", "圖片")

    def _do_upload_file(self, payload: dict) -> dict:
        """Attach any allowed local file -- a video for an online editor, a PDF for a
        form -- through the same path images use. One implementation, two names."""
        return self._upload_to_file_input(payload, "upload_file", "檔案")

    def _upload_to_file_input(self, payload: dict, action: str, noun: str) -> dict:
        """Set a local file on the page's file <input> and prove the input took it.

        File inputs are usually hidden behind a 「相片/圖片」button, so we locate the
        input directly (across frames) and set_input_files. Verifies the input
        actually received a file (files.length>0) — clicking a button alone is not
        success.

        Inputs are tried in order of how well their ``accept`` fits the file.
        Playwright ignores ``accept``, so on a page with an image picker and a video
        picker the first input would take the video, report files=1, and the site
        would do nothing with it -- a verified upload of the wrong thing."""
        import os as _os

        from app.browser import form_interaction

        local_path = (payload.get("local_path") or "").strip()
        if not local_path or not _os.path.isfile(local_path):
            return {"success": False, "action": action, "executed": False,
                    "verified": False, "error_type": "file_not_found",
                    "error_message": f"找不到要上傳的{noun}：{local_path}"}
        # Collect file inputs from the main frame + child frames.
        frames = [self._page] + list(self._safe(lambda: self._page.frames) or [])
        inputs = []
        for fr in frames:
            try:
                inputs.extend(fr.query_selector_all("input[type=file]"))
            except Exception:  # noqa: BLE001
                continue
        if not inputs:
            return {"success": False, "action": action, "executed": False,
                    "verified": False, "error_type": "no_file_input",
                    "error_message": f"頁面上找不到{noun}上傳欄位（input[type=file]）。"}
        accepts = [str(self._safe(lambda el=el: el.get_attribute("accept")) or "")
                   for el in inputs]
        order = form_interaction.rank_file_inputs(accepts, _os.path.basename(local_path))
        last_err = ""
        for index in order:
            inp = inputs[index]
            try:
                inp.set_input_files(local_path, timeout=3000)
                count = self._safe(lambda: inp.evaluate("el => el.files ? el.files.length : 0")) or 0
                if count and int(count) > 0:
                    return {"success": True, "action": action, "executed": True,
                            "verified": True, "file_count": int(count),
                            "input_accept": accepts[index],
                            "verification_evidence": ["file_input_received", f"files={count}"]}
            except Exception as e:  # noqa: BLE001
                last_err = f"{type(e).__name__}: {e}"
                continue
        return {"success": False, "action": action, "executed": True,
                "verified": False, "error_type": "upload_unverified",
                "error_message": f"已嘗試設定檔案但無法確認{noun}進入欄位。" + (f"（{last_err}）" if last_err else "")}

    def _do_snapshot(self, payload: dict) -> dict:
        from app.browser import snapshot as snap

        max_elements = int(payload.get("max_elements", 200) or 200)
        result = snap.build_snapshot(self._page, self._registry, max_elements=max_elements)
        result["success"] = True
        result["action"] = "snapshot"
        self._candidates = {}  # snapshot invalidates any prior candidate set
        return result

    def _do_find_candidates(self, payload: dict) -> dict:
        """Objective candidate extraction from the CURRENT snapshot registry.

        Filters by roles + query and reports per-candidate objective features. Does
        NOT pick a winner (the ranker / LLM decides). Stores candidate_id->node so
        browser_click_candidate can act on the choice.
        """
        from app.agent.text_match import relevance

        query = payload.get("query", "") or ""
        roles = payload.get("roles") or []
        max_candidates = int(payload.get("max_candidates", 20) or 20)

        recs = list(self._registry._by_ref.values())
        scored = []
        for rec in recs:
            role = rec.get("role", "")
            if roles and role not in roles:
                continue
            rel = 0.0
            if query:
                rel = max(relevance(query, rec.get("name") or ""),
                          relevance(query, rec.get("text") or ""))
            scored.append((rel, rec))
        scored.sort(key=lambda t: (t[0], bool(t[1].get("in_viewport")),
                                   not bool(t[1].get("is_ad_like"))), reverse=True)
        scored = scored[:max_candidates]

        self._candidates = {}
        out = []
        for i, (rel, rec) in enumerate(scored, start=1):
            cid = f"c{i}"
            self._candidates[cid] = {"token": rec.get("token"),
                                     "frame_index": rec.get("frame_index", 0),
                                     "occurrence": 0, "name": rec.get("name"),
                                     "href": rec.get("href")}
            out.append({
                "candidate_id": cid, "ref": rec.get("ref"), "role": rec.get("role"),
                "name": rec.get("name"), "text": rec.get("text"), "href": rec.get("href"),
                "visible": rec.get("visible"), "in_viewport": rec.get("in_viewport"),
                "enabled": rec.get("enabled"),
                "is_ad_like": rec.get("is_ad_like"), "is_sponsored_like": rec.get("is_sponsored_like"),
                "bounds": rec.get("bounds"),
                "score_features": {"relevance": round(rel, 3),
                                   "in_viewport": bool(rec.get("in_viewport")),
                                   "ad_like": bool(rec.get("is_ad_like"))},
            })
        return {"success": True, "action": "find_candidates", "candidates": out,
                "count": len(out), "revision": self._registry.revision}

    _MEDIA_JS = ("()=>{const v=document.querySelector('video,audio');"
                 "return v?{found:true,paused:v.paused,currentTime:v.currentTime,"
                 "readyState:v.readyState,duration:v.duration||0}:{found:false};}")

    def _do_verify_media(self, payload: dict) -> dict:
        """Generic media-playing verification (no site-specific logic)."""
        m1 = self._safe(lambda: self._page.evaluate(self._MEDIA_JS)) or {"found": False}
        url = self._page.url
        if not m1.get("found"):
            return {"success": False, "action": "verify_media", "executed": True,
                    "verified": False, "error_type": "no_media_element",
                    "verification_evidence": [], "url": url}
        t1 = m1.get("currentTime") or 0.0
        if m1.get("paused"):
            self._safe(lambda: self._page.evaluate(
                "()=>{const v=document.querySelector('video,audio');if(v){try{v.play();}catch(e){}}}"))
        self._safe(lambda: self._page.wait_for_timeout(900))
        m2 = self._safe(lambda: self._page.evaluate(self._MEDIA_JS)) or {"found": False}
        t2 = m2.get("currentTime") or 0.0
        evidence = ["media_element_present"]
        if m2.get("paused") is False:
            evidence.append("media_paused_false")
        if t2 > t1 + 0.05:
            evidence.append("current_time_increased")
        verified = "current_time_increased" in evidence or (
            "media_paused_false" in evidence and (m2.get("readyState") or 0) >= 2)
        return {"success": bool(verified), "action": "verify_media", "executed": True,
                "verified": bool(verified), "verification_evidence": evidence,
                "url": url, "media": m2}

    # ---- ref resolution (descriptor-based; never index nth-of-type) ----
    def _frame_for(self, rec: dict):
        frames = self._page.frames
        fi = rec.get("frame_index", 0) or 0
        if 0 <= fi < len(frames):
            f = frames[fi]
            furl = rec.get("frame_url")
            if not furl or self._safe(lambda: f.url) == furl:
                return f
        # fall back to matching by URL
        furl = rec.get("frame_url")
        if furl:
            for f in frames:
                if self._safe(lambda: f.url) == furl:
                    return f
        return frames[0] if frames else None

    def _resolve_locator(self, rec: dict):
        """Resolve a descriptor to a UNIQUE Locator.

        Priority: get_by_role(role,name) -> id / stable data attr -> label ->
        text+tag -> CSS (from id/href only, never nth-of-type). Returns
        (locator, strategy, None) or (None, None, error_type).
        """
        frame = self._frame_for(rec)
        if frame is None:
            return None, None, "stale_element_ref"
        token = rec.get("token") or ""
        role = rec.get("role") or ""
        name = (rec.get("name") or "").strip()
        rid = rec.get("id") or ""
        href = rec.get("href") or ""
        roles_ok = {"button", "link", "textbox", "searchbox", "combobox",
                    "checkbox", "radio", "menuitem", "tab", "option"}
        ambiguous = {"v": False, "loc": None, "frame": frame}

        def uniq(make):
            try:
                loc = make()
                c = loc.count()
            except Exception:  # noqa: BLE001
                return None
            if c == 1:
                return loc
            if c > 1:
                ambiguous["v"] = True
                if ambiguous["loc"] is None:
                    ambiguous["loc"] = loc  # remember first ambiguous match set
            return None

        # 1) role + accessible name (exact)
        if name and role in roles_ok:
            loc = uniq(lambda: frame.get_by_role(role, name=name, exact=True))
            if loc:
                return loc, "role+name", None
        # 2) id, then stable data attribute (token)
        if rid:
            loc = uniq(lambda: frame.locator("#" + _css_escape(rid)))
            if loc:
                return loc, "id", None
        if token:
            loc = uniq(lambda: frame.locator(f'[data-xiaoyan-ref="{token}"]'))
            if loc:
                return loc, "data-ref", None
        # 3) label
        if name and role in {"textbox", "searchbox", "combobox", "checkbox", "radio"}:
            loc = uniq(lambda: frame.get_by_label(name, exact=True))
            if loc:
                return loc, "label", None
        # 4) text + tag (role, non-exact)
        if name and role in {"button", "link", "menuitem", "tab", "option"}:
            loc = uniq(lambda: frame.get_by_role(role, name=name))
            if loc:
                return loc, "text", None
        # 5) CSS from id / href ONLY (never index nth-of-type)
        if rid:
            loc = uniq(lambda: frame.locator("#" + _css_escape(rid)))
            if loc:
                return loc, "css", None
        elif role == "link" and href:
            loc = uniq(lambda: frame.locator(f'a[href="{_css_escape_attr(href)}"]'))
            if loc:
                return loc, "css", None

        if ambiguous["v"]:
            self._last_ambiguous = (ambiguous["frame"], ambiguous["loc"])
            return None, None, "ambiguous_element"
        if not (token or rid or name):
            return None, None, "element_not_found"
        return None, None, "stale_element_ref"

    def _enumerate_candidates(self, frame, loc, rec: dict, max_n: int = 8) -> list[dict]:
        """Turn an ambiguous match set into objective candidates (candidate_id->node).

        All matches share the rec's role+name (that's why it was ambiguous), so we
        store role+name+occurrence to re-resolve at click time even if the stable
        token was wiped by a re-render.
        """
        self._candidates = {}
        out = []
        try:
            total = min(loc.count(), max_n)
        except Exception:  # noqa: BLE001
            total = 0
        try:
            fi = self._page.frames.index(frame)
        except Exception:  # noqa: BLE001
            fi = 0
        role = rec.get("role") or ""
        name = (rec.get("name") or "").strip()
        for i in range(total):
            el = loc.nth(i)
            token = self._safe(lambda: el.get_attribute("data-xiaoyan-ref"))
            href = self._safe(lambda: el.get_attribute("href")) or ""
            box = self._safe(lambda: el.bounding_box()) or {}
            cid = f"c{i + 1}"
            self._candidates[cid] = {"token": token, "frame_index": fi, "occurrence": i,
                                     "role": role, "name": name, "href": href}
            out.append({"candidate_id": cid, "role": role, "name": name, "href": href,
                        "visible": bool(box), "bounds": box})
        return out

    def _do_act_by_ref(self, payload: dict) -> dict:
        ref = payload.get("target_ref", "")
        act = payload.get("act", "")
        revision = payload.get("revision")
        candidate_id = payload.get("candidate_id")

        # Candidate-id path: resolve a previously enumerated candidate directly.
        if candidate_id:
            cand = self._candidates.get(candidate_id)
            if not cand:
                return {"success": False, "action": "act_by_ref", "error_type": "unknown_candidate",
                        "needs_new_snapshot": True,
                        "error_message": f"Unknown candidate_id {candidate_id}; find candidates again."}
            loc = self._candidate_locator(cand)
            if loc is None:
                return {"success": False, "action": "act_by_ref", "error_type": "stale_element_ref",
                        "needs_new_snapshot": True,
                        "error_message": "Candidate is no longer present; snapshot again."}
            return self._act(loc, act, payload, ref=candidate_id, strategy="candidate")

        rec = self._registry.resolve(ref, revision)
        if not rec:
            # revision mismatch / unknown ref -> stale immediately, no waiting
            return {"success": False, "action": "act_by_ref", "error_type": "stale_element_ref",
                    "needs_new_snapshot": True, "ref": ref,
                    "error_message": "Element reference is stale (snapshot revision changed). "
                                     "Call browser_snapshot again."}
        loc, strategy, err = self._resolve_locator(rec)
        if loc is None:
            result = {"success": False, "action": "act_by_ref", "error_type": err,
                      "needs_new_snapshot": err != "ambiguous_element", "ref": ref,
                      "resolved_by": None,
                      "error_message": f"Could not resolve ref {ref} ({err})."}
            if err == "ambiguous_element":
                frame, amb = getattr(self, "_last_ambiguous", (None, None))
                cands = self._enumerate_candidates(frame, amb, rec) if amb is not None else []
                result.update({
                    "candidate_count": len(cands), "candidates": cands,
                    "recommended_action": "select_candidate",
                    "error_message": f"Ref {ref} matched {len(cands)} elements. "
                                     "Pick one with candidate_id (browser_click_candidate "
                                     "or browser_click with candidate_id).",
                })
            return result
        return self._act(loc, act, payload, ref=ref, strategy=strategy)

    def _candidate_locator(self, cand: dict):
        frames = self._page.frames
        fi = cand.get("frame_index", 0) or 0
        frame = frames[fi] if 0 <= fi < len(frames) else self._page.main_frame
        token = cand.get("token")
        if token:
            loc = frame.locator(f'[data-xiaoyan-ref="{token}"]')
            if self._safe(lambda: loc.count()) == 1:
                return loc
        occ = cand.get("occurrence", 0)
        role = cand.get("role") or ""
        name = (cand.get("name") or "").strip()
        # fallback: re-match the same role+name set and pick the same occurrence
        roles_ok = {"button", "link", "textbox", "searchbox", "combobox",
                    "checkbox", "radio", "menuitem", "tab", "option"}
        if name and role in roles_ok:
            loc = frame.get_by_role(role, name=name, exact=True)
            try:
                if loc.count() > occ:
                    return loc.nth(occ)
            except Exception:  # noqa: BLE001
                pass
        if name:
            loc = frame.get_by_text(name, exact=True)
            try:
                if loc.count() > occ:
                    return loc.nth(occ)
            except Exception:  # noqa: BLE001
                pass
        return None

    def _element_meta(self, loc) -> dict:
        """Read a resolved element's real shape (tag/type/role/editable)."""
        meta = self._safe(lambda: loc.evaluate(
            "(e)=>({tag:e.tagName?e.tagName.toLowerCase():'',"
            "type:(e.getAttribute&&e.getAttribute('type'))||'',"
            "role:(e.getAttribute&&e.getAttribute('role'))||'',"
            "aria:(e.getAttribute&&e.getAttribute('aria-label'))||'',"
            "title:(e.getAttribute&&e.getAttribute('title'))||'',"
            "text:(e.innerText||e.textContent||'').trim().slice(0,80),"
            "editable:!!e.isContentEditable})"))
        return meta or {}

    def _is_close_like_click(self, loc) -> bool:
        meta = self._element_meta(loc)
        label = " ".join(str(meta.get(k, "") or "") for k in
                         ("aria", "title", "text", "role", "type")).strip().lower()
        close_words = ("關閉", "关闭", "close", "discard", "捨棄", "取消", "cancel",
                       "×", "✕", "✖")
        return any(w in label for w in close_words)

    # ---- generic form interaction (§8) ----
    def _resolve_ref_payload(self, payload: dict):
        """Shared ref/candidate resolution for the form actions.
        Returns (locator, strategy, error_dict_or_None)."""
        candidate_id = payload.get("candidate_id")
        if candidate_id:
            cand = self._candidates.get(candidate_id)
            if not cand:
                return None, None, {"success": False, "error_type": "unknown_candidate",
                                    "needs_new_snapshot": True,
                                    "error_message": f"Unknown candidate_id {candidate_id}."}
            loc = self._candidate_locator(cand)
            if loc is None:
                return None, None, {"success": False, "error_type": "stale_element_ref",
                                    "needs_new_snapshot": True,
                                    "error_message": "Candidate no longer present."}
            return loc, "candidate", None
        ref = payload.get("target_ref", "")
        rec = self._registry.resolve(ref, payload.get("revision"))
        if not rec:
            return None, None, {"success": False, "error_type": "stale_element_ref",
                                "needs_new_snapshot": True, "ref": ref,
                                "error_message": "Element reference is stale. Snapshot again."}
        loc, strategy, err = self._resolve_locator(rec)
        if loc is None:
            return None, None, {"success": False, "error_type": err, "ref": ref,
                                "needs_new_snapshot": err != "ambiguous_element",
                                "error_message": f"Could not resolve ref {ref} ({err})."}
        return loc, strategy, None

    def _do_inspect_form(self, payload: dict) -> dict:
        """Summarize operable form fields from the CURRENT snapshot registry,
        each tagged with the correct interaction action (no per-site logic)."""
        from app.browser import form_interaction as fi

        fields = []
        for rec in self._registry._by_ref.values():
            role = rec.get("role", "")
            tag = rec.get("tag", "")
            t = rec.get("type", "") or ""
            plan = fi.decide_action(role, tag, t)
            if role in ("textbox", "searchbox", "combobox", "checkbox", "radio") \
                    or tag in ("input", "select", "textarea"):
                fields.append({
                    "ref": rec.get("ref"), "role": role, "tag": tag, "type": t,
                    "name": rec.get("name"), "value": rec.get("value"),
                    "recommended_action": plan["action"], "supported": plan["supported"],
                })
        return {"success": True, "action": "inspect_form", "fields": fields,
                "count": len(fields), "revision": self._registry.revision}

    def _do_get_options(self, payload: dict) -> dict:
        loc, strategy, err = self._resolve_ref_payload(payload)
        if err:
            err["action"] = "get_options"
            return err
        meta = self._element_meta(loc)
        if meta.get("tag") != "select" and meta.get("role") not in ("combobox", "listbox"):
            return {"success": False, "action": "get_options",
                    "error_type": "not_a_select", "element": meta,
                    "error_message": "這個元素不是下拉選單。"}
        opts = self._safe(lambda: loc.evaluate(
            "(e)=>Array.from(e.options||[]).map(o=>({value:o.value,label:(o.label||o.text||'').trim(),"
            "selected:o.selected}))")) or []
        return {"success": True, "action": "get_options", "resolved_by": strategy,
                "options": opts, "count": len(opts)}

    def _do_select_option(self, payload: dict) -> dict:
        loc, strategy, err = self._resolve_ref_payload(payload)
        if err:
            err["action"] = "select_option"
            return err
        value = payload.get("value")
        label = payload.get("label")
        try:
            if value is not None and str(value) != "":
                loc.select_option(value=str(value), timeout=2500)
            elif label is not None and str(label) != "":
                loc.select_option(label=str(label), timeout=2500)
            else:
                return {"success": False, "action": "select_option",
                        "error_type": "no_option_specified",
                        "error_message": "需要提供 value 或 label。"}
        except Exception as e:  # noqa: BLE001
            return {"success": False, "action": "select_option", "resolved_by": strategy,
                    "error_type": "select_failed", "error_message": f"{type(e).__name__}: {e}"}
        chosen = self._safe(lambda: loc.evaluate(
            "(e)=>{const o=e.options&&e.options[e.selectedIndex];return o?{value:o.value,"
            "label:(o.label||o.text||'').trim()}:null;}"))
        verified = bool(chosen) and (
            (value is not None and str(chosen.get("value")) == str(value))
            or (label is not None and chosen.get("label") == label))
        return {"success": True, "action": "select_option", "resolved_by": strategy,
                "executed": True, "verified": bool(verified), "selected": chosen,
                "verification_evidence": ["option_selected"] if verified else []}

    def _do_set_field(self, payload: dict) -> dict:
        """Generic: read the element's real shape and drive the correct op."""
        from app.browser import form_interaction as fi

        loc, strategy, err = self._resolve_ref_payload(payload)
        if err:
            err["action"] = "set_field"
            return err
        meta = self._element_meta(loc)
        desired = payload.get("value")
        plan = fi.decide_action(meta.get("role", ""), meta.get("tag", ""),
                                meta.get("type", ""), editable=bool(meta.get("editable")),
                                desired=desired)
        action = plan["action"]
        if action == fi.UNSUPPORTED:
            return {"success": False, "action": "set_field", "error_type": "unsupported_element",
                    "element": meta, "error_message": plan["reason"]}
        if action == fi.FILL:
            return self._act(loc, "fill", {"text": str(desired or "")}, ref=payload.get("target_ref", ""),
                             strategy=strategy)
        if action == fi.SELECT_OPTION:
            p = dict(payload)
            # accept the desired value as either option value or label
            p.setdefault("label", str(desired) if desired is not None else None)
            p["value"] = desired
            return self._do_select_option(p)
        if action in (fi.CHECK, fi.UNCHECK):
            try:
                (loc.check if action == fi.CHECK else loc.uncheck)(timeout=2500)
            except Exception as e:  # noqa: BLE001
                return {"success": False, "action": "set_field", "resolved_by": strategy,
                        "error_type": "check_failed", "error_message": f"{type(e).__name__}: {e}"}
            state = self._safe(lambda: loc.is_checked())
            return {"success": True, "action": "set_field", "resolved_by": strategy,
                    "executed": True, "verified": state == (action == fi.CHECK),
                    "checked": state, "verification_evidence": ["checkbox_state_set"]}
        if action == fi.CLICK:
            return self._click_with_evidence(loc, payload.get("target_ref", ""), strategy)
        if action == fi.SET_FILES:
            files = payload.get("files") or ([str(desired)] if desired else [])
            if isinstance(files, str):
                files = [files]
            # The upload boundary, here too: `value` can carry a path the tool layer
            # never saw as a file, and this is the last step before the page gets it.
            from app.agent import safety

            for f in files:
                ok, why = safety.upload_file_allowed(str(f))
                if not ok:
                    return {"success": False, "action": "set_field", "executed": False,
                            "error_type": "upload_file_not_allowed", "reason": why,
                            "error_message": f"這個檔案不能交給網頁上傳（{why}）。"}
            try:
                loc.set_input_files(files, timeout=2500)
            except Exception as e:  # noqa: BLE001
                return {"success": False, "action": "set_field", "error_type": "set_files_failed",
                        "error_message": f"{type(e).__name__}: {e}"}
            # Read the input back: how many files does the page now hold?
            count = self._safe(lambda: loc.evaluate("el => (el.files ? el.files.length : -1)"))
            verified = isinstance(count, int) and count == len(files) and count > 0
            return {"success": True, "action": "set_field", "resolved_by": strategy,
                    "executed": True, "verified": verified, "files_attached": count,
                    "verification_evidence": ["input_file_count_matches"] if verified
                    else ["input_file_count_unconfirmed"]}
        return {"success": False, "action": "set_field", "error_type": "unknown_action"}

    def _act(self, loc, act: str, payload: dict, ref: str, strategy: str) -> dict:
        try:
            if act == "fill":
                # Form-shape guard: fill() on a <select>/checkbox/radio/button is a
                # contract error — fail fast with the right tool, never long-timeout.
                from app.browser import form_interaction as fi

                meta = self._element_meta(loc)
                wrong = fi.wrong_for_fill(meta.get("role", ""), meta.get("tag", ""),
                                          meta.get("type", ""), editable=bool(meta.get("editable")))
                if wrong:
                    return {"success": False, "action": "act_by_ref", "executed": False,
                            "verified": False, "ref": ref, "resolved_by": strategy,
                            **wrong, "element": meta,
                            "error_message": f"{wrong['reason']}；請改用 {wrong['recommended_tool']}。"}
                text = payload.get("text", "")
                loc.fill(text, timeout=2500)
                actual = self._safe(lambda: loc.input_value(timeout=2000))
                if (actual or "") != text:
                    return {"success": False, "action": "act_by_ref", "error_type": "value_not_set",
                            "executed": True, "verified": False, "ref": ref, "resolved_by": strategy,
                            "expected": text, "actual_value": actual}
                return {"success": True, "action": "act_by_ref", "ref": ref, "resolved_by": strategy,
                        "actual_value": actual, "executed": True, "verified": True,
                        "verification_evidence": ["value_set"]}
            if act == "click":
                if self._is_close_like_click(loc):
                    return {"success": False, "action": "act_by_ref", "error_type": "close_control_forbidden",
                            "executed": False, "verified": False, "ref": ref, "resolved_by": strategy,
                            "error_message": "Refusing to click a close/cancel/discard control during browser automation."}
                return self._click_with_evidence(loc, ref, strategy)
            return {"success": False, "action": "act_by_ref", "error_type": "unknown_act"}
        except Exception as e:  # noqa: BLE001
            msg = f"{type(e).__name__}: {e}"
            etype = "element_not_found" if "Timeout" in msg or "not found" in msg.lower() else "act_failed"
            return {"success": False, "action": "act_by_ref", "error_type": etype,
                    "needs_new_snapshot": etype == "element_not_found", "ref": ref,
                    "resolved_by": strategy, "error_message": msg}

    # ---- click evidence + generic action recovery (§3-4) ----
    def _body_text(self) -> str:
        return self._safe(lambda: self._page.evaluate(
            "()=>document.body?document.body.innerText.slice(0,5000):''")) or ""

    def _page_state(self) -> dict:
        return {"url": self._page.url, "title": self._safe(lambda: self._page.title()),
                "pages": len(self._context.pages), "body": self._body_text()}

    def _evidence_since(self, baseline: dict, dialog_seen: dict | None = None) -> list[str]:
        """Follow any new tab, then diff the page against a baseline. The list of
        observed effects IS the verification — empty means no effect (not faked)."""
        self._safe(lambda: self._page.wait_for_timeout(150))
        cur_pages = len(self._context.pages)
        if cur_pages > baseline["pages"]:  # follow the newly opened tab
            self._page = self._context.pages[-1]
            self._registry.invalidate()
        evidence = []
        if self._page.url != baseline["url"]:
            evidence.append("url_changed")
        if self._safe(lambda: self._page.title()) != baseline["title"]:
            evidence.append("title_changed")
        if cur_pages > baseline["pages"]:
            evidence.append("new_tab")
        if self._body_text() != baseline["body"]:
            evidence.append("dom_changed")
        if dialog_seen and dialog_seen.get("v"):
            evidence.append("dialog_appeared")
        self._last_url = self._page.url
        return evidence

    _BLOCKER_JS = """
    (el) => {
      const r = el.getBoundingClientRect();
      const cx = Math.max(0, Math.min(window.innerWidth-1, r.left + r.width/2));
      const cy = Math.max(0, Math.min(window.innerHeight-1, r.top + r.height/2));
      const top = document.elementFromPoint(cx, cy);
      const covers = !!(top && top !== el && !el.contains(top) && !top.contains(el));
      function desc(n){ if(!n) return null; const s=getComputedStyle(n); return {
        tag:n.tagName?n.tagName.toLowerCase():'', id:n.id||'',
        role:(n.getAttribute&&n.getAttribute('role'))||'',
        text:((n.innerText||'').trim()).slice(0,60),
        z_index:s.zIndex, position:s.position, opacity:s.opacity,
        pointer_events:s.pointerEvents,
        visible: s.visibility!=='hidden' && s.display!=='none'
      };}
      const blockers=[]; let n=top, depth=0;
      while(n && n!==el && depth<6){ blockers.push(desc(n)); n=n.parentElement; depth++; }
      let rec='retry';
      if(covers){
        const t=(top.innerText||'').toLowerCase();
        const pos=getComputedStyle(top).position;
        if(/cookie|accept|同意|接受|got it|我知道/.test(t)) rec='close_overlay';
        else if(pos==='fixed'||pos==='absolute'||pos==='sticky') rec='wait';
        else rec='dom_click';
      }
      return {center:{x:cx,y:cy}, target_bounds:{x:r.left,y:r.top,width:r.width,height:r.height},
              top_element_at_center:desc(top), covers_target:covers,
              blocking_elements: covers?blockers:[], recommended_recovery: covers?rec:'retry'};
    }
    """

    def _inspect_blockers(self, locator) -> dict:
        return self._safe(lambda: locator.evaluate(self._BLOCKER_JS)) or {"covers_target": False}

    def _is_submit_like(self, locator) -> bool:
        r = self._safe(lambda: locator.evaluate(
            "(e)=>{const t=e.tagName?e.tagName.toLowerCase():'';"
            "const ty=((e.getAttribute&&e.getAttribute('type'))||'').toLowerCase();"
            "const isBtn=t==='button'||(t==='input'&&['submit','button','image'].includes(ty));"
            "const inForm=!!(e.form||(e.closest&&e.closest('form')));"
            "return isBtn||inForm;}"))
        return bool(r)

    def _click_with_evidence(self, locator, ref: str, strategy: str = "") -> dict:
        """Click and gather real evidence of an effect; on a blocked/intercepted
        click, run generic recovery (§3) instead of giving up or retrying the same
        plain click. Honest: verified only when a real page change is observed."""
        from app.browser import action_recovery as ar

        baseline = self._page_state()
        dialog_seen = {"v": False}

        def _on_dialog(d):
            dialog_seen["v"] = True
            self._safe(lambda: d.dismiss())

        self._page.on("dialog", _on_dialog)
        try:
            err = None
            try:
                locator.click(timeout=2500)
            except Exception as e:  # noqa: BLE001
                err = e
        finally:
            self._safe(lambda: self._page.remove_listener("dialog", _on_dialog))

        if err is None:
            evidence = self._evidence_since(baseline, dialog_seen)
            return {"success": True, "action": "act_by_ref", "ref": ref, "resolved_by": strategy,
                    "executed": True, "verified": bool(evidence), "strategy_used": "normal_click",
                    "initial_error": None, "recovery_attempts": [],
                    "verification_evidence": evidence,
                    "prev_url": baseline["url"], "current_url": self._page.url,
                    "new_tab": len(self._context.pages) > baseline["pages"]}

        # The click raised. Classify and, if it's a recoverable obstacle, recover.
        initial = ar.classify_click_error(f"{type(err).__name__}: {err}")
        if not ar.is_recoverable(initial):
            return {"success": False, "action": "act_by_ref", "error_type": initial,
                    "executed": False, "verified": False, "ref": ref, "resolved_by": strategy,
                    "needs_new_snapshot": initial in (ar.STALE_ELEMENT, ar.ELEMENT_NOT_FOUND),
                    "error_message": f"{type(err).__name__}: {err}"}

        is_submit = self._is_submit_like(locator)
        ctx = _ClickRecoveryCtx(self, locator)
        rec = ar.recover_click(ctx, is_submit=is_submit, initial_error=initial)
        out = {
            "action": "act_by_ref", "ref": ref, "resolved_by": strategy, "executed": True,
            "success": rec["recovered"], "verified": rec["verified"],
            "strategy_used": rec["strategy_used"], "initial_error": initial,
            "recovery_attempts": rec["recovery_attempts"],
            "verification_evidence": rec["verification_evidence"],
            "current_url": self._page.url,
            "new_tab": len(self._context.pages) > baseline["pages"],
        }
        if not rec["recovered"]:
            out["error_type"] = rec["final_error"]
            out["error_message"] = ("點擊被頁面遮罩擋住，已嘗試等待遮罩消失、捲動聚焦、"
                                    "鍵盤送出與程式點擊等替代方式，但仍未觀察到預期的頁面變化。")
        return out

    def _do_inspect_blockers(self, payload: dict) -> dict:
        loc, strategy, err = self._resolve_ref_payload(payload)
        if err:
            err["action"] = "inspect_blockers"
            return err
        info = self._inspect_blockers(loc)
        info.update({"success": True, "action": "inspect_blockers",
                     "target_ref": payload.get("target_ref"), "resolved_by": strategy})
        return info

    # ---- publish / commit (§5-6) ----
    def _do_find_primary_commit_action(self, payload: dict) -> dict:
        """Find the page's primary commit (publish/submit/post) button generically
        from the current snapshot registry — no per-site selector."""
        from app.browser import commit_action as ca

        recs = list(self._registry._by_ref.values())
        ranked = ca.rank_commit_candidates(recs, payload.get("action_type", "publish"))
        ranked = ranked[: int(payload.get("max_candidates", 10) or 10)]
        return {"success": True, "action": "find_primary_commit_action",
                "candidates": ranked, "count": len(ranked), "revision": self._registry.revision}

    def _inspect_dialogs_raw(self) -> dict:
        from app.browser import outcome_verification as ov

        return self._safe(lambda: self._page.evaluate(ov.DIALOGS_JS)) or {
            "browser_permission_prompts": [], "page_dialogs": [], "modals": [],
            "overlays": [], "confirmation_dialogs": [], "cookie_banners": []}

    def _do_inspect_dialogs(self, payload: dict) -> dict:
        d = self._inspect_dialogs_raw()
        d.update({"success": True, "action": "inspect_dialogs"})
        return d

    def _do_commit_action(self, payload: dict) -> dict:
        """Press the primary commit action, then VERIFY a real outcome (§6).
        Never reports success on click alone. Detects a secondary confirmation."""
        from app.browser import outcome_verification as ov

        loc, strategy, err = self._resolve_ref_payload(payload)
        if err:
            err["action"] = "commit_action"
            return err
        # preflight: the element must be enabled (don't publish a disabled button)
        enabled = self._safe(lambda: loc.is_enabled())
        if enabled is False:
            return {"success": False, "action": "commit_action", "executed": False,
                    "verified": False, "error_type": "commit_disabled",
                    "error_message": "發布按鈕目前無法點擊（可能尚未完成必填或上傳）。"}

        # Baseline editor content so 'editor_cleared' means it WENT empty (not
        # that it was empty all along).
        before_editor = self._safe(lambda: self._page.evaluate(ov.EDITOR_TEXT_JS)) or ""
        click = self._click_with_evidence(loc, payload.get("target_ref", ""), strategy)
        self._safe(lambda: self._page.wait_for_timeout(400))
        sig = self._safe(lambda: self._page.evaluate(ov.SIGNALS_JS)) or {}
        after_editor = self._safe(lambda: self._page.evaluate(ov.EDITOR_TEXT_JS)) or ""
        sig["editor_cleared"] = bool(before_editor) and not after_editor
        ev = click.get("verification_evidence", []) or []
        if "url_changed" in ev:
            sig["button_changed"] = True  # navigation away from the editor is a real change
        verdict = ov.classify_publish_evidence(sig)

        dialogs = self._inspect_dialogs_raw()
        secondary = dialogs.get("confirmation_dialogs") or []
        if secondary and not verdict["verified"]:
            return {"success": False, "action": "commit_action", "executed": True,
                    "verified": False, "state": "secondary_confirmation_required",
                    "secondary": secondary[0], "verification_evidence": []}

        return {"success": bool(verdict["verified"]), "action": "commit_action",
                "executed": True, "verified": bool(verdict["verified"]),
                "outcome": verdict["outcome"], "strength": verdict["strength"],
                "verification_evidence": verdict["evidence"],
                "post_url": verdict["post_url"], "content_id": verdict["content_id"],
                "strategy_used": click.get("strategy_used")}

    def _do_strip_refs(self, payload: dict) -> dict:
        """Test/internal: remove all data-xiaoyan-ref tokens to simulate a dynamic
        re-render that keeps same-named nodes. NOT a registered LLM tool."""
        n = self._safe(lambda: self._page.evaluate(
            "()=>{const els=document.querySelectorAll('[data-xiaoyan-ref]');"
            "els.forEach(e=>e.removeAttribute('data-xiaoyan-ref'));return els.length;}"))
        return {"success": True, "action": "strip_refs", "stripped": n or 0}

    def _do_press_key(self, payload: dict) -> dict:
        key = (payload.get("key") or "").strip()
        if not key:
            return self._err("press_key_failed", "No key provided.")
        norm = "+".join(part.strip().lower() for part in key.replace("-", "+").split("+")
                        if part.strip())
        if norm in {"ctrl+w", "control+w", "ctrl+shift+w", "control+shift+w",
                    "alt+f4", "cmd+w", "meta+w"}:
            return self._err("close_page_shortcut_forbidden",
                             "This key can close a tab or window and is not allowed.")
        prev = self._page.url
        self._page.keyboard.press(key)
        self._last_url = self._page.url
        return {"success": True, "action": "press_key", "key": key,
                "prev_url": prev, "current_url": self._page.url}

    def _do_wait(self, payload: dict) -> dict:
        # §3: a long wait must poll the cancel token so a stop takes effect
        # promptly instead of blocking the whole task for up to 15s.
        from app.agent import cancellation

        ms = int(payload.get("ms", 500))
        ms = max(0, min(ms, 15000))
        waited = 0
        slice_ms = 250
        while waited < ms:
            if cancellation.active_cancelled():
                return {"success": True, "action": "wait", "waited_ms": waited,
                        "cancelled": True}
            step = min(slice_ms, ms - waited)
            self._page.wait_for_timeout(step)
            waited += step
        return {"success": True, "action": "wait", "waited_ms": waited}

    def _do_screenshot(self, payload: dict) -> dict:
        import uuid

        from app import paths

        data = self._page.screenshot()
        paths.SCREENSHOTS_PATH.mkdir(parents=True, exist_ok=True)
        stamp = uuid.uuid4().hex[:12]
        out = paths.SCREENSHOTS_PATH / f"shot_{stamp}.png"
        out.write_bytes(data)
        # Deliberately NOT artifact_id: this id is invented here and the artifact store
        # has never seen it. Calling it one made the tracker believe registration had
        # already happened, so it skipped it and the envelope dropped an id nothing
        # could resolve. local_path is what the tracker needs.
        return {"success": True, "action": "screenshot", "shot_id": stamp,
                "local_path": str(out), "bytes": len(data), "mime_type": "image/png"}

    # --- helpers ---
    @staticmethod
    def _safe(fn):
        try:
            return fn()
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _err(error_type: str, message: str) -> dict:
        return {"success": False, "error_type": error_type, "error_message": message}


class _ClickRecoveryCtx:
    """Adapter that performs ONE recovery strategy with Playwright and reports
    {executed, verified, evidence}. Runs inside the worker thread; the ordering
    decisions live in app.browser.action_recovery (pure + tested)."""

    def __init__(self, worker: "BrowserWorker", locator):
        self._w = worker
        self._loc = locator

    def _with_evidence(self, do_action) -> dict:
        w = self._w
        baseline = w._page_state()
        dialog_seen = {"v": False}

        def _on_dialog(d):
            dialog_seen["v"] = True
            w._safe(lambda: d.dismiss())

        w._page.on("dialog", _on_dialog)
        try:
            executed = bool(do_action())
        except Exception as e:  # noqa: BLE001 — a blocked strategy is just not executed
            executed = False
            note = f"{type(e).__name__}: {e}"
        else:
            note = ""
        finally:
            w._safe(lambda: w._page.remove_listener("dialog", _on_dialog))
        evidence = w._evidence_since(baseline, dialog_seen) if executed else []
        return {"executed": executed, "verified": bool(evidence),
                "evidence": evidence, "note": note}

    def _wait_overlay_then_click(self) -> bool:
        w, loc = self._w, self._loc
        info = w._inspect_blockers(loc)
        # Bounded conditional wait for the overlay to clear (not blind sleeping).
        if info.get("covers_target"):
            for _ in range(14):  # up to ~2.1s
                w._safe(lambda: w._page.wait_for_timeout(150))
                if not w._inspect_blockers(loc).get("covers_target"):
                    break
        w._safe(lambda: loc.scroll_into_view_if_needed(timeout=1000))
        w._safe(lambda: loc.focus(timeout=1000))
        loc.click(timeout=1500)
        return True

    def execute_step(self, step: str) -> dict:
        from app.browser import action_recovery as ar

        w, loc = self._w, self._loc
        if step == ar.WAIT_AND_RETRY:
            return self._with_evidence(self._wait_overlay_then_click)
        if step == ar.KEYBOARD_ENTER:
            def _enter():
                w._safe(lambda: loc.focus(timeout=1000))
                w._page.keyboard.press("Enter")
                return True
            return self._with_evidence(_enter)
        if step == ar.KEYBOARD_SPACE:
            def _space():
                w._safe(lambda: loc.focus(timeout=1000))
                w._page.keyboard.press("Space")
                return True
            return self._with_evidence(_space)
        if step == ar.REQUEST_SUBMIT:
            def _submit():
                return loc.evaluate(
                    "(e)=>{const f=e.form||(e.closest&&e.closest('form'));"
                    "if(!f) return false; if(f.requestSubmit) f.requestSubmit(); "
                    "else f.submit(); return true;}")
            return self._with_evidence(_submit)
        if step == ar.DOM_DISPATCH_CLICK:
            def _dom():
                loc.evaluate("(e)=>e.dispatchEvent(new MouseEvent('click',"
                             "{bubbles:true,cancelable:true,view:window}))")
                return True
            return self._with_evidence(_dom)
        if step == ar.JS_CLICK:
            def _js():
                loc.evaluate("(e)=>e.click()")
                return True
            return self._with_evidence(_js)
        return {"executed": False, "verified": False, "evidence": [], "note": "unknown_step"}
