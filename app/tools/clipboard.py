"""Clipboard tools (開發指令 §7).

clipboard_read / clipboard_write / clipboard_clear, wired to app.system.clipboard.
clipboard_clear is high-risk → the safety policy requires confirmation. Content
is never written to ordinary logs (handlers report lengths, not text).
"""

from __future__ import annotations

from app.system import clipboard
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    return clipboard.available()


def _read(_payload: dict) -> ToolResult:
    r = clipboard.read_text()
    if not r.ok:
        return results.fail(r.error_type, r.error_message)
    if not r.available or not r.text:
        return results.ok("剪貼簿目前沒有文字內容。", {"has_text": False, "length": 0},
                          executed=True, verified=True, verification_evidence=r.evidence)
    return results.ok(f"已讀取剪貼簿內容（{len(r.text)} 個字）。",
                      {"text": r.text, "has_text": True, "length": len(r.text)},
                      executed=True, verified=True, verification_evidence=r.evidence)


def _write(payload: dict) -> ToolResult:
    text = payload.get("text", "")
    r = clipboard.write_text(text)
    if not r.ok:
        return results.fail(r.error_type, r.error_message)
    verified = "readback_match" in r.evidence
    return results.ok("已複製到剪貼簿。", {"length": len(text)},
                      executed=True, verified=verified, verification_evidence=r.evidence)


def _clear(_payload: dict) -> ToolResult:
    r = clipboard.clear()
    if not r.ok:
        return results.fail(r.error_type or "clear_failed", r.error_message)
    return results.ok("已清空剪貼簿。", {"cleared": True},
                      executed=True, verified=True, verification_evidence=r.evidence)


def _m_text(args: dict) -> dict:
    return {"text": args.get("text", "")}


def _m_empty(_args: dict) -> dict:
    return {}


_SPECS = [
    ToolSpec(
        name="clipboard_read",
        description="讀取系統剪貼簿目前的文字內容。只在使用者要求或任務確實需要時使用。",
        parameters_schema={"type": "object", "properties": {}},
        handler=_read, capability=_available, payload_mapper=_m_empty,
        risk_level="low", state=STABLE, has_integration_test=True, domain="system",
    ),
    ToolSpec(
        name="clipboard_write",
        description="把一段文字放到系統剪貼簿，方便使用者貼上。完成後會讀回確認。",
        parameters_schema={"type": "object", "required": ["text"], "properties": {
            "text": {"type": "string", "description": "要複製到剪貼簿的文字"}}},
        handler=_write, capability=_available, payload_mapper=_m_text,
        risk_level="low", state=STABLE, has_integration_test=True, domain="system",
    ),
    ToolSpec(
        name="clipboard_clear",
        description="清空系統剪貼簿的內容。這個動作會先請使用者確認。",
        parameters_schema={"type": "object", "properties": {}},
        handler=_clear, capability=_available, payload_mapper=_m_empty,
        risk_level="medium", state=STABLE, has_integration_test=True, domain="system",
    ),
]

for _spec in _SPECS:
    register(_spec)
