"""Report physical Windows field-acceptance status for the current installer.

This is a read-only helper. It reuses the same validation logic as the formal
release gate so the field checklist cannot drift from the final 90-point gate.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.runtime.release_requirements import FIELD_LABELS, FIELD_LABELS_ZH  # noqa: E402
import formal_release_gate  # noqa: E402


FIELD_EVIDENCE_REFS: dict[str, list[str]] = {}


def _existing_evidence_refs(root: Path, check_id: str) -> list[str]:
    refs = []
    for rel in FIELD_EVIDENCE_REFS.get(check_id, []):
        if (root / rel).is_file():
            refs.append(rel)
    return refs


def status(root: Path = ROOT) -> dict[str, Any]:
    field_rows, passed_count = formal_release_gate._field_results(root)
    installer = root / "dist" / "XiaoyanAI-Setup.exe"
    installer_sha = formal_release_gate._sha256(installer) if installer.is_file() else ""
    rows = []
    for row in field_rows:
        name = str(row.get("name") or "")
        record_command = (
            f"python scripts/record_field_acceptance.py --check {name} "
            "--evidence-file <redacted-file> --summary \"<8-240 chars>\" "
            "--result pass --installer dist/XiaoyanAI-Setup.exe --confirm-redacted"
        )
        rows.append({
            "check_id": name,
            "label": FIELD_LABELS.get(name, name),
            "label_zh": FIELD_LABELS_ZH.get(name, FIELD_LABELS.get(name, name)),
            "passed": row.get("passed") is True,
            "validation": row.get("validation"),
            "record_count": int(row.get("record_count") or 0),
            "tested_at": row.get("tested_at"),
            "evidence_present": row.get("evidence_present") is True,
            "evidence_refs": _existing_evidence_refs(root, name),
            "record_command": None if row.get("passed") is True else record_command,
        })
    missing = [row for row in rows if not row["passed"]]
    next_missing = missing[0] if missing else None
    return {
        "schema_version": 1,
        "installer_present": installer.is_file(),
        "installer_sha256": installer_sha,
        "passed_count": passed_count,
        "total_count": len(field_rows),
        "missing_count": len(missing),
        "all_passed": passed_count == len(field_rows) and bool(field_rows),
        "checks": rows,
        "missing_checks": missing,
        "next_missing_check": next_missing,
        "next_record_command": (
            next_missing.get("record_command")
            if isinstance(next_missing, dict)
            else None
        ),
        "privacy": "status_only_no_attachment_content_no_paths_no_identity",
        "next_record_command_template": (
            "python scripts/record_field_acceptance.py --check <check_id> "
            "--evidence-file <redacted-file> --summary \"<8-240 chars>\" "
            "--result pass --installer dist/XiaoyanAI-Setup.exe --confirm-redacted"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="reports/field-acceptance-status.json")
    parser.add_argument("--enforce", action="store_true")
    args = parser.parse_args()
    result = status(ROOT)
    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if args.enforce and not result["all_passed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
