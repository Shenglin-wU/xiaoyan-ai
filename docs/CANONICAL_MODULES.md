# 小言AI — Canonical Modules (the authoritative list)

The modules below ARE the formal mainline. New work must extend these, not create a
parallel copy. `scripts/architecture_health_check.py` asserts the starred (★) ones are
reachable from the formal entry points. Full per-module decisions:
`reports/canonical_vs_legacy.md`. Live inventory: `reports/architecture_inventory.json`.

## Entry & loop
- `app/api/chat.py` — the only execution entry (`/api/chat`, `/api/chat/stream`)
- ★ `app/agent/router.py` — handle_chat / handle_chat_stream
- ★ `app/agent/loop.py` — the ONE agent tool loop
- ★ `app/tools/registry.py` — ToolSpec dispatch + Tool Contract exposure gate
- `app/agent/understanding.py`, `response_composer.py`, `response_formatter.py`,
  `tone_planner.py`, `persona.py`, `task_state.py`

## Browser (canonical, normal visible browser)
- ★ `app/tools/browser.py` — browser tool handlers (go through the router; no worker)
- ★ `app/browser/runtime_router.py` — the single browser front door (tags active_backend)
- `app/browser/existing_browser_executor.py` — UIA executor (open_url/focus/tab reuse)
- ★ `app/browser/accessibility_backends/{__init__,uia_backend,msaa_backend,ia2_backend}.py`
- ★ `app/browser/candidate_extractor.py`, `app/browser/web_candidates.py`
- ★ `app/browser/perception_loop.py`, ★ `app/browser/action_loop.py`,
  ★ `app/browser/local_controller.py`, `app/browser/local_media_controller.py`
- ★ `app/browser/action_verifier.py`, `app/browser/media_probe.py`
- `app/browser/focus_navigator.py`, `app/browser/keyboard_focus_nav.py`,
  `app/browser/lightweight_visual_locator.py`
- `app/browser/windows_uia_bridge.py`, `app/browser/msaa_reader.py`
- ★ `app/browser/media_task_flow.py` — UNKNOWN≠FAILURE guard
- `app/browser/tab_registry.py`, `app/browser/tab_policy.py`
- `app/browser/candidate_ranker.py`, `app/browser/outcome_verification.py`,
  `app/browser/commit_action.py`, `app/browser/navigation_classifier.py`,
  `app/browser/source_validator` (in `app/agent/`)

## Browser (RESTRICTED — isolated/cdp/CI only, never default)
- `app/browser/service.py` + `app/browser/worker.py` — the bundled **BrowserWorker**
- `app/browser/health.py` — deep capability probe (used only when isolated mode)

## Voice
- ★ `app/voice/tts_provider_registry.py` — single TTS selection
- `app/voice/providers/{base,windows_sapi,cosyvoice,gpt_sovits}.py`
- `app/voice/tts_manager.py`, `speech_chunker.py`, `prosody.py`, `voice_settings.py`
- `app/voice/tts/local_provider.py` (real SAPI core)
- staged/honest: `app/voice/stt/*`, `app/voice/wakeword/*`
- DEPRECATED: `app/voice/tts/cloud_provider.py`

## Runtime (source — Git-tracked)
- `app/runtime/{supervisor,lifecycle,heartbeat,service_manager,session_state,tray,control}.py`

## Wired in stage-2 (now on the formal path — see reports/deep_deadcode_review.md)
- `app/agent/execution_budget.py` → loop (round/source-failure/dead-source + metrics)
- `app/agent/operation_visibility_controller.py` → browser/desktop bring_to_front
- `app/browser/tab_reuse_policy.py` → existing_browser_executor reuse safety
- `app/agent/draft_preview_gate.py` → router finish (draft-preview completion)
- `app/artifacts/cleanup.py` → FastAPI startup lifespan (artifact expiry)

## KEEP — capability retained, not yet on the formal path (docstring-noted)
`app/agent/task_state_machine.py` (publish progression), `app/browser/external_commit_state.py`
(publish stage classifier), `app/agent/source_selector.py`, `app/agent/strategy_controller.py`,
`app/research/policy_claim_verifier.py`. (`app/interfaces/output/*` was removed on 2026-08-22: nothing imported it and the reply path never went through it.)
These are general-Agent capabilities awaiting the research/planner/publish-confirmation
integration; each carries a `# KEEP (stage-2 …)` note. Decisions: reports/deep_deadcode_review.md.
