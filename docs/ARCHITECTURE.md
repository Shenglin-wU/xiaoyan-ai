# 小言AI — Canonical Architecture (the ONE formal mainline)

This document defines the **single** official execution mainline. Anything not on
this mainline is legacy/staged and must not be reached by the formal entry. Enforced
by `scripts/architecture_health_check.py`.

## The one mainline

```
User message
  → app/api/chat.py            (the ONLY execution entry: POST /api/chat + /api/chat/stream)
  → app/agent/router.py        (handle_chat: interrupts → understanding → loop → compose)
  → app/agent/loop.py          (the ONE agent tool loop: provider → tool → safety → executor → result)
  → app/tools/registry.py      (ToolSpec dispatch; exposure gated by the Tool Contract)
  → app/tools/*                (browser / desktop / file / system / data tools)
  → runtime routers            (browser → app/browser/runtime_router.py)
  → local executors            (existing_browser_executor / local_controller / desktop worker)
  → verifiers                  (action_verifier / outcome_verification / media_probe)
  → app/agent/response_composer.py + response_formatter.py
  → app/agent/voice_response_planner.py + app/voice/tts_manager.py
```

There is exactly **one**: entry endpoint, router, agent loop, tool registry, browser
front door. No PlanRunner, no fixed per-site flow, no second loop/registry/runtime,
no silent fallback (per CLAUDE.md “The one execution path”).

## Browser mainline (normal, visible browser — no extension / CDP / Chrome-for-Testing)

```
app/tools/browser.py
  → app/browser/runtime_router.py            (picks the runtime; tags active_backend)
      auto / existing_uia  (DEFAULT, canonical):
        → app/browser/existing_browser_executor.py     (open_url, focus, tab reuse)
        → app/browser/candidate_extractor.py           (REAL candidate_pool)
            → app/browser/accessibility_backends/      (UIA → MSAA → IA2)
            → app/browser/focus_navigator.py           (keyboard focus)
            → app/browser/lightweight_visual_locator.py(CPU visual, last)
        → app/browser/local_controller.py              (perception_loop + action_loop)
        → app/browser/action_verifier.py + media_probe (playback verification)
      cdp        : attach Playwright to the user's REAL browser over a debug port
      isolated   : the bundled BrowserWorker (app/browser/service.py + worker.py)
```

### BrowserWorker policy (hard rule)
The bundled **BrowserWorker** (Playwright + bundled Chromium) is allowed **only** in:
- `XIAOYAN_BROWSER_RUNTIME=isolated` (explicit isolated request / CI fixtures), or
- `XIAOYAN_BROWSER_RUNTIME=cdp` (attach to the user's real browser).

It is **never** the default formal browser runtime. `app/tools/browser.py` must not
import or call it directly; the capability gate (`_browser_available`) is anchored to
Windows UIA for the canonical path, not to the bundled worker.

## Source vs runtime-data boundary
- `app/runtime/` is **source code** (supervisor / lifecycle / heartbeat / tray / …) →
  Git-tracked.
- `/runtime/` is **runtime data** (db / logs / artifacts / browser_profile / secrets) →
  Git-ignored via the **anchored** `/runtime/` rule (never `runtime/`, which could hit
  `app/runtime`).

## Heavy voice models
Neural TTS (CosyVoice / GPT-SoVITS, torch) must NOT enter the main `.venv`; they run in
a separate runtime under `runtime/voice_engines/…`. The main app always has the Windows
SAPI fallback (`app/voice/providers/windows_sapi.py`).

See `docs/CANONICAL_MODULES.md` for the authoritative module list and
`reports/canonical_vs_legacy.md` for per-module decisions.
