"""Real dispatch through the registry, which is what the exposure gate needs.

Local and offline by construction: the message a user pastes here is often the most
sensitive thing they hand over that day, so the check must not leave the machine.
"""

from __future__ import annotations

from app.tools import manifest, registry


def test_a_scam_script_is_reported_with_reasons():
    registry.ensure_loaded()
    result = registry.dispatch("check_scam_signals", {
        "text": "【中信銀行】您的分期付款設定異常，請立即致電客服解除，否則帳戶將被凍結"})
    assert result.success and result.executed and result.verified
    assert result.data["risk"] in ("high", "elevated")
    assert result.data["signal_count"] >= 2
    assert all(s.get("reason") for s in result.data["signals"]), "every signal explains itself"


def test_an_ordinary_message_is_not_called_safe():
    """The dangerous failure is reassurance. 「No signals」 must be reported as a
    statement about the check, not about the message."""
    registry.ensure_loaded()
    result = registry.dispatch("check_scam_signals", {"text": "明天下午三點開會，記得帶筆電"})
    assert result.success
    assert result.data["risk"] == "no_signals_found"
    assert "不代表" in result.summary and "安全" in result.summary
    assert "這是安全的" not in result.summary


def test_empty_input_fails_honestly():
    registry.ensure_loaded()
    result = registry.dispatch("check_scam_signals", {"text": "   "})
    assert result.success is False and result.error_type == "no_text"


def test_record_manifest_evidence():
    registry.ensure_loaded()
    ok = registry.dispatch("check_scam_signals", {"text": "請提供簡訊驗證碼並下載 AnyDesk"})
    assert ok.success and ok.data["risk"] == "high"
    manifest.record([{"tool_name": "check_scam_signals",
                      "test_name": "test_record_manifest_evidence",
                      "passed": True}])
