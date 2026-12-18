"""Create a privacy-safe draft evidence attachment for one field check.

This does not replace physical testing. It packages the current release-bound
diagnostic counters into a small JSON file that can be attached to
record_field_acceptance.py after the operator confirms the real-machine test
was performed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
import re
import sys
from pathlib import Path
from typing import Any

ROOT_FOR_IMPORT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_FOR_IMPORT))

from app.runtime import marketplace_evidence  # noqa: E402


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import RELEASE_VERSION  # noqa: E402
from app.runtime.release_requirements import FIELD_CHECK_IDS, FIELD_LABELS  # noqa: E402
from app.runtime import quality_metrics  # noqa: E402
from app.voice import latency_metrics  # noqa: E402


_SENSITIVE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)bearer\s+[a-z0-9._~+/=-]+"),
    re.compile(r"(?i)(api[_ -]?key|token|secret|password)\s*[:=]\s*[^&\s]+"),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    re.compile(r"(?i)[a-z]:\\(?:users|使用者|documents and settings)\\[^\s\"'<>|]+"),
    re.compile(r"(?i)https?://[^\s\"'<>?]+\?[^\s\"'<>]+"),
)


def _sha256(path: Path) -> str:
    if not path.is_file():
        return ""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_text(value: Any, *, limit: int = 120) -> str:
    text = str(value or "")[:limit]
    for pattern in _SENSITIVE_PATTERNS:
        text = pattern.sub("<redacted>", text)
    return text


def _safe_top_errors(rows: list[dict[str, Any]], *, key: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows[:8]:
        if not isinstance(row, dict):
            continue
        out.append({
            key: _safe_text(row.get(key) or row.get("reason") or row.get("error_type")),
            "count": int(row.get("count") or 0),
        })
    return out


def _skill_marketplace_summary(root: Path) -> dict[str, Any]:
    report_path = root / "reports" / "skill-marketplace-live-smoke.json"
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        report = {}
    publish = report.get("publish_test_skill") if isinstance(report.get("publish_test_skill"), dict) else {}
    read_only = report.get("read_only") if isinstance(report.get("read_only"), dict) else {}
    checks = []
    for row in (publish.get("checks") or [])[:12]:
        if isinstance(row, dict):
            checks.append({
                "name": _safe_text(row.get("name")),
                "ok": row.get("ok") is True,
                "status": row.get("status"),
            })
    validation = marketplace_evidence.validate(report)
    return {
        "present": bool(report),
        "cross_user_verified": validation["passed"],
        "observed_cross_user_verified": report.get("cross_user_verified") is True,
        "evidence_validation": validation,
        "read_only_api_ok": read_only.get("api_ok") is True,
        "publish_ok": publish.get("ok") is True,
        "skill_count": int(read_only.get("skill_count") or report.get("skill_count") or 0),
        "checks": checks,
        "privacy": "no_passwords_tokens_emails_paths_urls_or_private_skill_content",
    }


def build_draft(check_id: str, *, root: Path = ROOT, note: str = "") -> dict[str, Any]:
    if check_id not in FIELD_CHECK_IDS:
        raise ValueError(f"unknown check id: {check_id}")
    root = root.resolve()
    installer = root / "dist" / "XiaoyanAI-Setup.exe"
    quality = quality_metrics.scorecard()
    voice = latency_metrics.summary()
    response = latency_metrics.response_summary()
    task_quality = quality.get("task_quality") if isinstance(quality.get("task_quality"), dict) else {}
    payload: dict[str, Any] = {
        "schema_version": 1,
        "kind": "field_evidence_draft",
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "release_version": RELEASE_VERSION,
        "check_id": check_id,
        "check_label": FIELD_LABELS.get(check_id, check_id),
        "installer": {
            "present": installer.is_file(),
            "sha256": _sha256(installer),
        },
        "operator_note": _safe_text(note, limit=200),
        "quality": {
            "target_score": quality.get("target_score"),
            "measured_score": quality.get("measured_score"),
            "evidence_ready": quality.get("evidence_ready"),
            "release_gate_passed": quality.get("release_gate_passed"),
            "missing_evidence": list(quality.get("missing_evidence") or []),
            "sample_progress": quality.get("sample_progress") or {},
            "task_success_rate": task_quality.get("task_success_rate"),
            "verified_action_rate": task_quality.get("verified_action_rate"),
            "top_errors": _safe_top_errors(task_quality.get("top_errors") or [], key="error_type"),
        },
        "voice": {
            "recognition_count": voice.get("recognition_count"),
            "recognition_failure_rate": voice.get("recognition_failure_rate"),
            "ambient_ignored_count": voice.get("ambient_ignored_count"),
            "metrics": voice.get("metrics") or {},
            "response": {
                "response_count": response.get("response_count"),
                "success_count": response.get("success_count"),
                "failure_count": response.get("failure_count"),
                "metrics": response.get("metrics") or {},
                "reasons": _safe_top_errors(response.get("reasons") or [], key="reason"),
                "capture_modes": response.get("capture_modes") or [],
            },
        },
        "privacy": "summary_only_no_messages_audio_urls_accounts_paths_or_payloads",
    }
    if check_id == "skill_marketplace_cross_user":
        payload["skill_marketplace"] = _skill_marketplace_summary(root)
    return payload


def write_draft(check_id: str, *, root: Path = ROOT, output: Path | None = None,
                note: str = "") -> dict[str, Any]:
    payload = build_draft(check_id, root=root, note=note)
    out_dir = root / "reports" / "field-evidence-drafts"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = output or (out_dir / f"{check_id}-{stamp}.json")
    if not path.is_absolute():
        path = root / path
    encoded = json.dumps(payload, ensure_ascii=False, indent=2)
    if any(pattern.search(encoded) for pattern in _SENSITIVE_PATTERNS):
        raise ValueError("draft evidence contains sensitive data")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(encoded, encoding="utf-8")
    return {"ok": True, "path": str(path), "payload": payload}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", required=True, choices=FIELD_CHECK_IDS)
    parser.add_argument("--output", default="")
    parser.add_argument("--note", default="")
    args = parser.parse_args()
    try:
        result = write_draft(
            args.check,
            output=Path(args.output) if args.output else None,
            note=args.note,
        )
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"ok": True, "path": result["path"],
                      "privacy": result["payload"]["privacy"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
