"""Turning what a source sent into items - pure, so every rule is tested offline.

An item: {url, title, publisher, published_at (ISO date or ""), summary}. Text from a
page is DATA: it is cut to a short excerpt, and a passage that reads like an instruction
to an assistant is flagged (it is never followed - nothing here acts on text).
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

EXCERPT_CHARS = 300
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")
# Text written TO an assistant or a model (prompt injection). Flagged, never obeyed.
_INSTRUCTION_RE = re.compile(
    r"忽略(?:之前|以上|前面|所有)的?(?:指示|指令|規則)|不要(?:理會|遵守)(?:之前|以上)的?(?:指示|規則)|"
    r"你現在是|請(?:你)?(?:扮演|假裝)|系統提示|system prompt|ignore (?:all |the )?(?:previous|above|prior) "
    r"(?:instructions|rules)|disregard (?:the )?(?:previous|above) instructions|you are now|"
    r"(?:assistant|AI)[,，:：]\s*(?:please )?(?:post|publish|send|delete)", re.IGNORECASE)


def strip_html(text: str) -> str:
    return _SPACE_RE.sub(" ", html.unescape(_TAG_RE.sub(" ", text or ""))).strip()


def looks_like_instructions(text: str) -> bool:
    return bool(_INSTRUCTION_RE.search(text or ""))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _child(node, *names: str):
    for c in list(node):
        if _local(c.tag) in names:
            return c
    return None


def _text(node, *names: str) -> str:
    c = _child(node, *names)
    return (c.text or "").strip() if c is not None and c.text else ""


def parse_date(value: str) -> str:
    """RFC 822 (RSS) or ISO 8601 (Atom) → the date in Taiwan time, ISO; '' when unreadable."""
    value = (value or "").strip()
    if not value:
        return ""
    dt = None
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            m = re.match(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", value)
            if m:
                try:
                    return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date().isoformat()
                except ValueError:
                    return ""
            return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    from zoneinfo import ZoneInfo

    return dt.astimezone(ZoneInfo("Asia/Taipei")).date().isoformat()


_BAD_XML_CHARS_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")


def _tolerant(text: str):
    """A feed with other small faults (an unescaped 「&」) read the forgiving way, or None."""
    try:
        from lxml import etree

        root = etree.fromstring(text.encode("utf-8"), etree.XMLParser(recover=True, resolve_entities=False,
                                                                      no_network=True, huge_tree=False))
    except Exception:  # noqa: BLE001
        return None
    if root is None or _local(root.tag) not in ("rss", "feed", "RDF"):
        return None
    return ET.fromstring(etree.tostring(root))


def parse_feed(raw: str, *, limit: int = 20) -> list[dict[str, Any]]:
    """RSS 2.0 or Atom → items, in the feed's own order. Raises ValueError when it is
    neither (an HTML page served where a feed was expected)."""
    # Control characters XML does not allow (a real news feed carried a \x08 inside a
    # story, and the whole feed read as 「not a feed」). Tab, newline and return stay.
    text = _BAD_XML_CHARS_RE.sub("", (raw or "").strip())
    try:
        root = ET.fromstring(text.encode("utf-8"))
    except ET.ParseError as exc:
        root = _tolerant(text)
        if root is None:
            raise ValueError("not_a_feed") from exc
    items: list[dict[str, Any]] = []
    if _local(root.tag) == "rss" or _child(root, "channel") is not None:
        channel = _child(root, "channel")
        feed_title = _text(channel, "title") if channel is not None else ""
        for node in (channel if channel is not None else root):
            if _local(node.tag) != "item":
                continue
            src = _child(node, "source")
            items.append({"url": _text(node, "link"), "title": strip_html(_text(node, "title")),
                          "publisher": (src.text or "").strip() if src is not None and src.text else feed_title,
                          "published_at": parse_date(_text(node, "pubDate", "date")),
                          "summary": strip_html(_text(node, "description", "encoded"))})
    elif _local(root.tag) == "feed":
        feed_title = strip_html(_text(root, "title"))
        for node in root:
            if _local(node.tag) != "entry":
                continue
            link = ""
            for c in node:
                if _local(c.tag) == "link" and c.get("rel", "alternate") == "alternate":
                    link = c.get("href") or ""
                    break
            items.append({"url": link, "title": strip_html(_text(node, "title")), "publisher": feed_title,
                          "published_at": parse_date(_text(node, "published", "updated")),
                          "summary": strip_html(_text(node, "summary", "content"))})
    else:
        raise ValueError("not_a_feed")
    return [i for i in items if i["title"] and i["url"]][:max(1, limit)]


def clean_news_title(title: str, publisher: str) -> str:
    """Google News puts 「 - 媒體」 after every headline."""
    from app.agent import news_research

    return news_research.clean_headline(title, publisher) or title


def page_item(text: str, title: str, url: str) -> dict[str, Any]:
    """A page read whole: the first date written on it, if any, as its date."""
    m = re.search(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})", text or "")
    date = ""
    if m:
        try:
            date = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date().isoformat()
        except ValueError:
            date = ""
    return {"url": url, "title": title or url, "publisher": "", "published_at": date, "summary": text or "",
            "date_from_text": bool(date)}


def excerpt(text: str, words: list[str] | None = None, *, limit: int = EXCERPT_CHARS) -> str:
    """The part of `text` most about `words` (sentences holding them, in order), at most
    `limit` characters - an excerpt, never the whole article (copyright)."""
    text = strip_html(text)
    if len(text) <= limit:
        return text
    sentences = [s for s in re.split(r"(?<=[。！？!?；;])\s*|\n+", text) if s.strip()]
    keys = [w for w in (words or []) if w]
    picked = [s for s in sentences if any(k in s for k in keys)] if keys else []
    chosen = picked or sentences
    out = ""
    for s in chosen:
        if len(out) + len(s) > limit:
            break
        out += s
    return (out or text[:limit]).strip()
