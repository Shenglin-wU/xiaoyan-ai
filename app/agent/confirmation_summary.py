"""Say what is about to happen, in the words a person would use.

A confirmation prompt is the last point where someone can stop an action, so it
has to name the action AND its target. The prompt used to read 「這個操作需要你的
確認後我才會執行。要繼續嗎？」 for every pending call, with the raw tool name as
its only detail — so 「列出資料夾」 and 「把桌面上所有檔案刪掉」 looked identical to
the person being asked to approve them.

Pure and offline-testable: it reads the tool's own description and the concrete
argument being acted on. No per-tool special cases beyond the argument order.
"""

from __future__ import annotations

import re

# Argument keys that NAME what an action is done to, most identifying first.
# Free-text payloads (text / content / code) are deliberately absent: quoting them
# put 「執行一段 Python 程式碼：password='hunter2'」 in the prompt, the persisted
# summary and the reply — a leak introduced by the very change that was meant to
# make confirmations safer. Their size is described instead.
_TARGET_KEYS = (
    "local_path", "file_path", "path", "paths", "source", "src", "file", "filename", "target",
    "destination", "dest", "folder", "directory", "app", "app_name",
    "window", "tab", "url", "github_url", "platform", "account", "visibility",
    "skill_id", "skill",
    "query", "location", "moves",
)


def _batch_of_moves(value: list) -> str:
    """「12 個檔案 → JPG、PDF、TXT」. A list of {src, dst} pairs was shown as nothing,
    and the prompt for sorting twelve files read only 「一次搬移多個檔案」."""
    from pathlib import PureWindowsPath

    # Every file staying in its own folder is a rename, and 「搬移 12 個檔案 → 同一個
    # 資料夾」 did not say what was about to change.
    pairs = [(PureWindowsPath(str(i.get("src") or "")), PureWindowsPath(str(i.get("dst") or "")))
             for i in value]
    if pairs and all(s.parent == d.parent and s.name != d.name for s, d in pairs):
        first_src, first_dst = pairs[0]
        return f"{len(pairs)} 個檔案改名（例：{first_src.name} → {first_dst.name}）"
    folders: list[str] = []
    for item in value:
        dst = str(item.get("dst") or "")
        folder = PureWindowsPath(dst).parent.name if dst else ""
        if folder and folder not in folders:
            folders.append(folder)
    shown = f"{len(value)} 個檔案"
    if folders:
        shown += " → " + "、".join(folders[:4]) + (f" 等 {len(folders)} 個資料夾" if len(folders) > 4 else "")
    return shown
_BULK_KEYS = ("text", "content", "code", "body", "message")
_TARGET_MAX = 60
_PREVIEW_MAX = 160
# Code is the one payload the user genuinely must READ before approving — 「共 66 個
# 字的內容」 is a blind signature. It is shown, with credential-looking literals
# masked so the preview cannot become the leak it was added to prevent.
_CODE_KEYS = ("code", "script", "command", "cmd")
_SECRET_LITERAL_RE = re.compile(
    r"""(?ix)
    (?P<label>password|passwd|pwd|secret|token|api[_-]?key|pin)
    \s*[:=]\s*
    (?P<quote>['"])(?P<value>[^'"]{1,120})(?P=quote)
    """
)
_SECRET_TOKEN_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,})\b"
)


def _mask_secrets(text: str) -> str:
    masked = _SECRET_LITERAL_RE.sub(
        lambda m: f"{m.group('label')}={m.group('quote')}…{m.group('quote')}", text or "")
    return _SECRET_TOKEN_RE.sub("…", masked)


_QUOTE_PAIRS = (("「", "」"), ("『", "』"), ("（", "）"), ("(", ")"), ("\"", "\""))


def _first_clause(description: str) -> str:
    """The action itself, without the caveats that follow it.

    Cutting at the first bracket can land INSIDE a quoted phrase: the description
    「把一個技能『學起來（安裝到本機）』。」 became 「把一個技能『學起來」, so the prompt
    read 「需要你確認：把一個技能『學起來。要繼續嗎？」. Any opener left without its
    partner is dropped.

    A bracket in the middle of a sentence is an aside, not its end: 「把一個本機檔案
    （影片、音訊…）放進目前網頁的上傳欄位。」 was cut at the bracket and asked the user
    to approve 「把一個本機檔案」. Closed asides are removed first; an unclosed one
    still ends the clause. Quote marks are dropped -- the prompt quotes the line.
    """
    text = re.sub(r"（[^（）]*）|\([^()]*\)", "", str(description or "").strip())
    text = re.split(r"[。（(]", text, maxsplit=1)[0].strip()
    for mark in "「」『』":
        text = text.replace(mark, "")
    for opener, closer in _QUOTE_PAIRS:
        if opener == closer:
            if text.count(opener) % 2:
                text = text.replace(opener, "")
        elif text.count(opener) > text.count(closer):
            text = text.replace(opener, "")
    return text.strip()


def _target_of(arguments: dict | None) -> str:
    args = arguments if isinstance(arguments, dict) else {}
    named: list[str] = []
    for key in _TARGET_KEYS:
        if key not in args:
            continue
        value = args[key]
        if isinstance(value, (list, tuple)):
            if not value:
                continue
            if all(isinstance(v, dict) for v in value):
                named.append(_batch_of_moves(list(value))[:_TARGET_MAX])
                continue
            shown = "、".join(str(v) for v in value[:3])
            if len(value) > 3:
                shown += f" 等 {len(value)} 項"
            named.append(shown[:_TARGET_MAX])
            continue
        text = re.sub(r"\s+", " ", str(value or "").strip())
        if text:
            named.append((text[:_TARGET_MAX] + "…") if len(text) > _TARGET_MAX else text)
    if named:
        # Several named fields matter together for an outward action: platform,
        # account and visibility are exactly what a publish confirmation is FOR.
        return "／".join(named[:3])
    for key in _BULK_KEYS:
        value = args.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        body = value.strip()
        if key in _CODE_KEYS:
            preview = _mask_secrets(re.sub(r"\s+", " ", body))
            if len(preview) > _PREVIEW_MAX:
                preview = preview[:_PREVIEW_MAX] + "…"
            return preview
        return f"共 {len(body)} 個字的內容"
    return ""


def describe_call(name: str, arguments: dict | None, description: str = "") -> str:
    """One plain-language line for a single pending call."""
    action = _first_clause(description) or "執行一個動作"
    target = _target_of(arguments)
    # A batch that turned out to be renames says so itself; 「一次搬移多個檔案：11 個
    # 檔案改名」 named two different actions.
    if re.match(r"^\d+ 個檔案改名", target or ""):
        return target
    return f"{action}：{target}" if target else action


def describe(calls: list[dict]) -> str:
    """A confirmation summary for everything that is waiting on the user.

    `calls` are dicts of {name, arguments, description}. Never returns a tool
    name: those are implementation detail and mean nothing to the person deciding.
    """
    lines: list[str] = []
    for call in calls or []:
        if not isinstance(call, dict):
            continue
        line = describe_call(call.get("name", ""), call.get("arguments"),
                             call.get("description", ""))
        if line and line not in lines:
            lines.append(line)
    return "；".join(lines)


def ask(summary: str) -> str:
    """The question around a summary. 「我要做這件事，需要你確認：…。要繼續嗎？」 read
    like a form (owner, 2026-11-05: 「我希望他能更像人」)."""
    summary = (summary or "").strip().rstrip("。")
    if not summary:
        return "這一步要先問過你才會做，可以嗎？"
    return f"先跟你確認一下：{summary}。要我動手嗎？"


def prompt(calls: list[dict]) -> str:
    """The full question shown to the user."""
    return ask(describe(calls))
