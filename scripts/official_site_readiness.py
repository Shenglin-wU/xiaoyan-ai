"""Check whether the public website exposes desktop-required compatibility APIs.

This script is intentionally read-only. It verifies the public Xiaoyan website
without logging in or sending user data, then writes a privacy-safe report for
release operators. It does not replace the physical desktop field tests.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SITE = "https://twfzai.com"
_SHA_RE = re.compile(r"^[a-f0-9]{64}$")
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
_INSTALLER_NAME = "XiaoyanAI-Setup.exe"


def _fetch_json(url: str, *, method: str = "GET", timeout: float = 12.0) -> dict[str, Any]:
    request = urllib.request.Request(url, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(256_000).decode("utf-8", errors="replace")
            status = int(getattr(response, "status", 0) or response.getcode())
        try:
            payload = json.loads(body) if body else {}
        except json.JSONDecodeError:
            payload = {"_non_json": body[:200]}
        return {"ok": 200 <= status < 300, "status": status, "json": payload}
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": int(exc.code), "json": {}}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": None, "error": type(exc).__name__, "json": {}}


def _fetch_text(url: str, *, timeout: float = 12.0) -> dict[str, Any]:
    request = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(256_000).decode("utf-8", errors="replace")
            status = int(getattr(response, "status", 0) or response.getcode())
        return {"ok": 200 <= status < 300, "status": status, "text": body}
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": int(exc.code), "text": ""}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": None, "error": type(exc).__name__, "text": ""}


def _probe_download(
    url: str,
    *,
    timeout: float = 12.0,
    expected_sha256: str = "",
    max_bytes: int = 256 * 1024 * 1024,
) -> dict[str, Any]:
    if not url:
        return {"ok": False, "status": None, "error": "missing_url"}
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        return {"ok": False, "status": None, "error": "non_https_url"}
    if not parsed.path.endswith(_INSTALLER_NAME):
        return {"ok": False, "status": None, "error": "unexpected_filename"}

    request = urllib.request.Request(url, method="HEAD")
    head_ok = False
    length = ""
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 0) or response.getcode())
            length = response.headers.get("Content-Length", "")
        head_ok = 200 <= status < 400
    except Exception:  # noqa: BLE001
        # HEAD is advisory only. Asset hosts reject it (403/405) or simply hang on
        # large binaries — raw.githubusercontent.com times out on HEAD for the
        # 16 MB installer that GET then downloads in about a second. Failing here
        # marked a required release gate as broken while the download was fine, so
        # the authoritative check is the GET below, which also verifies sha256.
        head_ok = False

    request = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 0) or response.getcode())
            content_length = response.headers.get("Content-Length", "") or length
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
                        "content_length": content_length,
                        "error": "download_too_large",
                    }
                digest.update(chunk)
        actual_sha = digest.hexdigest()
        sha_ok = not expected_sha256 or actual_sha == expected_sha256.lower()
        return {
            "ok": bool((head_ok or 200 <= status < 400) and downloaded > 0 and sha_ok),
            "status": status,
            "content_length": content_length,
            "downloaded_bytes": downloaded,
            "sha256": actual_sha,
            "sha256_matches_expected": sha_ok,
        }
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": int(exc.code), "error": "http_error"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": None, "error": type(exc).__name__}


def _expected_release(root: Path = ROOT) -> dict[str, str]:
    try:
        data = json.loads((root / "dist" / "installer-report.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    try:
        packet = json.loads((root / "reports" / "public-release-packet.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        packet = {}
    release = packet.get("release") if isinstance(packet.get("release"), dict) else {}
    version = str(data.get("version") or "")
    # Ask the publisher where the file is, exactly as it does when it writes the
    # manifest.  The packet's URL is a github.com/.../releases/download/vX link and
    # no such GitHub release is ever created, so comparing against it made this
    # required gate permanently red no matter how correct the published site was.
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from sync_web_release_manifest import asset_download_url
        download_url = asset_download_url(version)
    except Exception:  # noqa: BLE001 - fall back to the packet rather than skip the check
        download_url = ""
    return {
        "version": version,
        "sha256": str(data.get("sha256") or "").strip().lower(),
        "download_url": download_url or str(release.get("download_url") or ""),
    }


def _version_check(version_payload: dict[str, Any], expected: dict[str, str]) -> dict[str, Any]:
    payload = version_payload.get("json") if isinstance(version_payload.get("json"), dict) else {}
    version = str(payload.get("version") or "")
    sha = str(payload.get("sha256") or "").strip().lower()
    windows = payload.get("windows") if isinstance(payload.get("windows"), dict) else {}
    win_sha = str(windows.get("sha256") or "").strip().lower()
    ok = bool(version_payload.get("ok") and _VERSION_RE.match(version) and _SHA_RE.match(sha))
    detail = f"status={version_payload.get('status')} version={version or '<missing>'}"
    if win_sha and win_sha != sha:
        ok = False
        detail += " windows_sha_mismatch"
    expected_version = expected.get("version") or ""
    expected_sha = expected.get("sha256") or ""
    if expected_version and version != expected_version:
        ok = False
        detail += f" expected_version={expected_version}"
    if expected_sha and sha != expected_sha:
        ok = False
        detail += f" expected_sha={expected_sha}"
    return {
        "name": "version_api_matches_current_installer",
        "ok": ok,
        "detail": detail,
        "required": True,
        "expected": {key: value for key, value in expected.items() if value},
    }


def _download_url_from_version(version_payload: dict[str, Any]) -> str:
    payload = version_payload.get("json") if isinstance(version_payload.get("json"), dict) else {}
    windows = payload.get("windows") if isinstance(payload.get("windows"), dict) else {}
    for value in (
        windows.get("download_url"),
        windows.get("installer_url"),
        windows.get("url"),
        payload.get("download_url"),
        payload.get("installer_url"),
        payload.get("url"),
    ):
        if value:
            return str(value)
    return ""


def _download_asset_check(version_payload: dict[str, Any]) -> dict[str, Any]:
    url = _download_url_from_version(version_payload)
    payload = version_payload.get("json") if isinstance(version_payload.get("json"), dict) else {}
    expected_sha = str(payload.get("sha256") or "").strip().lower()
    try:
        probe = _probe_download(url, expected_sha256=expected_sha)
    except TypeError:
        # Unit tests and older embedders may monkeypatch the legacy signature.
        probe = _probe_download(url)
    detail = f"status={probe.get('status')} url={'present' if url else '<missing>'}"
    if probe.get("error"):
        detail += f" error={probe['error']}"
    if probe.get("content_length"):
        detail += f" content_length={probe['content_length']}"
    if probe.get("sha256_matches_expected") is False:
        detail += " sha256_mismatch"
    return {
        "name": "version_api_download_asset",
        "ok": bool(probe.get("ok")),
        "detail": detail,
        "required": True,
    }


def _download_url_check(version_payload: dict[str, Any], expected: dict[str, str]) -> dict[str, Any]:
    url = _download_url_from_version(version_payload)
    expected_url = str(expected.get("download_url") or "")
    ok = bool(url)
    detail = f"url={'present' if url else '<missing>'}"
    if expected_url and url != expected_url:
        ok = False
        detail += " expected_download_url_mismatch"
    return {
        "name": "version_api_download_url_matches_current_release",
        "ok": ok,
        "detail": detail,
        "required": True,
        "expected": {"download_url": expected_url} if expected_url else {},
    }


def check_site(site: str = DEFAULT_SITE, *, expected: dict[str, str] | None = None) -> dict[str, Any]:
    base = site.rstrip("/")
    expected = expected if expected is not None else _expected_release(ROOT)
    healthz = _fetch_json(base + "/healthz")
    skills = _fetch_json(base + "/api/skills")
    market_alias = _fetch_json(base + "/api/skills/market")
    version_api = _fetch_json(base + "/api/version")
    skills_page = _fetch_text(base + "/skills")
    problem_options = _fetch_json(base + "/api/desktop/problem-reports", method="OPTIONS")
    storage_status = _fetch_json(base + "/api/admin/storage")
    download_page = _fetch_text(base + "/download")

    checks = [
        {
            "name": "site_health_diagnostics_version",
            "ok": bool(
                healthz.get("ok")
                and isinstance(healthz.get("json"), dict)
                and healthz["json"].get("diagnostics_version") == "site-health-v2"
                and healthz["json"].get("storage_route_version") == "admin-storage-v1"
            ),
            "detail": (
                f"status={healthz.get('status')} "
                f"diagnostics={((healthz.get('json') or {}).get('diagnostics_version') if isinstance(healthz.get('json'), dict) else None)} "
                f"storage_route={((healthz.get('json') or {}).get('storage_route_version') if isinstance(healthz.get('json'), dict) else None)}"
            ),
            "required": True,
            "why": "proves Render is serving the deployment that contains the site diagnostics contract",
        },
        {
            "name": "skills_api",
            "ok": skills["ok"] and isinstance(skills.get("json", {}).get("skills"), list),
            "detail": f"status={skills.get('status')}",
            "required": True,
        },
        {
            "name": "skills_market_alias",
            "ok": market_alias["ok"] and isinstance(market_alias.get("json", {}).get("skills"), list),
            "detail": f"status={market_alias.get('status')}",
            "required": False,
            "why": "compatibility alias for future desktop/mobile clients",
        },
        {
            "name": "skills_page",
            "ok": skills_page["ok"] and "技能市集" in skills_page.get("text", ""),
            "detail": f"status={skills_page.get('status')}",
            "required": True,
        },
        _version_check(version_api, expected),
        _download_url_check(version_api, expected),
        _download_asset_check(version_api),
        {
            "name": "problem_report_endpoint",
            "ok": problem_options.get("status") in {200, 204, 400, 401, 403, 405},
            "detail": f"status={problem_options.get('status')}",
            "required": True,
        },
        {
            "name": "admin_storage_diagnostics_endpoint",
            "ok": storage_status.get("status") in {200, 401, 403},
            "detail": f"status={storage_status.get('status')}",
            "required": True,
            "why": "proves the deployed website includes the persistent database diagnostics route",
        },
        {
            "name": "download_page",
            "ok": download_page["ok"] and "XiaoyanAI-Setup.exe" in download_page.get("text", ""),
            "detail": f"status={download_page.get('status')}",
            "required": True,
        },
    ]
    required_ok = all(row["ok"] for row in checks if row.get("required"))
    return {
        "schema_version": 1,
        "site": base,
        "ok": required_ok,
        "required_ok": required_ok,
        "compatibility_warnings": [
            row for row in checks if not row["ok"] and not row.get("required")
        ],
        "checks": checks,
        "privacy": "public_endpoints_only_no_login_no_tokens_no_user_data",
    }


def write_report(result: dict[str, Any], output: Path) -> Path:
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return output


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--site", default=DEFAULT_SITE)
    parser.add_argument("--output", default="reports/official-site-readiness.json")
    parser.add_argument("--no-local-version-check", action="store_true",
                        help="Only validate /api/version shape; do not compare local installer-report version/SHA.")
    args = parser.parse_args()
    expected = {} if args.no_local_version_check else _expected_release(ROOT)
    result = check_site(args.site, expected=expected)
    path = write_report(result, Path(args.output))
    print(json.dumps({**result, "report": str(path)}, ensure_ascii=False, indent=2))
    return 0 if result["required_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
