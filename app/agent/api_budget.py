"""Answer 「我的 API 還剩多少錢」 without inventing a number.

What is knowable differs by provider, and pretending otherwise is the failure this
whole codebase is built against:

  OpenRouter  a normal key reads its own balance (GET /api/v1/auth/key).
  Anthropic   usage and cost reports need an Admin key (sk-ant-admin...), raw
              HTTP only - the SDKs do not carry them. A normal key is rejected.
  OpenAI      same shape: the cost endpoint needs an admin key.
  Gemini      no billing API. Google Cloud Console holds it.

So the honest answer has two halves: what 小言 itself spent, which it now records
locally and can always report, and the account balance, which it reports only
where the provider actually exposes one and otherwise says where to look.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from app.logging_setup import get_logger
from app.runtime import api_usage
from app.security import keystore

logger = get_logger("app.agent.api_budget")

_OPENROUTER_KEY_URL = "https://openrouter.ai/api/v1/auth/key"
_TIMEOUT_S = 8

# Where a person can see the real number when the API will not give it to us.
_CONSOLE = {
    "claude": "console.anthropic.com 的 Billing 頁",
    "openai": "platform.openai.com 的 Billing 頁",
    "gemini": "Google Cloud Console 的帳單頁",
}


def _openrouter_balance() -> dict[str, Any]:
    """The one provider whose ordinary key can read its own remaining credit."""
    try:
        key = keystore.get_api_key("openrouter")
    except Exception:  # noqa: BLE001
        key = ""
    if not key:
        return {"available": False, "reason": "no_key"}
    request = urllib.request.Request(
        _OPENROUTER_KEY_URL, headers={"Authorization": "Bearer " + key})
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_S) as response:
            payload = json.loads(response.read().decode("utf-8")).get("data") or {}
    except urllib.error.HTTPError as exc:
        return {"available": False, "reason": "http_" + str(exc.code)}
    except Exception as exc:  # noqa: BLE001 - offline is a normal state, not a crash
        return {"available": False, "reason": type(exc).__name__}
    limit = payload.get("limit")
    used = payload.get("usage")
    remaining = payload.get("limit_remaining")
    if remaining is None and limit is not None and used is not None:
        remaining = float(limit) - float(used)
    return {"available": True, "used_usd": used, "limit_usd": limit,
            "remaining_usd": remaining}


_ASK_CUES = ("餘額", "還剩多少", "剩多少", "花了多少", "用了多少",
             "多少錢", "費用", "帳單", "扣了多少", "credit", "balance", "quota")
# Not a bare 你: 「你幫我算一下去日本五天的費用」 is a trip, not 小言's bill.
_SUBJECT_CUES = ("api", "API", "金鑰", "充值", "token", "模型", "小言", "你花了", "你用了", "你的費用",
                 "你的帳單", "你的餘額")


def asks_about_budget(text: str) -> bool:
    """「我的 API 還剩多少」 / 「這個月花了多少」.

    Both cues are required: 「這個房子剩多少額度」 is about a mortgage, and a
    spend question with no subject at all is better handled by the normal path.
    """
    t = str(text or "")
    low = t.lower()
    if not any(cue.lower() in low for cue in _ASK_CUES):
        return False
    return any(cue.lower() in low for cue in _SUBJECT_CUES)


def report() -> dict[str, Any]:
    """Local spend plus whatever balance can honestly be read."""
    spend = api_usage.summary()
    balances: dict[str, Any] = {}
    for provider in ("claude", "openai", "gemini"):
        try:
            configured = keystore.has_api_key(provider)
        except Exception:  # noqa: BLE001
            configured = False
        if not configured:
            continue
        balances[provider] = {
            "available": False,
            # Not 「查詢失敗」: nothing failed. This kind of key is not permitted to
            # ask, which is a different fact and the user can act on it.
            "reason": "needs_admin_key",
            "where": _CONSOLE.get(provider, ""),
        }
    openrouter = _openrouter_balance()
    if openrouter.get("available") or openrouter.get("reason") != "no_key":
        balances["openrouter"] = openrouter
    return {"spend": spend, "balances": balances}


def answer() -> str:
    """The reply, in plain Traditional Chinese, claiming only what is known."""
    data = report()
    spend = data["spend"]
    lines: list[str] = []
    total = spend.get("total_usd_estimate") or 0
    if spend.get("turns"):
        # US$0.00 for a real amount reads as 「nothing was used」. Below a cent, say so.
        money = "不到 US$0.01" if 0 < total < 0.01 else f"約 US${total:.2f}"
        parts = [f"{p} {e['turns']} 次" for p, e in sorted(spend.get("by_provider", {}).items())]
        # One line: the reply passes through a formatter that collapses newlines, so a
        # bulleted list arrived as a run-on sentence.
        lines.append(f"這個月（{spend['month']}）我幫你跑了 {spend['turns']} 次（"
                     + "、".join(parts) + f"），依官方牌價估算{money}。"
                     "這是估的，不是帳單金額——實際會有快取折扣和方案差異。")
    else:
        lines.append("這個月還沒有用量紀錄，所以我沒有可以估的數字。")
    if spend.get("models_without_a_price"):
        lines.append("有幾個模型我沒有公開單價（"
                     + "、".join(spend["models_without_a_price"][:3])
                     + "），那部分沒有算進金額。")

    readable = [(p, b) for p, b in data["balances"].items() if b.get("available")]
    for provider, entry in readable:
        remaining = entry.get("remaining_usd")
        if remaining is not None:
            lines.append(f"{provider} 帳戶餘額：約 US${float(remaining):.2f}。")
    blocked = [(p, b) for p, b in data["balances"].items()
               if not b.get("available") and b.get("reason") == "needs_admin_key"]
    if blocked:
        names = "、".join(p for p, _ in blocked)
        where = next((b.get("where") for _, b in blocked if b.get("where")), "")
        lines.append(f"至於 {names} 的帳戶餘額，我查不到——那需要管理員層級的金鑰，"
                     f"一般 API 金鑰沒有權限問。要看實際餘額請到 {where}。")
    return "\n".join(lines)
