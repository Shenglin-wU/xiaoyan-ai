"""Sync the built Windows installer into the public release-assets repo.

This script is intentionally local-only: it copies ``dist/XiaoyanAI-Setup.exe``
into ``xiaoyan-releases/downloads/<version>/`` and writes the matching
``.sha256`` file.  It does not commit or push.  Operators can review the repo
diff before publishing the asset.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RELEASE_REPO = ROOT.parent / "xiaoyan-releases"
INSTALLER_NAME = "XiaoyanAI-Setup.exe"
SHA_NAME = "XiaoyanAI-Setup.sha256"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_installer_report(root: Path = ROOT) -> dict[str, Any]:
    try:
        data = json.loads((root / "dist" / "installer-report.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def sync_asset(*, root: Path = ROOT, release_repo: Path = DEFAULT_RELEASE_REPO,
               dry_run: bool = False) -> dict[str, Any]:
    report = _read_installer_report(root)
    version = str(report.get("version") or "").strip()
    installer = root / "dist" / INSTALLER_NAME
    expected_sha = str(report.get("sha256") or "").strip().lower()
    actual_sha = _sha256(installer) if installer.exists() else ""
    target_dir = release_repo / "downloads" / version
    target_installer = target_dir / INSTALLER_NAME
    target_sha = target_dir / SHA_NAME
    errors: list[str] = []
    if not version:
        errors.append("missing_version")
    if not installer.exists():
        errors.append("missing_installer")
    if not expected_sha or expected_sha != actual_sha:
        errors.append("installer_report_sha_mismatch")
    if not release_repo.exists():
        errors.append("missing_release_repo")

    result: dict[str, Any] = {
        "ok": not errors,
        "dry_run": dry_run,
        "version": version,
        "installer": str(installer),
        "release_repo": str(release_repo),
        "target_installer": str(target_installer),
        "target_sha256_file": str(target_sha),
        "sha256": actual_sha,
        "errors": errors,
        "published": False,
        "next_steps": [
            "Review the xiaoyan-releases diff.",
            "Commit and push xiaoyan-releases when ready.",
            "Then rerun prepare_public_release.py and sync_web_release_manifest.py.",
        ],
        "privacy": "public_binary_metadata_only_no_tokens_no_user_data",
    }
    if errors or dry_run:
        return result

    target_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(installer, target_installer)
    target_sha.write_text(f"{actual_sha}  {INSTALLER_NAME}\n", encoding="ascii")
    copied_sha = _sha256(target_installer)
    result["ok"] = copied_sha == actual_sha
    result["published"] = False
    if copied_sha != actual_sha:
        result["errors"] = ["copied_sha_mismatch"]
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--release-repo", default=str(DEFAULT_RELEASE_REPO))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    result = sync_asset(release_repo=Path(args.release_repo), dry_run=args.dry_run)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
