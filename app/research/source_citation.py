"""Source Citation (任務-FB §七) — a verifiable record of where a fact came from.

For "最新新聞" we must keep title / publisher / published_at / url / retrieved_at
for each source, and append the source name + URL to the draft. This is the data
structure + formatting; the actual fetching is done by the agent loop's browser
tools (no dedicated fetch tool, no per-site logic).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class Citation:
    title: str = ""
    publisher: str = ""
    published_at: str = ""   # ISO date string of the article, "" if unknown
    url: str = ""
    retrieved_at: str = ""   # when 小言 actually read it
    is_official: bool = False

    def is_complete(self) -> bool:
        """A citation is usable as evidence only with a real source + URL. A missing
        published_at is allowed but flagged downstream by the freshness gate."""
        return bool(self.url) and bool(self.title or self.publisher)

    def to_dict(self) -> dict[str, Any]:
        return {"title": self.title, "publisher": self.publisher,
                "published_at": self.published_at, "url": self.url,
                "retrieved_at": self.retrieved_at, "is_official": self.is_official}


def from_dict(d: dict) -> Citation:
    d = d or {}
    return Citation(title=d.get("title", ""), publisher=d.get("publisher", ""),
                    published_at=d.get("published_at", ""), url=d.get("url", ""),
                    retrieved_at=d.get("retrieved_at", ""),
                    is_official=bool(d.get("is_official")))


def format_citation_block(citations: list, *, header: str = "資料來源") -> str:
    """Render a draft-tail source list (§七.5). One line per source: publisher /
    title — url（日期）. Empty list → empty string (never a fake source)."""
    items = [c if isinstance(c, Citation) else from_dict(c) for c in (citations or [])]
    lines = []
    for c in items:
        if not c.is_complete():
            continue
        name = " / ".join([p for p in (c.publisher, c.title) if p]) or c.url
        date = f"（{c.published_at}）" if c.published_at else ""
        lines.append(f"・{name}：{c.url}{date}")
    if not lines:
        return ""
    return header + "\n" + "\n".join(lines)


def usable_sources(citations: list) -> list[Citation]:
    items = [c if isinstance(c, Citation) else from_dict(c) for c in (citations or [])]
    return [c for c in items if c.is_complete()]
