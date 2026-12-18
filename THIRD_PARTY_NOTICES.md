# Third-Party Notices

小言 AI (Xiaoyan AI) uses the following third-party software.

## Runtime dependencies (PyPI)
- FastAPI — MIT
- Uvicorn — BSD-3-Clause
- Jinja2 — BSD-3-Clause
- SQLModel — MIT
- Pydantic / pydantic-settings — MIT
- keyring — MIT
- cryptography — Apache-2.0 / BSD
- anthropic (Python SDK) — MIT
- openai (Python SDK) — Apache-2.0
- Playwright (Python) + Chromium — Apache-2.0 (Chromium: BSD-style)
- python-docx — MIT
- openpyxl — MIT
- pypdf — BSD-3-Clause

## Design references (no code copied)
The following projects informed the architecture but no source was copied. Any
future code reuse must be recorded here with repo, commit hash, and whether it
was used directly, modified, or only referenced for design.
- Microsoft Playwright MCP — accessibility snapshot + stable element refs (design).
- SkyworkAI/Skywork-Skills — SKILL.md structure (Phase 4, design).
- SkyworkAI/DeepResearchAgent — agent/env/tool/memory/tracer (Phase 3+, design).
- perplexityai / firecrawl MCP — pluggable web research (Phase 3, design).
- glifxyz/glif-mcp-server — future multimedia skills (design).

## Modified / referenced code
- GuanYixuan/pyJianYingDraft (Apache-2.0), commit 1e228479dda361e312e85f6037002346cf6dca9a —
  `app/media/capcut_draft.py` writes CapCut / 剪映 projects in the draft format this
  project documents: the empty draft_content / draft_meta_info templates and the JSON
  field layout of video, audio and text segments were followed (modified, re-written; no
  source file copied). Copyright GuanYixuan, licensed under the Apache License 2.0.

## Internal reuse
Some modules were selectively ported from the author's prior local project
(legacy `xiaoyan`), owned by the same author.

## Kenney sound effects (CC0)

`app/media/sfx/*.ogg` - fifteen short recordings from Kenney's *Interface Sounds* and *Impact Sounds*
packs (www.kenney.nl), released under Creative Commons Zero 1.0
(http://creativecommons.org/publicdomain/zero/1.0/). Credit is not required and is given anyway.
Per-file sources: `app/media/sfx/README.md`.

## Ported code (licence notice kept in the file)

- **canvas-confetti** (Kiril Vatev), https://github.com/catdad/canvas-confetti — ISC.
  The particle model is ported to Python in `app/media/particles.py`; the original ISC notice is kept
  in that file's header.
- **gl-transitions**, https://github.com/gl-transitions/gl-transitions — MIT. Ten GLSL transitions are
  rewritten with numpy / OpenCV in `app/media/gl_transitions.py`; the MIT notice and each transition's
  author are kept in that file's header.

## Data generated with third-party tools

- **lunar_python** (6tail), https://github.com/6tail/lunar-python — MIT. Used once to generate the lunar
  month table in `app/agent/lunar_calendar.py`; none of its code is included.

## Ideas only (no code used)

- Umless (Apache-2.0): the idea of rule-based clean-up of dictation that keeps only words the speaker said
  (`app/agent/spoken_cleanup.py`).
- Set-of-Mark prompting (MIT) and microsoft/UFO (MIT): numbered marks on screenshots and choosing list
  options by accessibility (`app/browser/vision/`, `app/browser/windows_uia_bridge.py`).

## Optional components installed by the user

Voice (faster-whisper, sherpa-onnx, MeloTTS model), image AI engine (GFPGAN, Real-ESRGAN), PyAV, OpenCV,
OpenCC, pypdf, python-pptx and other packages in the requirements files are under their own licences and
are installed by the user; they are not distributed in this repository.
