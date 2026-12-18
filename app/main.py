"""小言 AI (Xiaoyan AI) — FastAPI application entry point.

Startup order: ensure runtime dirs → print the canonical-path banner (and assert
nothing leaks into legacy xiaoyan) → init DB → audit tool contracts → prewarm
the browser worker. The single execution path is /api/chat → router → loop.
"""

from __future__ import annotations

import os
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app import RELEASE_VERSION, paths
from app.config import get_settings
from app.logging_setup import get_logger, print_startup_banner
from app.tools import registry

logger = get_logger("app.main")


def _assignment_preview() -> bool:
    import os

    return os.environ.get("XIAOYAN_ASSIGNMENT_PREVIEW") == "1"


def _start_provider_health_probe() -> None:
    """Refresh provider health without delaying Xiaoyan startup readiness."""
    try:
        from app.providers import http_client_factory

        logger.info("provider TLS backend: %s", http_client_factory.info())
    except Exception as e:  # noqa: BLE001
        logger.warning("provider TLS backend check skipped: %s", e)

    def _run() -> None:
        try:
            # Startup diagnostics must not compete with the user's first command
            # for network/TLS/CPU.  Wait for a short genuinely-idle window; a
            # continuous stream of turns keeps priority over this background probe.
            idle_since = None
            deadline = time.monotonic() + 30.0
            while time.monotonic() < deadline:
                from app.agent import cancellation

                if cancellation.active() is None:
                    idle_since = idle_since or time.monotonic()
                    if time.monotonic() - idle_since >= 3.0:
                        break
                else:
                    idle_since = None
                time.sleep(0.25)
            from app.providers import provider_health

            bh = provider_health.check(force=True, timeout=6.0)
            logger.info("provider health: %s (brain=%s)",
                        bh.get("providers"), (bh.get("brain_state") or {}).get("code"))
        except Exception as e:  # noqa: BLE001
            logger.warning("provider health probe skipped: %s", e)

    threading.Thread(target=_run, name="provider-health-probe", daemon=True).start()


def _refresh_agent_loop_health_if_ready() -> None:
    from app.runtime import heartbeat, lifecycle

    if lifecycle.accepts_new_task():
        heartbeat.beat("agent_loop", healthy=True, detail="ready")


def _sync_voice_wake_name() -> str:
    """Restore the persisted assistant name into the in-memory voice runtime."""
    from app.voice import runtime as voice_runtime
    from app.voice import wake_names

    assistant_name = wake_names.configured_name()
    voice_runtime.configure(wakeword=assistant_name)
    return assistant_name


def _quiet_closed_connection_noise(loop, context) -> None:
    """Drop one known-harmless Windows asyncio error, pass every other one on.

    When a client (the orb, a browser tab) closes its connection first, the Proactor
    transport's cleanup calls shutdown() on a socket the other side already reset and
    logs 「ConnectionResetError: [WinError 10054]」 with a full traceback. Nothing is
    wrong - the request had finished - but the owner's app.log held 240 of these,
    and they buried the errors that did matter.
    """
    exc = context.get("exception")
    handle = str(context.get("handle") or context.get("message") or "")
    if isinstance(exc, ConnectionResetError) and "_call_connection_lost" in handle:
        return
    loop.default_exception_handler(context)


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        # Before anything reads the screen: one coordinate space for the whole run
        # (app/desktop/dpi_scaling.prepare_process says why).
        from app.desktop import dpi_scaling

        _dpi = dpi_scaling.prepare_process()
        (logger.info if _dpi["ok"] else logger.warning)(
            "dpi awareness at start: %s -> %s%s", _dpi["before"], _dpi["after"],
            "" if _dpi["ok"] else " (not per-monitor: positions may be off on a scaled display)")
    except Exception:  # noqa: BLE001 - never worth a failed start
        pass
    paths.ensure_dirs()
    print_startup_banner()
    try:
        import asyncio as _asyncio

        _asyncio.get_running_loop().set_exception_handler(_quiet_closed_connection_noise)
    except Exception:  # noqa: BLE001 - quieter logs are never worth a failed start
        pass
    try:
        # A freeze writes down what every thread was doing (app/runtime/stall_dump.py).
        from app.runtime import stall_dump

        stall_dump.start()
    except Exception:  # noqa: BLE001 - a diagnostic is never worth a failed start
        pass

    # Runtime lifecycle + heartbeat (Phase 1): mark the service starting, register
    # the api heartbeat. The Agent Core / Interrupt Channel are untouched.
    from app.runtime import heartbeat, lifecycle

    lifecycle.set_state(lifecycle.STARTING)
    heartbeat.init()
    heartbeat.beat("api", healthy=True, detail="fastapi_up")

    from app.db.database import init_db

    init_db()
    logger.info("database initialized")
    try:
        from app.runtime import machine_load

        logger.info("machine: %s", machine_load.describe())   # what a slow start or a freeze ran on
    except Exception:  # noqa: BLE001
        pass
    # The database nickname is the single wake-name source. Restore it into the
    # in-memory Web/API voice session on every boot so custom names survive
    # restart and match the native orb path.
    try:
        _sync_voice_wake_name()
    except Exception as e:  # noqa: BLE001
        logger.warning("voice wake-name sync skipped: %s", e)

    # Freeze update-continuity evidence before schedulers, voice, or normal user
    # activity can legitimately mutate local state after the new version starts.
    try:
        from app.runtime import upgrade_guard

        update_check = upgrade_guard.verify_on_startup()
        if update_check.get("available"):
            logger.info("update state preservation: ok=%s checks=%s",
                        update_check.get("ok"), len(update_check.get("checks") or []))
    except Exception as e:  # noqa: BLE001
        logger.warning("update state preservation check failed: %s", e)

    registry.validate_tool_contracts()

    # The owner's everyday folders, where Windows really keeps them (OneDrive moves the
    # Desktop to 「OneDrive\桌面」), are places 小言 may organize - else the desktop could
    # be read but nothing in it moved (another computer, 2026-11-02).
    try:
        from app.files import known_folders

        _adopted = known_folders.ensure_everyday_folders()
        if _adopted:
            logger.info("everyday folders registered: %d", _adopted)
    except Exception as e:  # noqa: BLE001
        logger.warning("real everyday folders not registered: %s", e)

    # Work that was going on behind a conversation when 小言 last stopped did not finish:
    # said once, never left as if it were still running.
    try:
        from app.agent import background_jobs

        _cut_off = background_jobs.note_interrupted_by_restart()
        if _cut_off:
            logger.info("background jobs cut off by the restart: %d", len(_cut_off))
        # A job that finished but whose end the last run did not get to store for the owner
        # is told now, from its record - nothing is run again.
        _told = background_jobs.redeliver_untold()
        if _told:
            logger.info("finished background jobs told after the restart: %d", len(_told))
    except Exception as e:  # noqa: BLE001
        logger.warning("background jobs not checked: %s", e)

    # Prune the transient artifact store on boot AND every hour after — 24/7 常駐時,
    # 只在啟動清一次會讓截圖/產出檔累積到塞滿磁碟(且與 Avast 大量 FS I/O 的 BSOD 風險疊加)。
    try:
        import threading as _threading

        from app.artifacts import cleanup as artifact_cleanup

        def _artifact_cleanup_startup():
            try:
                logger.info("artifact cleanup on startup: %s", artifact_cleanup.run())
            except Exception as e:  # noqa: BLE001
                logger.warning("artifact cleanup on startup failed: %s", e)

        _threading.Thread(target=_artifact_cleanup_startup, name="artifact-cleanup-startup",
                          daemon=True).start()

        def _memory_revalidate_startup():
            """Drop remembered 「facts」 the current rules would not learn today."""
            try:
                from app.agent import user_memory

                result = user_memory.drop_unsupported_profile_facts()
                if result.get("dropped"):
                    logger.info("memory revalidation on startup: %s", result)
            except Exception as e:  # noqa: BLE001
                logger.warning("memory revalidation on startup failed: %s", e)

        _threading.Thread(target=_memory_revalidate_startup, name="memory-revalidate-startup",
                          daemon=True).start()

        _tier_asked: list = []

        def _model_availability_startup():
            """Check the pinned model ids are still ones the provider will run.

            A provider retiring an id fails every turn identically until a person
            notices and edits a constant, so this cannot wait for someone to ask.
            It costs one tiny call per tier, at most once a week, in the background,
            and a machine that is offline simply keeps today's pinned defaults.
            """
            try:
                from app.agent import model_availability
                from app.db import database

                provider = str(database.get_setting("ai_provider", "") or "").strip()
                if not provider:
                    return
                # Re-proven within the week: nothing is asked. Due: one tiny call per tier,
                # then newer free models from the provider's list (a few at most).
                result = model_availability.weekly_check(provider)
                if result.get("checked") or result.get("failed") or result.get("free_chain"):
                    logger.info("model availability on startup: %s", result)
                if provider == "gemini" and not _tier_asked and not model_availability.is_free_key(provider):
                    # A key saved before this was learned at saving: asked once a run, so
                    # its first sentences can race a silent free model (gemini.hedge).
                    _tier_asked.append(True)
                    from app.agent.providers import gemini
                    from app.security import keystore

                    logger.info("gemini key: free tier = %s",
                                gemini.learn_whether_free(keystore.get_api_key("gemini") or ""))
            except Exception as e:  # noqa: BLE001
                logger.warning("model availability check skipped: %s", e)

        def _model_availability_loop():
            # Not only at startup: 小言 is meant to run for days, and a check made once
            # per launch let a long-running process drift for as long as nobody
            # restarted it. Every hour it asks whether the weekly re-check is due
            # (asking is free; only a due re-check makes calls) - hourly so a key saved
            # after startup (a new user's first key) is checked within the hour.
            import time as _time
            while True:
                _model_availability_startup()
                _time.sleep(3600)

        if not _assignment_preview():
            _threading.Thread(target=_model_availability_loop,
                              name="model-availability", daemon=True).start()

        def _artifact_cleanup_loop():
            import time as _time
            while True:
                _time.sleep(3600)                      # 每小時清一次過期 artifact + 就地檔
                try:
                    artifact_cleanup.run()
                except Exception as e:  # noqa: BLE001 — 清理失敗不能弄死背景執行緒
                    logger.warning("periodic artifact cleanup error: %s", e)

        _threading.Thread(target=_artifact_cleanup_loop, name="artifact-cleanup",
                          daemon=True).start()
    except Exception as e:  # noqa: BLE001
        logger.warning("artifact cleanup skipped: %s", e)

    # Prewarm the bundled worker ONLY in isolated mode. In auto/existing_uia/cdp we
    # must NOT launch the bundled test Chromium (開發指令: Supervisor 不得預熱 bundled).
    try:
        from app.browser import runtime_router

        if runtime_router.runtime_mode() == runtime_router.ISOLATED:
            from app.browser import service as browser_service

            browser_service.prewarm()
        else:
            logger.info("browser prewarm skipped: runtime=%s (no bundled prewarm)",
                        runtime_router.runtime_mode())
    except Exception as e:  # noqa: BLE001
        logger.warning("browser prewarm skipped: %s", e)

    # Voice cold-start: run ONE real TTS synthesis in the BACKGROUND so the first spoken
    # reply isn't hit by the ~18s model-JIT (loading alone doesn't warm inference). Only
    # when voice-reply is enabled; never blocks startup.
    try:
        import threading

        from app.voice import runtime as voice_runtime

        if voice_runtime.settings().get("voice_reply", True):
            def _bg_tts_prewarm():
                try:
                    from app.voice import tts_manager

                    logger.info("TTS prewarm: %s", tts_manager.prewarm())
                except Exception as e:  # noqa: BLE001
                    logger.warning("TTS prewarm failed: %s", e)
            threading.Thread(target=_bg_tts_prewarm, daemon=True).start()
    except Exception as e:  # noqa: BLE001
        logger.warning("TTS prewarm skipped: %s", e)

    # Long-standby keepalive: 小言 is expected to sit overnight. Keep core heartbeats
    # fresh, report browser/desktop/voice state honestly, and keep the persistent TTS
    # daemon warm so the first reply after idle does not feel frozen.
    try:
        from app.runtime import keepalive

        logger.info("runtime keepalive started: %s", keepalive.start_background())
    except Exception as e:  # noqa: BLE001
        logger.warning("runtime keepalive not started: %s", e)

    # AI brain-connection probe (賈維斯化 §二): keep the honest provider-health
    # cache, but do not block startup on network/TLS/key checks.
    # The assignments preview makes no request to an AI service at all, not even a
    # model listing (owner, 2026-11-16: no AI request without approval).
    if not _assignment_preview():
        _start_provider_health_probe()

    # Proactive scheduler (autonomous trigger): tick due routines in the background
    # so 小言 acts on its own. Pre-authorised routines run through the normal agent
    # path; the rest are proposed as notifications — never silently executed. Opt
    # out via the proactive_enabled setting.
    try:
        from app.db.database import get_setting

        if get_setting("proactive_enabled", True):
            from app.runtime import proactive

            proactive.start_background()
    except Exception as e:  # noqa: BLE001
        logger.warning("proactive scheduler not started: %s", e)

    # Background standby voice (Stage 3): if the user enabled it, start listening WITH the
    # server so a logged-in boot brings 小言 up by voice — no browser, no manual script.
    # OFF by default (always-on mic is opt-in); honest if the wake word can't tokenise.
    try:
        from app.voice import standby_runtime

        st = standby_runtime.start_if_enabled()
        if st.get("running"):
            logger.info("standby voice listening (wake=%s)", st.get("wake_word"))
        elif st.get("error"):
            logger.info("standby voice not started: %s", st.get("error"))
    except Exception as e:  # noqa: BLE001
        logger.warning("standby voice start skipped: %s", e)

    lifecycle.set_state(lifecycle.READY)
    heartbeat.beat("agent_loop", healthy=True, detail="ready")

    yield

    try:
        from app.voice import standby_runtime

        standby_runtime.stop()
    except Exception:  # noqa: BLE001
        pass

    lifecycle.set_state(lifecycle.STOPPING)

    try:
        from app.runtime import proactive

        proactive.stop_background()
    except Exception:  # noqa: BLE001
        pass

    try:
        from app.browser import service as browser_service

        browser_service.shutdown()
    except Exception:  # noqa: BLE001
        pass

    try:
        from app.voice.tts import melo_daemon_client

        melo_daemon_client.shutdown()      # stop the persistent MeloTTS engine cleanly
    except Exception:  # noqa: BLE001
        pass

    try:
        from app.runtime import keepalive

        keepalive.stop_background()
    except Exception:  # noqa: BLE001
        pass


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, version=settings.version, lifespan=lifespan)

    # CORS — let ONLY the 小言 official site (+ local dev) drive the local 小言 from a
    # browser (the web chat page is a thin client to this machine's /api/chat). Restricted
    # to our own origins, never "*", so a random site can't operate the user's computer.
    from fastapi.middleware.cors import CORSMiddleware
    allowed_browser_origins = {
        "https://www.twfzai.com",
        "https://twfzai.com",
        "http://127.0.0.1:5000",
        "http://localhost:5000",
        "http://127.0.0.1:8800",
        "http://localhost:8800",
    }
    app.add_middleware(
        CORSMiddleware,
        allow_origins=sorted(allowed_browser_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type"],
    )

    # 本機控制安全網(上線前安全審查):高風險執行/設定端點只接受 loopback 來源。
    # 預設綁 127.0.0.1 時無影響;若使用者為了手機而改綁 0.0.0.0,這道閘會擋掉「區網任何裝置
    # 直接打 /api/chat 驅動整機、覆蓋金鑰、加可寫工作區」——手機一律走 /api/mobile/*(自帶通行碼)。
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.responses import JSONResponse

    # testclient/testserver = FastAPI TestClient 的來源(非真實網路 host),測試放行。
    _LOOPBACK = {"127.0.0.1", "::1", "localhost", "::ffff:127.0.0.1",
                 "testclient", "testserver"}
    _LOOPBACK_HOSTS = _LOOPBACK | {"[::1]"}

    def _is_tokenized_artifact_download(path: str) -> bool:
        return (
            path.startswith("/api/artifacts/")
            and (path.endswith("/download") or path.endswith("/preview"))
        )

    def _is_remote_api(path: str) -> bool:
        # Mobile routes enforce pairing/session tokens. Artifact bytes require an
        # independent, short-lived signed download token.
        return (
            path == "/api/mobile"
            or path.startswith("/api/mobile/")
            or _is_tokenized_artifact_download(path)
        )

    async def _local_control_guard(request, call_next):
        path = request.url.path
        is_local_control = path.startswith("/api/") and not _is_remote_api(path)
        if is_local_control:
            client = (request.client.host if request.client else "") or ""
            if client not in _LOOPBACK:
                return JSONResponse(
                    status_code=403,
                    content={"error": "local_only",
                             "detail": "此端點只接受本機操作;手機/遠端請走 /api/mobile 通行碼登入。"})
            # A loopback client address alone is insufficient: DNS rebinding can
            # make an attacker-controlled hostname resolve to 127.0.0.1.
            request_host = (request.url.hostname or "").strip().lower()
            if request_host not in _LOOPBACK_HOSTS:
                return JSONResponse(
                    status_code=403,
                    content={"error": "invalid_local_host",
                             "detail": "Local control API requires a loopback Host."},
                )
            # CORS blocks reading, not sending. Reject cross-site forms that try to
            # pause the service, change settings, install skills, or trigger tools.
            if request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
                origin = (request.headers.get("origin") or "").rstrip("/")
                # A page this same server served (its own loopback origin, whatever port it
                # runs on - the Phase 1 preview is on 8820) is not a cross-site request.
                own = f"{request.url.scheme}://{request.url.netloc}".rstrip("/")
                if origin and origin not in allowed_browser_origins and origin != own:
                    return JSONResponse(
                        status_code=403,
                        content={"error": "cross_site_request_blocked",
                                 "detail": "Untrusted browser origin."},
                    )
        return await call_next(request)

    app.add_middleware(BaseHTTPMiddleware, dispatch=_local_control_guard)

    # Routers.
    from app.api.chat import api as chat_api
    from app.api.settings import api as settings_api
    from app.api.system import api as system_api
    from app.api.artifacts import api as artifacts_api
    from app.api.browser import api as browser_api
    from app.api.capabilities import api as capabilities_api
    from app.api.extension import api as extension_api
    from app.api.memory import api as memory_api
    from app.api.mobile import api as mobile_api
    from app.api.notifications import api as notifications_api
    from app.api.product import api as product_api
    from app.api.runtime import api as runtime_api
    from app.api.routines import api as routines_api
    from app.api.flows import api as flows_api
    from app.api.skills import api as skills_api
    from app.api.tasks import api as tasks_api
    from app.api.team import api as team_api
    from app.api.voice import api as voice_api

    app.include_router(chat_api)
    app.include_router(settings_api)
    app.include_router(system_api)
    app.include_router(tasks_api)
    app.include_router(team_api)
    app.include_router(voice_api)
    app.include_router(runtime_api)
    app.include_router(product_api)
    app.include_router(routines_api)
    app.include_router(capabilities_api)
    app.include_router(skills_api)
    app.include_router(flows_api)
    app.include_router(artifacts_api)
    app.include_router(browser_api)
    app.include_router(extension_api)
    app.include_router(memory_api)
    app.include_router(notifications_api)
    app.include_router(mobile_api)
    from app.api.uploads import router as uploads_api
    app.include_router(uploads_api)
    from app.api.assignments import router as assignments_api   # standing assignments (Phase 1)
    app.include_router(assignments_api)
    from app.api.social_manage import router as social_manage_api   # one assignment, many destinations (M9-B)
    app.include_router(social_manage_api)
    from app.api.social_observe import router as social_observe_api   # read-only observation checklist (M9-C)
    app.include_router(social_observe_api)

    # Static assets.
    app.mount("/static", StaticFiles(directory=str(paths.WEB_STATIC_PATH)), name="static")

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        # Phase 3:8800 舊網頁併入官網。本機不再有獨立網頁 UI——小言在『桌面球』運作,
        # 會員/方案/網頁對話都在官網。這裡只留指路頁;API 仍在 /api/*(球與官網都靠它)。
        site = os.environ.get("XIAOYAN_SITE_URL", "https://twfzai.com").rstrip("/")
        return (
            '<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"><title>小言 AI</title>'
            '<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#F5F3EC;'
            'font-family:"Microsoft JhengHei","Noto Sans TC",sans-serif;color:#2B2B2B}'
            '.card{max-width:460px;text-align:center;padding:40px 32px}'
            '.mark{width:64px;height:64px;border-radius:18px;background:#3B6FE0;color:#fff;display:grid;'
            'place-items:center;font-size:32px;font-weight:800;margin:0 auto 20px}'
            'h1{font-size:22px;margin:0 0 10px}p{color:#666;line-height:1.7;margin:0 0 24px}'
            '.btn{display:inline-block;background:#3B6FE0;color:#fff;text-decoration:none;'
            'padding:12px 26px;border-radius:12px;font-weight:700}'
            '.sub{margin-top:16px;font-size:13px;color:#999}</style></head><body><div class="card">'
            '<div class="mark">言</div><h1>小言 AI 在你的桌面上</h1>'
            '<p>小言是桌面對話球——就在你螢幕上，用講的或打字都行。<br>'
            '會員、方案、下載與網頁對話請到官網。</p>'
            f'<a class="btn" href="{site}">前往官網</a>'
            '<div class="sub">（這個本機伺服器是小言的大腦，只提供 API；沒有獨立網頁介面。）</div>'
            "</div></body></html>"
        )

    @app.get("/console", response_class=HTMLResponse)
    def console() -> str:
        return (paths.WEB_TEMPLATES_PATH / "console.html").read_text(encoding="utf-8")

    @app.get("/mobile", response_class=HTMLResponse)
    def mobile() -> str:
        return (paths.WEB_TEMPLATES_PATH / "mobile.html").read_text(encoding="utf-8")

    @app.get("/hud", response_class=HTMLResponse)
    def hud() -> str:
        # Floating HUD surface (JARVIS-style overlay). Served by the local server; the
        # desktop app shows it in a borderless always-on-top window. Reuses /api/chat.
        return (paths.WEB_TEMPLATES_PATH / "hud.html").read_text(encoding="utf-8")

    @app.get("/healthz")
    def healthz() -> dict:
        # Liveness probe used by the supervisor (§二.5) + load balancers. Beats the
        # api heartbeat so a stale api subsystem is visible in /api/runtime/status.
        from app.runtime import heartbeat

        heartbeat.beat("api", healthy=True, detail="healthz")
        _refresh_agent_loop_health_if_ready()
        agg = heartbeat.aggregate()
        return {
            "ok": True,
            "version": settings.version,
            "release_version": RELEASE_VERSION,
            "service_ok": agg["ok"],
        }

    return app


app = create_app()
