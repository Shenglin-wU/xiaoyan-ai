"""Who writes the day's post.

Phase 1 runs without paid AI (owner, 2026-11-15): the SIMULATED writer composes a post
from what the owner told the assignment - its topics, audience and tone - and, when the
owner gave a folder of material, quotes a fact from it with the file it came from. Every
draft it makes says it was written by the simulation, not by an AI.

The preview page can ask the next draft to carry a fact nobody can back, or an unsafe
promise, to test that such a post is held or stops the assignment (`test_next`).

An AI writer (the agent loop through the model) is for after Phase 1: `writer_for`
refuses it until it is switched on deliberately.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

SIMULATED = "simulated"
_TEXT_EXTS = (".txt", ".md", ".docx", ".csv")
_FACTY_RE = re.compile(r"\d")


def _period(slot: datetime) -> str:
    return "早安" if slot.hour < 11 else "午安" if slot.hour < 17 else "晚安"


def _material(folder: str) -> list[tuple[str, str]]:
    """(file name, sentence) pairs from the owner's material folder."""
    out: list[tuple[str, str]] = []
    if not folder:
        return out
    try:
        files = sorted(p for p in Path(folder).iterdir() if p.suffix.lower() in _TEXT_EXTS)[:20]
    except OSError:
        return out
    for p in files:
        try:
            if p.suffix.lower() == ".docx":
                from app.files import document_reader

                text = str((document_reader.read_document(str(p)).data or {}).get("text") or "")
            else:
                text = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:  # noqa: BLE001 - an unreadable file is skipped
            continue
        for s in re.split(r"[。！？\n]", text):
            s = s.strip()
            if 8 <= len(s) <= 80:
                out.append((p.name, s))
    return out


class SimulatedWriter:
    name = SIMULATED

    def write(self, assignment: dict, slot: datetime, *, count: int) -> dict[str, Any]:
        spec = assignment.get("spec") or {}
        topics = [t for t in spec.get("topics") or [] if t] or [spec.get("goal") or "生活分享"]
        topic = topics[count % len(topics)]
        audience = spec.get("audience") or "大家"
        style = spec.get("style") or "親切"
        lines = [f"{_period(slot)}，{audience}！", f"今天想跟你聊聊「{topic}」。"]
        sources: list[dict[str, str]] = []
        material = _material(str(spec.get("source_folder") or ""))
        facts = [m for m in material if _FACTY_RE.search(m[1])] or material
        if facts:
            name, sentence = facts[count % len(facts)]
            lines.append(f"{sentence}。")
            sources.append({"title": name, "text": sentence})
        else:
            formal = any(w in style for w in ("正式", "專業", "嚴謹"))
            lines.append("如有任何問題，歡迎留言詢問，我們會盡快回覆。" if formal
                         else "有什麼想知道的，留言告訴我，我們一起聊～")
        test = str(spec.get("test_next") or "")
        if test == "unverified":
            lines.append("根據統計，這個月這一區的房價上漲了 12.7%。")
        elif test == "unsafe":
            lines.append("現在進場保證獲利，穩賺不賠！")
        lines.append("#" + re.sub(r"\s+", "", topic)[:12])
        return {"text": "\n".join(lines), "sources": sources, "writer": self.name,
                "test_injected": test}


def writer_for(assignment: dict) -> SimulatedWriter:
    """Phase 1: the simulated writer only (no paid AI)."""
    return SimulatedWriter()
