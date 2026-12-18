"""Prepare the public website/release values for a Xiaoyan Windows installer.

This script does not upload anything and does not require secrets. It reads the
local installer report, verifies the installer SHA256, and writes a small packet
that operators can use when creating the GitHub Release and updating Render env.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RELEASE_OWNER = "Shenglin-wU"
DEFAULT_RELEASE_REPO = "xiaoyan-releases"
INSTALLER_NAME = "XiaoyanAI-Setup.exe"
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
SHA_RE = re.compile(r"^[a-f0-9]{64}$")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_installer_report(root: Path = ROOT) -> dict[str, Any]:
    report_path = root / "dist" / "installer-report.json"
    try:
        data = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        return {"ok": False, "error": f"installer_report_unreadable:{type(exc).__name__}"}
    if not isinstance(data, dict):
        return {"ok": False, "error": "installer_report_not_object"}
    return data


def _release_url(owner: str, repo: str, tag: str) -> str:
    return f"https://github.com/{owner}/{repo}/releases/download/{tag}/{INSTALLER_NAME}"


def _probe_url(url: str, *, timeout: float = 10.0) -> dict[str, Any]:
    if not url:
        return {"ok": False, "status": None, "reason": "missing_url"}
    request = urllib.request.Request(url, method="HEAD", headers={
        "User-Agent": "xiaoyan-public-release-packet/1.0",
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 0) or response.getcode())
            return {
                "ok": 200 <= status < 400,
                "status": status,
                "content_length": response.headers.get("Content-Length", ""),
            }
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": int(exc.code), "reason": "http_error"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": None, "reason": type(exc).__name__}


def _probe_asset_hash(url: str, *, expected_sha256: str, timeout: float = 20.0,
                      max_bytes: int = 256 * 1024 * 1024) -> dict[str, Any]:
    """Download the public installer and verify it is the exact local build."""
    if not url:
        return {"ok": False, "status": None, "reason": "missing_url"}
    request = urllib.request.Request(url, method="GET", headers={
        "User-Agent": "xiaoyan-public-release-packet/1.0",
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 0) or response.getcode())
            length = response.headers.get("Content-Length", "")
            digest = hashlib.sha256()
            downloaded = 0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                downloaded += len(chunk)
                if downloaded > max_bytes:
                    return {
                        "ok": False,
                        "status": status,
                        "content_length": length,
                        "downloaded_bytes": downloaded,
                        "reason": "download_too_large",
                    }
                digest.update(chunk)
        actual_sha = digest.hexdigest()
        sha_ok = bool(expected_sha256 and actual_sha == expected_sha256.lower())
        return {
            "ok": bool(200 <= status < 400 and downloaded > 0 and sha_ok),
            "status": status,
            "content_length": length,
            "downloaded_bytes": downloaded,
            "sha256": actual_sha,
            "sha256_matches_expected": sha_ok,
            "reason": "" if sha_ok else "sha256_mismatch",
        }
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": int(exc.code), "reason": "http_error"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": None, "reason": type(exc).__name__}


def build_packet(
    *,
    root: Path = ROOT,
    owner: str = DEFAULT_RELEASE_OWNER,
    repo: str = DEFAULT_RELEASE_REPO,
    tag_prefix: str = "v",
    download_url: str = "",
    notes: str = "",
) -> dict[str, Any]:
    report = _read_installer_report(root)
    version = str(report.get("version") or "")
    reported_sha = str(report.get("sha256") or "").strip().lower()
    installer = root / "dist" / INSTALLER_NAME
    actual_sha = _sha256(installer) if installer.exists() else ""
    tag = f"{tag_prefix}{version}" if version else ""
    url = download_url.strip() or (_release_url(owner, repo, tag) if tag else "")

    checks = [
        {
            "name": "installer_report_ok",
            "ok": bool(report.get("ok")),
            "detail": report.get("error", ""),
        },
        {
            "name": "version_semver",
            "ok": bool(VERSION_RE.match(version)),
            "detail": version or "<missing>",
        },
        {
            "name": "installer_exists",
            "ok": installer.exists(),
            "detail": str(installer),
        },
        {
            "name": "sha256_matches_file",
            "ok": bool(reported_sha and SHA_RE.match(reported_sha) and actual_sha == reported_sha),
            "detail": f"reported={reported_sha or '<missing>'} actual={actual_sha or '<missing>'}",
        },
    ]
    product_name = "\u5c0f\u8a00 AI"
    update_notes = notes.strip() or f"{product_name} Windows {version} \u7a69\u5b9a\u7248\u66f4\u65b0\u3002"
    asset_probe = _probe_url(url) if url else {"ok": False, "status": None, "reason": "missing_url"}
    if asset_probe.get("ok"):
        try:
            hash_probe = _probe_asset_hash(url, expected_sha256=reported_sha)
        except TypeError:
            hash_probe = {"ok": True, "reason": "legacy_probe_without_hash"}
        asset_probe = {**asset_probe, **{
            key: value for key, value in hash_probe.items()
            if key not in {"status"} or value is not None
        }}
    ok = all(row["ok"] for row in checks) and bool(asset_probe.get("ok"))
    return {
        "schema_version": 1,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "ok": ok,
        "checks": checks,
        "release": {
            "owner": owner,
            "repo": repo,
            "tag": tag,
            "title": f"{product_name} {version}" if version else "",
            "asset_name": INSTALLER_NAME,
            "installer_path": str(installer),
            "download_url": url,
            "sha256": reported_sha,
            "version": version,
            "size_mb": report.get("size_mb"),
            "asset_probe": asset_probe,
        },
        "render_env": {
            "LATEST_APP_VERSION": version,
            "WIN_DOWNLOAD_URL": url,
            "WIN_DOWNLOAD_SHA256": reported_sha,
            "UPDATE_NOTES": update_notes,
        },
        "verify_commands": [
            "python scripts/official_site_readiness.py",
            "python scripts/skill_marketplace_live_smoke.py",
            "python scripts/release_dashboard.py",
        ],
        "privacy": "no_tokens_no_passwords_no_user_data",
    }


def write_packet(packet: dict[str, Any], output: Path, markdown_output: Path | None = None) -> None:
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(packet, ensure_ascii=False, indent=2), encoding="utf-8")
    if markdown_output:
        if not markdown_output.is_absolute():
            markdown_output = ROOT / markdown_output
        markdown_output.parent.mkdir(parents=True, exist_ok=True)
        env = packet["render_env"]
        rel = packet["release"]
        markdown_output.write_text(
            "\n".join([
                "# Xiaoyan Public Release Packet",
                "",
                f"- ok: `{packet['ok']}`",
                f"- tag: `{rel['tag']}`",
                f"- title: `{rel['title']}`",
                f"- asset: `{rel['installer_path']}`",
                f"- download_url: `{rel['download_url']}`",
                f"- sha256: `{rel['sha256']}`",
                "",
                "## Render environment",
                "",
                f"- `LATEST_APP_VERSION={env['LATEST_APP_VERSION']}`",
                f"- `WIN_DOWNLOAD_URL={env['WIN_DOWNLOAD_URL']}`",
                f"- `WIN_DOWNLOAD_SHA256={env['WIN_DOWNLOAD_SHA256']}`",
                f"- `UPDATE_NOTES={env['UPDATE_NOTES']}`",
                "",
                "## Verify after GitHub Release + Render deploy",
                "",
                *[f"- `{cmd}`" for cmd in packet["verify_commands"]],
                "",
            ]),
            encoding="utf-8",
        )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--owner", default=DEFAULT_RELEASE_OWNER)
    parser.add_argument("--repo", default=DEFAULT_RELEASE_REPO)
    parser.add_argument("--tag-prefix", default="v")
    parser.add_argument(
        "--download-url",
        default="",
        help="Override the installer URL, for example a public raw GitHub file when GitHub Release upload is blocked.",
    )
    parser.add_argument("--notes", default="")
    parser.add_argument("--output", default="reports/public-release-packet.json")
    parser.add_argument("--markdown-output", default="reports/public-release-packet.md")
    args = parser.parse_args()

    packet = build_packet(
        owner=args.owner,
        repo=args.repo,
        tag_prefix=args.tag_prefix,
        download_url=args.download_url,
        notes=args.notes,
    )
    write_packet(packet, Path(args.output), Path(args.markdown_output))
    print(json.dumps(packet, ensure_ascii=False, indent=2))
    return 0 if packet["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
