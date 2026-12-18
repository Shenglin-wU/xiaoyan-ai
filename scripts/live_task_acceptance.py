"""Exercise safe deterministic tasks through the running production HTTP API.

The requests are explicitly tagged ``acceptance`` so their telemetry is useful
for regression diagnosis but cannot count as real-user field evidence.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.agent import progress  # noqa: E402

DEFAULT_OUTPUT = ROOT / "reports" / "live-task-acceptance.json"
CASES = (
    {"id": "direct_time", "message": "現在幾點", "reason": "direct_time"},
    {"id": "direct_date", "message": "今天日期", "reason": "direct_date"},
    {"id": "capability", "message": "你可以做什麼", "reason": "capability_inquiry"},
    {"id": "wake_greeting", "message": "早安", "reason": "wake_greeting"},
    {"id": "weather", "message": "台北天氣", "reason": "weather_direct"},
)


def _post(url: str, payload: dict[str, Any], timeout: float) -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8", errors="replace"))
        except (TypeError, ValueError):
            body = {}
        return int(exc.code), body


def run(base_url: str = "http://127.0.0.1:8800", output: str | Path = DEFAULT_OUTPUT,
        timeout: float = 15.0) -> dict[str, Any]:
    rows = []
    conversation_id = "acceptance-" + uuid.uuid4().hex
    endpoint = base_url.rstrip("/") + "/api/chat"
    for case in CASES:
        started = time.perf_counter()
        error_type = ""
        try:
            http_status, body = _post(endpoint, {
                "message": case["message"],
                "conversation_id": conversation_id,
                "client_mode": "acceptance",
                "source": "local",
            }, timeout)
        except Exception as exc:  # noqa: BLE001 - report transport failures honestly
            http_status, body = 0, {}
            error_type = type(exc).__name__
        wall_ms = round((time.perf_counter() - started) * 1000, 1)
        meta = body.get("meta") or {}
        metrics = body.get("metrics") or {}
        steps = [step for step in (body.get("steps") or []) if isinstance(step, dict)]
        reason = str(meta.get("reason") or "")
        elapsed = metrics.get("total_elapsed_ms")
        ok = bool(
            http_status == 200
            and body.get("ok") is True
            and body.get("status") == progress.DONE
            and reason == case["reason"]
            and isinstance(elapsed, (int, float))
            and elapsed >= 0
        )
        rows.append({
            "case_id": case["id"],
            "ok": ok,
            "http_status": http_status,
            "status": body.get("status"),
            "reason": reason,
            "reported_total_elapsed_ms": elapsed,
            "wall_elapsed_ms": wall_ms,
            "tool_steps": len([step for step in steps if step.get("tool")]),
            "verified_steps": len([step for step in steps
                                   if step.get("tool") and step.get("verified")]),
            "error_type": error_type or str(body.get("error_type") or ""),
        })
    report = {
        "schema_version": 1,
        "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "ok": all(row["ok"] for row in rows),
        "base_url": base_url,
        "client_mode": "acceptance",
        "cases": rows,
        "privacy": "no_messages_responses_urls_accounts_paths_or_payloads",
        "honesty": "automated_acceptance_is_excluded_from_real_user_field_evidence",
    }
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8800")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--timeout", type=float, default=15.0)
    args = parser.parse_args()
    report = run(args.base_url, args.output, args.timeout)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
