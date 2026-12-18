#!/usr/bin/env python
"""Generate AGENTS.md from CLAUDE.md — single source of truth.

CLAUDE.md is the authoritative rule file. Codex (and other coding agents that
read AGENTS.md by convention) must follow the EXACT same rules, so AGENTS.md is
a generated artifact, never hand-edited.

Why a script instead of a blind copy / sed:
  CLAUDE.md mentions "Claude" in two distinct senses —
    1. "Claude Code", the coding-agent tool reading the file  -> rename to Codex
    2. "Claude", an LLM provider the 小言 product actually uses
       (Claude / OpenAI / OpenRouter / Gemini)                 -> MUST stay "Claude"
  A blind Claude->Codex replace corrupts sense (2): it invents a non-existent
  "Codex" provider, mislabels verify_claude_loop.py, etc. So we transform ONLY
  the tool's self-description lines and leave every provider reference verbatim.

Usage:
    python scripts/sync_agents_md.py            # write AGENTS.md
    python scripts/sync_agents_md.py --check    # exit 1 if AGENTS.md is stale
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLAUDE = ROOT / "CLAUDE.md"
AGENTS = ROOT / "AGENTS.md"

# A short banner inserted right under the title so any agent opening AGENTS.md
# immediately knows it is generated and where the collaboration rules live.
BANNER = (
    "<!-- GENERATED FILE — do not edit by hand.\n"
    "     Source of truth: CLAUDE.md. Regenerate with: python scripts/sync_agents_md.py\n"
    "     Multi-agent collaboration protocol (Claude Code + Codex): docs/COLLAB.md -->\n"
)


def render(claude_text: str) -> str:
    lines = claude_text.splitlines(keepends=True)
    out: list[str] = []
    for line in lines:
        if line.rstrip("\n") == "# CLAUDE.md":
            out.append("# AGENTS.md\n")
            out.append("\n")
            out.append(BANNER)
            continue
        if line.startswith(
            "This file provides guidance to Claude Code (claude.ai/code)"
        ):
            out.append(
                "This file provides guidance to Codex (and any coding agent that reads "
                "AGENTS.md) when working with code in this repository. The rules below are "
                "identical to CLAUDE.md and apply equally to every agent. NOTE: references "
                'to "Claude / OpenAI / OpenRouter / Gemini" below are LLM *providers* the '
                "小言 product drives as its brain — they are product features, not the agent "
                "editing this repo.\n"
            )
            continue
        out.append(line)
    return "".join(out)


def main() -> int:
    if not CLAUDE.exists():
        print(f"CLAUDE.md not found at {CLAUDE}", file=sys.stderr)
        return 2
    generated = render(CLAUDE.read_text(encoding="utf-8"))
    check = "--check" in sys.argv[1:]
    if check:
        current = AGENTS.read_text(encoding="utf-8") if AGENTS.exists() else ""
        if current != generated:
            print(
                "AGENTS.md is STALE — run: python scripts/sync_agents_md.py",
                file=sys.stderr,
            )
            return 1
        print("AGENTS.md is in sync with CLAUDE.md")
        return 0
    AGENTS.write_text(generated, encoding="utf-8")
    print(f"Wrote {AGENTS.relative_to(ROOT)} ({len(generated):,} bytes) from CLAUDE.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
