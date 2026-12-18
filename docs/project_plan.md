# 小言 AI (Xiaoyan AI) — Project Plan

## Product definition
小言 is a **Universal Computer Agent** for ordinary users. Through natural
language (and, later, phone + voice), the user asks 小言 to operate their entire
Windows computer. It runs resident on the PC, can schedule tasks, and completes
work end-to-end across browser, desktop, files, documents, and the web.

小言 is **not**: a YouTube helper, a browser-only agent, a website search bot, a
fixed-flow robot, a chat-only AI, a per-site rule engine, or coordinate-blind RPA.

## Core architecture — Plan A (LLM API tool-use is the brain)

```
User instruction
  → /api/chat
  → Execution Router (intercepts confirmations first)
  → Agent Tool Loop  (the ONE loop)
  → Universal Tool Registry  (the ONE registry)
  → Safety Policy
  → Tool Executor
  → Driver (Browser / Desktop / File / Document / System / Vision)
  → Tool Result
  → Provider decides next step
  → terminal state
```

The LLM API owns: understanding intent, planning, choosing tools, multi-step
reasoning, re-planning on failure, switching domains, and deciding completion.
The local app owns: real tools, execution, safety/whitewall, confirmation,
state observation, real tool results, post-execution verification, cancel/stop,
sessions/context, logging/trace, and **never faking success**.

### Forbidden (never built, never ported)
PlanRunner, TaskPlanner, fixed nine-step flow, YouTube special-casing,
`open_first_relevant_result`, fixed `browser_site_play` plans, silent fallback
to legacy when tool-use is unset, a second Tool Registry, a second Agent Loop,
a second Browser runtime, and `name.replace("browser_", "")` action guessing.

## Tool Contract (the most important rule)
Every tool exposed to the LLM must have ALL of: schema, registry route,
explicit payload mapper, real handler, runtime capability, safety rule, result
schema, integration test, post-exec verification, real-machine evidence.
`validate_tool_contracts()` runs at startup; any failing item →
`exposed_to_llm=false` with the reason logged. No `unknown_action`,
`staged_not_wired`, `handler_missing`, or `vision_unavailable` may ever reach a
tool the LLM can call.

Tool states: **stable** (real, exposed) · **beta** (handler exists, test mode
only) · **staged** (spec only, not exposed) · **disabled** (no capability).

## Phased capability (plan full, enable gradually)
- **Phase 1 (stable now):** Browser (navigate, snapshot, click, type, press_key,
  get_url, screenshot, wait), File (list/read/write/create/copy/move/rename,
  folder_create), System (system_screenshot, clipboard_read/write, active_app),
  App (desktop_open_app, desktop_list_windows, desktop_focus_window).
- **Phase 2:** Desktop UI automation, Documents (docx/xlsx/pdf).
- **Phase 3:** Vision, Research (web_search/read/multi-source).
- **Phase 4:** Skills (doc gen, Excel reports, PDF, research, organize, slides,
  cross-app workflows).

## Providers
Gemini, Claude, and OpenAI tool calling share one neutral loop and one tool
registry with provider-specific message formatting. The selected conversation
brain is explicit and persisted; there is no silent fallback. Gemini remains an
independent specialist for existing cloud STT and vision, so changing the brain
does not disable the microphone or browser vision path.

## Delivery — vertical slices (fastest real progress)
1. **Slice 1:** Migrated UI + Claude tool-use + browser navigate/snapshot/type/
   click, verified on a local HTML page on the real machine. ← current
2. **Slice 2:** File tools + output workspace.
3. **Slice 3:** Desktop (open Notepad, snapshot, type, verify).
4. **Slice 4:** Documents (docx/xlsx create, pdf read).
5. **Slice 5:** Cross-tool (scrape web → build Excel → save file).
Each slice: compile → integration test → real-machine test → commit → report.

## Path rules
All runtime paths derive from `app/paths.py` (project_root, data_root,
database_path, runtime_path, logs_path, browser_profile_path,
output_workspace_path). `assert_not_legacy()` fails fast if any path leaks into
the old `xiaoyan` tree. The legacy project is strictly read-only reference.
