"""The AI spending budget for work 小言 does by itself (standing assignments first).

Owner, 2026-11-16 (Phase 2): 「Default external AI spending limit: zero. No paid API
calls without explicit approval… If costs cannot be reliably determined, stop or require
explicit authorization rather than assume usage is free… Do not make real AI requests,
even using free-tier quotas, without my approval.」

So, before any real AI request made on the owner's behalf by a standing assignment:
  * real AI must be switched on by the owner (`real_ai_enabled`), with a daily AND a
    monthly limit above zero - the default is off and 0;
  * the model's price must be known (`model_router.price_per_mtok`); an unknown price
    stops the request - a free key is not assumed to be free;
  * the request's worst case (prompt + the full output allowance) must fit what is left
    of today's AND this month's limit;
  * after it, the cost is worked out from the usage the provider reported; when the
    provider reported none, the estimate is kept and further requests stop until the
    owner looks (`usage_unverified`).
Cached input is priced at the full input price (no discount assumed).

Simulated AI responses are recorded too, apart and at no cost, so the page can show what
a real run WOULD have used - never mixed with what was really spent.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from app import paths
from app.files import atomic

DEFAULTS = {"real_ai_enabled": False, "daily_usd": 0.0, "monthly_usd": 0.0,
            "approved_at": None, "usage_unverified": False, "provider": "", "model": ""}
KEEP = 3000
_LOCK = threading.RLock()
# The clock the budget reads. The seven-day simulation runs on mock time and puts its
# clock here so 「today」 and 「this month」 follow it; production reads the real time.
CLOCK: Optional[Callable[[], float]] = None


def _now() -> float:
    return CLOCK() if CLOCK is not None else time.time()


def _dir() -> Path:
    return Path(paths.DATA_ROOT) / "ai_budget"


def _read(name: str, default: Any) -> Any:
    try:
        return json.loads((_dir() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def settings() -> dict[str, Any]:
    with _LOCK:
        return {**DEFAULTS, **_read("settings.json", {})}


def update(*, daily_usd: Optional[float] = None, monthly_usd: Optional[float] = None,
           real_ai_enabled: Optional[bool] = None, usage_checked: bool = False,
           provider: Optional[str] = None, model: Optional[str] = None) -> dict[str, Any]:
    """The owner's settings. Real AI can be on only with both limits above zero and ONE
    provider + model whose price is known; changing the model switches real AI off again
    (a dearer model is never taken on by itself)."""
    with _LOCK:
        s = settings()
        if daily_usd is not None:
            s["daily_usd"] = max(0.0, round(float(daily_usd), 4))
        if monthly_usd is not None:
            s["monthly_usd"] = max(0.0, round(float(monthly_usd), 4))
        if provider is not None and provider != s["provider"]:
            s["provider"], s["real_ai_enabled"] = str(provider), False
        if model is not None and model != s["model"]:
            s["model"], s["real_ai_enabled"] = str(model), False
        if real_ai_enabled is not None:
            s["real_ai_enabled"] = bool(real_ai_enabled)
            s["approved_at"] = time.time() if real_ai_enabled else None
        if s["real_ai_enabled"] and (s["daily_usd"] <= 0 or s["monthly_usd"] <= 0
                                     or not s["provider"] or not s["model"] or price(s["model"]) is None):
            s["real_ai_enabled"] = False
        if not s["real_ai_enabled"]:
            s["approved_at"] = None          # a refused or withdrawn switch-on leaves no approval time
        if usage_checked:
            s["usage_unverified"] = False
        atomic.write_text(_dir() / "settings.json", json.dumps(s, ensure_ascii=False))
        return s


def _ledger() -> list[dict[str, Any]]:
    return _read("ledger.json", [])


def _local(ts: float) -> datetime:
    from zoneinfo import ZoneInfo

    return datetime.fromtimestamp(ts, timezone.utc).astimezone(ZoneInfo("Asia/Taipei"))


def spent(*, now: Optional[float] = None) -> dict[str, float]:
    """Real money spent today and this month (Taiwan time). Simulated entries excluded."""
    t = _local(now or _now())
    day = month = 0.0
    for e in _ledger():
        if e.get("simulated"):
            continue
        at = _local(float(e.get("at") or 0))
        if at.year == t.year and at.month == t.month:
            month += float(e.get("usd") or 0)
            if at.day == t.day:
                day += float(e.get("usd") or 0)
    return {"today": round(day, 6), "month": round(month, 6)}


def price(model: str) -> Optional[tuple[float, float]]:
    from app.agent import model_router

    return model_router.price_per_mtok(model)


def cost(model: str, input_tokens: int, output_tokens: int) -> Optional[float]:
    p = price(model)
    if p is None:
        return None
    return round(input_tokens * p[0] / 1e6 + output_tokens * p[1] / 1e6, 6)


def check(model: str, est_input_tokens: int, max_output_tokens: int, *, now: Optional[float] = None) -> dict[str, Any]:
    """May a real AI request of this size be made now? {'ok', 'reason', 'message', 'est_usd'}."""
    s = settings()
    if not s["real_ai_enabled"]:
        return {"ok": False, "reason": "real_ai_disabled",
                "message": "真的 AI 撰寫還沒有開啟（預設不花錢）。要用請在預算設定開啟，並設定每日與每月上限。"}
    if s["usage_unverified"]:
        return {"ok": False, "reason": "usage_unverified",
                "message": "上一次 AI 請求沒有回報實際用量，費用只能估計；在你確認之前不再發出請求。"}
    worst = cost(model, est_input_tokens, max_output_tokens)
    if worst is None:
        return {"ok": False, "reason": "cost_unknown",
                "message": f"不知道模型「{model}」的價格，無法控制費用，所以沒有發出請求。"}
    used = spent(now=now)
    if used["today"] + worst > s["daily_usd"]:
        return {"ok": False, "reason": "daily_exhausted", "est_usd": worst,
                "message": f"今天的 AI 預算不夠（已用 US${used['today']:.4f}／上限 US${s['daily_usd']:.4f}，這次最多需要 US${worst:.4f}）。"}
    if used["month"] + worst > s["monthly_usd"]:
        return {"ok": False, "reason": "monthly_exhausted", "est_usd": worst,
                "message": f"本月的 AI 預算不夠（已用 US${used['month']:.4f}／上限 US${s['monthly_usd']:.4f}，這次最多需要 US${worst:.4f}）。"}
    return {"ok": True, "reason": "", "message": "", "est_usd": worst}


def record(*, provider: str, model: str, usage: Optional[dict], purpose: str, simulated: bool = False,
           est_input_tokens: int = 0, est_output_tokens: int = 0, ref: str = "",
           stand_in: bool = False) -> dict[str, Any]:
    """Write one request down. A real request without reported usage keeps the estimate
    and stops further real requests until the owner looks.

    `stand_in`: the real path was exercised by a local stand-in for the model (a test or
    the seven-day simulation, in a throwaway folder). It counts against the limits there -
    that is what it tests - but it is marked, and shown as 「替身」, never as money spent."""
    usage = usage or {}
    # Providers name the counts differently: Gemini reports its own usageMetadata
    # (promptTokenCount / candidatesTokenCount / thoughtsTokenCount), OpenAI prompt_tokens /
    # completion_tokens. Read as the 2026-11-16 real-AI evaluation found it: with only the
    # first names read, every real Gemini request was 「usage not reported」.
    given_in = usage.get("input_tokens") or usage.get("promptTokenCount") or usage.get("prompt_tokens")
    given_out = usage.get("output_tokens") or usage.get("candidatesTokenCount") or usage.get("completion_tokens")
    reported = bool(given_in or given_out)
    tin = int(given_in or (0 if reported else est_input_tokens))
    tout = int(given_out or 0) + int(usage.get("thoughts_tokens") or usage.get("thoughtsTokenCount") or 0)
    if not reported:
        tout = est_output_tokens
    usd = 0.0 if simulated else float(cost(model, tin, tout) or 0.0)
    entry = {"at": _now(), "provider": provider, "model": model, "input_tokens": tin,
             "output_tokens": tout, "usd": round(usd, 6), "simulated": simulated,
             "estimated": not reported, "purpose": purpose, "ref": ref}
    if stand_in:
        entry["stand_in"] = True
    with _LOCK:
        rows = _ledger()
        rows.append(entry)
        atomic.write_text(_dir() / "ledger.json", json.dumps(rows[-KEEP:], ensure_ascii=False))
        if not simulated and not reported:
            s = settings()
            s["usage_unverified"] = True
            atomic.write_text(_dir() / "settings.json", json.dumps(s, ensure_ascii=False))
    return entry


def summary() -> dict[str, Any]:
    rows = _ledger()
    sim = [r for r in rows if r.get("simulated")]
    stand = [r for r in rows if r.get("stand_in")]
    return {"settings": settings(), "spent": spent(),
            "simulated": {"requests": len(sim), "input_tokens": sum(int(r["input_tokens"]) for r in sim),
                          "output_tokens": sum(int(r["output_tokens"]) for r in sim)},
            "stand_in": {"requests": len(stand), "usd": round(sum(float(r.get("usd") or 0) for r in stand), 6)},
            "recent": rows[-20:][::-1]}


def forget_all() -> None:
    with _LOCK:
        for name in ("settings.json", "ledger.json"):
            try:
                (_dir() / name).unlink()
            except Exception:  # noqa: BLE001
                pass
