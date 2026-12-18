"""「Gemini 連線暫時不可用」 was said when the connection was fine.

A malformed request payload — ours — produced a 400, and the failure message
blamed the connection. The health probe said the provider was reachable at the
same moment, so the reply contradicted the diagnostic beside it. I read that
message three times today as Google being down; I had written the bug.

Which side to look at is the most useful thing a failure can tell someone.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

import app.providers.provider_health as provider_health
from app.agent.router import _brain_problem_phrase


def _phrase(status: str, brain_reason: str = "") -> str:
    with patch.object(provider_health, "check", return_value={"active_status": status}):
        return _brain_problem_phrase(brain_reason)


def test_a_reachable_provider_is_not_a_connection_failure():
    phrase = _phrase("ok")
    assert "小言這邊的問題" in phrase
    assert "不是你的金鑰或網路" in phrase
    assert "連線暫時不可用" not in phrase


def test_a_real_connection_failure_still_says_so():
    assert "連線暫時不可用" in _phrase("network_error")


@pytest.mark.parametrize("status,expected", [
    ("auth_error", "拒絕了這把金鑰"),
    ("rate_limited", "額度"),
    ("tls_error", "防毒"),
])
def test_each_cause_reads_differently(status, expected):
    assert expected in _phrase(status)


def test_a_missing_key_tells_them_where_to_put_one():
    # Where the key goes, in the place that exists (2026-10-22: the 設定頁 is gone).
    assert "更換 AI 金鑰" in _phrase("ok", brain_reason="no_api_key")
