"""Scam-signal check for a message or link the user was sent.

Local and offline on purpose: what a person pastes here — a bank SMS, a LINE
message from someone claiming to be family — is often the most sensitive thing
they will hand over all day, and it must not leave the machine to be checked.

The tool reports signals with reasons. It never returns 「safe」: 「no signals
found」 is a statement about this check, and a tool that reassures someone about a
scam it did not recognise has done more damage than one that says nothing.
"""

from __future__ import annotations

from app.agent import scam_check
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    return True


def _check(payload: dict) -> ToolResult:
    text = str(payload.get("text") or "")
    if not text.strip():
        return results.fail("no_text", "沒有內容可以看。請把可疑的訊息或連結貼上來。")
    outcome = scam_check.analyse(text)
    return results.ok(
        scam_check.summarise(outcome),
        {"risk": outcome["risk"], "signals": outcome["signals"],
         "signal_count": outcome["signal_count"], "codes": outcome["codes"]},
        executed=True, verified=True,
        verification_evidence=["analysed_locally", f"scam_risk:{outcome['risk']}"],
    )


def _map(args: dict) -> dict:
    return {"text": args.get("text") or args.get("message") or ""}


register(ToolSpec(
    name="check_scam_signals",
    description="在本機檢查一則可疑訊息或連結有沒有常見的詐騙特徵（假包裹、假銀行、"
                "假檢警、投資群組、要驗證碼、要遠端操作、假冒親友、可疑網址）。"
                "使用者問「這是詐騙嗎」「這封簡訊安全嗎」時用這個工具。"
                "回報的是特徵與理由，不會、也不能保證訊息安全。",
    parameters_schema={"type": "object", "required": ["text"], "properties": {
        "text": {"type": "string", "description": "使用者收到的完整訊息或連結原文"}}},
    handler=_check, capability=_available, payload_mapper=_map,
    risk_level="low", state=STABLE, has_integration_test=True, domain="analysis",
))
