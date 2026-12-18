# UI Visual Parity — old xiaoyan vs new newxiaoyan

Goal: the new UI **inherits** the old look-and-feel. The CSS design system was
ported verbatim; only the JS wiring (to the new agent-loop API) and a few
out-of-scope sections changed. We did **not** redesign the UI.

## Screenshots

New UI (captured from the running app at 127.0.0.1:8800):
- Home / chat: `img/new_home.png`
- Settings: `img/new_settings.png`

Old UI: not captured live. Capturing it would require running the legacy
backend, and the legacy project is strictly read-only in this rebuild. The old
look is fully described by its source — `xiaoyan/app/web/static/styles.css` and
`templates/index.html` — which were ported into this repo (see below). The new
screenshots above are the authoritative current state.

## Preserved verbatim (from styles.css)
- Brand: blue `#3f7ef0` / deep `#2b62c9` / soft `#eaf1ff`; cream bg `#fbfaf6`;
  ink `#33373b`; gold `#f2b134`; ok `#2e9e6b`; danger `#d8584f`.
- Fonts: `"PingFang TC","Microsoft JhengHei","Noto Sans TC",-apple-system,"Segoe UI"`.
- Logo: blue-gradient rounded square with white「言」. Brand line「小言 AI · 你的電腦工作小幫手」.
- Layout: sticky blurred topbar, max-width 760px, ChatGPT/LINE chat (scroll flow +
  fixed rounded composer), settings cards, status pills, workspace cards, toggles.
- All CSS class names and the `data-action`/`data-quick`/`data-tpl` hooks kept.

## Temporarily hidden / deferred (not redesigned, just out of Slice 1 scope)
| Item | Old | New | Why |
|---|---|---|---|
| Portal 連線 section | present | removed for now | remote/portal is a later slice |
| 修復瀏覽器元件 button | present | removed | replaced by `repair_dependencies.bat` + diagnostics |
| 復原 (rollback) / 計畫預覽 actions | present | removed | plan/execute/rollback paradigm replaced by the agent loop |
| Some quick-prompt chips | file/maps oriented | browser-oriented examples | matches Slice 1 capabilities |

## Text changes (honest about scope)
- Home empty-state hint and quick chips now reference browser actions (Slice 1).
- 目前可用技能 / 目前進度 lists updated to reflect actually-enabled tools.
- Settings AI provider now defaults to **Claude (推薦)** (full tool-use support).

## Functional changes (wiring only)
- All `fetch` calls re-pointed to the new clean API (`/api/chat`,
  `/api/settings*`, `/api/status`, `/api/diagnostics`, `/api/agent/info`,
  `/api/open-room`).
- Chat now renders the agent-loop result: friendly message + collapsible
  execution trace (plain-language phases) + confirmation buttons when needed.
  No raw JSON / tool names / refs are shown to the user.

## How to refresh screenshots
```
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8800   # start
.venv\Scripts\python scripts\capture_ui.py                                    # capture
```
