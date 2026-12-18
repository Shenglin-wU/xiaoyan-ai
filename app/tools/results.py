"""Tool result envelope. Every handler returns a ToolResult; the loop serializes
it into the provider's tool_result message. Honest by construction: a handler
must report real success/failure and may never fake success.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolResult:
    success: bool
    summary: str = ""               # short, plain-language outcome
    data: dict = field(default_factory=dict)
    error_type: str = ""
    error_message: str = ""
    needs_confirmation: bool = False
    risk: str = "low"
    executed: bool = False          # the action actually ran (no exception)
    verified: bool = False          # post-execution effect was observed
    verification_evidence: list = field(default_factory=list)  # what proved the effect
    # data keys kept LOCAL (available to the worker / harness) but NOT serialized
    # to the LLM — e.g. the full 200-element snapshot list, so the model only ever
    # sees the task-relevant groups (開發指令 §十).
    private_keys: list = field(default_factory=list)

    # 這些鍵永遠不送 LLM(不論工具有沒有列進 private_keys):本機絕對路徑會洩漏使用者名稱/
    # 資料夾結構給雲端 provider(上線前隱私修正)。成品一律用 artifact_id/name/mime 呈現。
    _ALWAYS_PRIVATE = ("local_path", "path", "absolute_path", "file_path", "screenshot_path")

    def content_for_llm(self) -> str:
        payload: dict[str, Any] = {"success": self.success}
        if self.summary:
            payload["summary"] = self.summary
        if self.data:
            drop = set(self.private_keys or ()) | set(self._ALWAYS_PRIVATE)
            payload["data"] = {k: v for k, v in self.data.items() if k not in drop}
        if not self.success:
            payload["error_type"] = self.error_type
            if self.error_message:
                payload["error_message"] = self.error_message
        if self.executed:
            payload["executed"] = True
        if self.verified:
            payload["verified"] = True
        if self.verification_evidence:
            payload["verification_evidence"] = self.verification_evidence
        if self.needs_confirmation:
            payload["needs_confirmation"] = True
        try:
            return json.dumps(payload, ensure_ascii=False)
        except Exception:  # noqa: BLE001
            return json.dumps({"success": self.success, "summary": str(self.summary)})

    def to_outcome(self, call_id: str) -> dict:
        return {"call_id": call_id, "content": self.content_for_llm(), "success": self.success}


def ok(summary: str = "", data: dict | None = None, *, verified: bool = False,
       executed: bool = True, verification_evidence: list | None = None) -> ToolResult:
    return ToolResult(success=True, summary=summary, data=data or {}, executed=executed,
                      verified=verified, verification_evidence=verification_evidence or [])


def fail(error_type: str, error_message: str = "", *, data: dict | None = None) -> ToolResult:
    return ToolResult(success=False, error_type=error_type, error_message=error_message,
                      data=data or {})


def needs_confirm(summary: str, risk: str, data: dict | None = None) -> ToolResult:
    return ToolResult(success=False, summary=summary, needs_confirmation=True, risk=risk,
                      error_type="needs_confirmation", data=data or {})
