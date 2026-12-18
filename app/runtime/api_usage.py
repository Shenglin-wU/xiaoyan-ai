"""What 小言 has actually spent on model calls, recorded locally.

The user asked how much API credit is left. A normal API key cannot answer that:
Anthropic's usage and cost reports need an Admin key (sk-ant-admin...) over raw
HTTP, OpenAI's cost endpoint likewise, and Gemini has no such API at all — only
OpenRouter exposes a remaining balance to an ordinary key. So the balance half of
the question belongs to whoever holds those credentials.

The half 小言 owns is what IT used. Token counts came back on every response and
were thrown away when the turn ended, so it could not answer even 「我這個月花了
多少」. They are appended here instead: one line per turn, no prompt text, no
reply text, no key — provider, model, token counts, and a timestamp.

The money figure is an ESTIMATE from list prices and is reported as one. Actual
billing includes discounts, cache repricing, and tiers this cannot see.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from typing import Any

from app import paths
from app.agent import model_router
from app.logging_setup import get_logger

logger = get_logger("app.runtime.api_usage")

_FILENAME = "api_usage.jsonl"
_LOCK = threading.Lock()
_MAX_ROWS = 20000


def _path():
    return paths.LOGS_PATH / _FILENAME


def record(provider: str, model: str, usage: dict[str, Any] | None) -> None:
    """Append one turn's token usage. Never raises — telemetry cannot break a turn."""
    try:
        usage = usage or {}
        row = {
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "provider": str(provider or "unknown"),
            "model": str(model or ""),
            "input_tokens": int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0),
            "output_tokens": int(usage.get("output_tokens") or usage.get("completion_tokens") or 0),
            "cached_tokens": int(usage.get("cache_read_input_tokens") or 0),
        }
        if not (row["input_tokens"] or row["output_tokens"]):
            return
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001 - a ledger write must never break a reply
        logger.info("usage not recorded: %s", type(exc).__name__)


def _rows() -> list[dict[str, Any]]:
    path = _path()
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[-_MAX_ROWS:]:
            line = line.strip()
            if line.startswith("{"):
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return out


def summary(*, month: str = "") -> dict[str, Any]:
    """Spend so far, by provider. `month` is YYYY-MM; empty means the current one."""
    month = month or datetime.now(timezone.utc).strftime("%Y-%m")
    by_provider: dict[str, dict[str, Any]] = {}
    unpriced: set[str] = set()
    turns = 0
    for row in _rows():
        if not str(row.get("at", "")).startswith(month):
            continue
        turns += 1
        provider = str(row.get("provider") or "unknown")
        entry = by_provider.setdefault(provider, {
            "turns": 0, "input_tokens": 0, "output_tokens": 0, "usd": 0.0,
        })
        entry["turns"] += 1
        entry["input_tokens"] += int(row.get("input_tokens") or 0)
        entry["output_tokens"] += int(row.get("output_tokens") or 0)
        price = model_router.price_per_mtok(str(row.get("model") or ""))
        if price is None:
            unpriced.add(str(row.get("model") or "?"))
            continue
        entry["usd"] += (int(row.get("input_tokens") or 0) / 1e6) * price[0]
        entry["usd"] += (int(row.get("output_tokens") or 0) / 1e6) * price[1]
    total = round(sum(e["usd"] for e in by_provider.values()), 4)
    for entry in by_provider.values():
        entry["usd"] = round(entry["usd"], 4)
    return {
        "month": month,
        "turns": turns,
        "total_usd_estimate": total,
        "by_provider": by_provider,
        # Named, not silently dropped: a model with no published price contributes
        # tokens to the counts and nothing to the money, and the reader must know.
        "models_without_a_price": sorted(unpriced),
        "basis": "list_prices_estimate_not_billing",
    }
