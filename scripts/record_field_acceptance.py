"""Create a privacy-reviewed, release-bound physical acceptance record."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import re
import shutil
import sys
import uuid
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import RELEASE_VERSION  # noqa: E402
from app.runtime.release_requirements import FIELD_CHECK_IDS  # noqa: E402


_SENSITIVE = re.compile(
    r"(?i)(bearer\s+[a-z0-9._-]+|api[_ -]?key\s*[:=]|password\s*[:=]|"
    r"token\s*[:=]|[\w.+-]+@[\w.-]+\.[a-z]{2,})"
)
_PRIVATE_LOCATION = re.compile(
    r"(?i)("
    r"(?:[a-z]:\\(?:users|使用者|documents and settings)\\[^\s\"'<>|]+)"
    r"|(?:[a-z]:\\[^\s\"'<>|]+\\[^\s\"'<>|]+)"
    r"|(?:https?://[^\s\"'<>?]+\\?[^\s\"'<>]+)"
    r")"
)
_TEXT_EXTENSIONS = {".txt", ".json", ".log", ".md", ".csv", ".yaml", ".yml"}
_TEXT_SCAN_LIMIT = 512 * 1024


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _windows_build() -> int:
    getter = getattr(sys, "getwindowsversion", None)
    if callable(getter):
        try:
            return int(getter().build)
        except (AttributeError, TypeError, ValueError):
            pass
    match = re.search(r"\b(\d{5})\b", platform.version())
    return int(match.group(1)) if match else 0


def _evidence_text_for_scan(path: Path) -> str:
    if path.suffix.lower() not in _TEXT_EXTENSIONS:
        return ""
    try:
        raw = path.read_bytes()[:_TEXT_SCAN_LIMIT]
    except OSError:
        return ""
    if b"\x00" in raw:
        return ""
    return raw.decode("utf-8", errors="replace")


def _assert_redacted_text(text: str, *, label: str) -> None:
    if _SENSITIVE.search(text):
        raise ValueError(f"{label} may contain an email, password, token, or API key")
    if _PRIVATE_LOCATION.search(text):
        raise ValueError(f"{label} may contain a full local path or URL query parameters")


def create_record(*, check_id: str, evidence_file: Path, summary: str,
                  passed: bool, root: Path = ROOT,
                  installer_file: Path | None = None) -> tuple[Path, dict]:
    if check_id not in FIELD_CHECK_IDS:
        raise ValueError(f"unknown check id: {check_id}")
    evidence_file = evidence_file.resolve()
    if not evidence_file.is_file() or evidence_file.stat().st_size <= 0:
        raise ValueError("evidence file is missing or empty")
    summary = " ".join((summary or "").split())
    if len(summary) < 8 or len(summary) > 240:
        raise ValueError("summary must contain 8-240 characters")
    _assert_redacted_text(summary, label="summary")
    evidence_text = _evidence_text_for_scan(evidence_file)
    if evidence_text:
        _assert_redacted_text(evidence_text, label="text evidence")
    installer = (installer_file or (root / "dist" / "XiaoyanAI-Setup.exe")).resolve()
    if not installer.is_file():
        raise ValueError("current installer is missing; build it before field acceptance")
    records_dir = root / "reports" / "field-evidence-records"
    records_dir.mkdir(parents=True, exist_ok=True)
    record_id = uuid.uuid4().hex
    suffix = evidence_file.suffix.lower()[:12] or ".bin"
    artifact_name = f"{check_id}-{record_id}.evidence{suffix}"
    artifact = records_dir / artifact_name
    shutil.copy2(evidence_file, artifact)
    user_profile = os.environ.get("USERPROFILE") or str(Path.home())
    record = {
        "schema_version": 2,
        "record_id": record_id,
        "check_id": check_id,
        "passed": bool(passed),
        "tested_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "release_version": RELEASE_VERSION,
        "installer_sha256": _sha256(installer),
        "environment": {
            "os": platform.system(),
            "windows_build": _windows_build(),
            "architecture": platform.machine(),
            "user_profile_has_non_ascii": any(ord(char) > 127 for char in user_profile),
            "privacy": "no_username_hostname_or_profile_path",
        },
        "evidence": {
            "artifact": artifact_name,
            "sha256": _sha256(artifact),
            "size_bytes": artifact.stat().st_size,
            "summary": summary,
            "redaction_confirmed": True,
        },
    }
    output = records_dir / f"{check_id}-{record_id}.json"
    output.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return output, record


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", required=True, choices=FIELD_CHECK_IDS)
    parser.add_argument("--evidence-file", required=True)
    parser.add_argument("--summary", required=True)
    parser.add_argument("--result", choices=("pass", "fail"), required=True)
    parser.add_argument("--installer", default="dist/XiaoyanAI-Setup.exe")
    parser.add_argument("--confirm-redacted", action="store_true")
    args = parser.parse_args()
    if not args.confirm_redacted:
        parser.error("--confirm-redacted is required after reviewing the attachment")
    try:
        output, record = create_record(
            check_id=args.check,
            evidence_file=Path(args.evidence_file),
            summary=args.summary,
            passed=args.result == "pass",
            installer_file=Path(args.installer),
        )
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"ok": True, "record": str(output), "check_id": record["check_id"],
                      "passed": record["passed"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
