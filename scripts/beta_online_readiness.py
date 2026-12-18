"""Beta-online readiness gate for opening Xiaoyan to limited testers.

This is intentionally weaker than ``formal_release_gate.py``.  It answers only:
"is the current build safe enough to expose as a Beta download for limited
testing?"  It must never be used to claim production readiness.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _web_manifest(root: Path) -> dict[str, Any]:
    path = root.parent / "xiaoyan-web" / "release_manifest.json"
    data = _read(path)
    return {
        "present": bool(data),
        "path": str(path),
        "version": str(data.get("version") or ""),
        "download_url": str(data.get("download_url") or ""),
        "sha256": str(data.get("sha256") or "").lower(),
        "notes": str(data.get("notes") or ""),
    }


def _required_gate(formal: dict[str, Any], name: str) -> bool:
    gates = formal.get("required_gates") if isinstance(formal.get("required_gates"), dict) else {}
    return gates.get(name) is True


def _installer_matches_public_release(installer: dict[str, Any],
                                      packet: dict[str, Any],
                                      web_manifest: dict[str, Any]) -> dict[str, Any]:
    release = packet.get("release") if isinstance(packet.get("release"), dict) else {}
    expected_version = str(installer.get("version") or release.get("version") or "")
    expected_sha = str(installer.get("sha256") or release.get("sha256") or "").lower()
    expected_url = str(release.get("download_url") or "")
    return {
        "version_matches": bool(expected_version and web_manifest.get("version") == expected_version),
        "sha256_matches": bool(expected_sha and web_manifest.get("sha256") == expected_sha),
        "download_url_matches": bool(expected_url and web_manifest.get("download_url") == expected_url),
        "asset_probe_ok": bool(((release.get("asset_probe") or {}).get("ok")) is True),
        "expected": {
            "version": expected_version,
            "sha256": expected_sha,
            "download_url": expected_url,
        },
        "web_manifest": {
            "version": web_manifest.get("version"),
            "sha256": web_manifest.get("sha256"),
            "download_url": web_manifest.get("download_url"),
            "notes": web_manifest.get("notes"),
        },
    }


def evaluate(root: Path = ROOT) -> dict[str, Any]:
    formal = _read(root / "reports" / "formal-release-gate.json")
    dashboard = _read(root / "reports" / "release-dashboard.json")
    packet = _read(root / "reports" / "public-release-packet.json")
    official = _read(root / "reports" / "official-site-readiness.json")
    installer = _read(root / "dist" / "installer-report.json")
    web_manifest = _web_manifest(root)
    version_match = _installer_matches_public_release(installer, packet, web_manifest)
    notes = str(web_manifest.get("notes") or "")
    production_missing = formal.get("missing_required_gates") or []
    beta_checks = {
        "package_and_architecture": _required_gate(formal, "package_and_architecture"),
        "official_site_update": _required_gate(formal, "official_site_update")
        and official.get("required_ok") is True,
        "skill_marketplace_cross_user": _required_gate(formal, "skill_marketplace_cross_user"),
        "local_operation_field": _required_gate(formal, "local_operation_field"),
        "eight_hour_soak": _required_gate(formal, "eight_hour_soak"),
        "public_release_packet": packet.get("ok") is True,
        "download_asset_verified": version_match["asset_probe_ok"],
        "web_manifest_matches_release": (
            version_match["version_matches"]
            and version_match["sha256_matches"]
            and version_match["download_url_matches"]
        ),
        "beta_notes_do_not_claim_stable": "穩定版" not in notes,
    }
    beta_ready = all(beta_checks.values())
    production_ready = formal.get("release_gate_passed") is True
    return {
        "schema_version": 1,
        "beta_ready": beta_ready,
        "production_ready": production_ready,
        "recommended_label": "Beta 測試版" if beta_ready and not production_ready else (
            "正式版" if production_ready else "暫不開放"
        ),
        "formal_evidence_score": formal.get("evidence_score"),
        "formal_missing_required_gates": production_missing,
        "beta_checks": beta_checks,
        "version_match": version_match,
        "site": official.get("site"),
        "current_stage": dashboard.get("stage"),
        "allowed_scope": (
            "limited_beta_testers_only_collect_install_login_voice_task_feedback"
            if beta_ready and not production_ready else ""
        ),
        "not_production_reasons": production_missing if not production_ready else [],
        "operator_notes": [
            "Beta can be opened to limited testers only; do not claim production readiness.",
            "Keep collecting physical microphone STT/TTS evidence and clean-machine field records.",
        ] if beta_ready and not production_ready else [],
        "privacy": "public_release_metadata_and_gate_booleans_only_no_tokens_no_passwords_no_user_data",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="reports/beta-online-readiness.json")
    parser.add_argument("--enforce", action="store_true")
    args = parser.parse_args(argv)
    report = evaluate(ROOT)
    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if args.enforce and report.get("beta_ready") is not True else 0


if __name__ == "__main__":
    raise SystemExit(main())
