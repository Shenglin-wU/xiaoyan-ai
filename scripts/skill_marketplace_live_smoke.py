"""Read-only and opt-in live smoke checks for the Xiaoyan skill marketplace.

Default mode is safe: it only reads public endpoints and writes a report.
Publishing a test skill is explicit because it creates a public marketplace row.
"""

from __future__ import annotations

import argparse
import hashlib
import http.cookiejar
import io
import json
import os
import subprocess
import sys
import time
import tempfile
import urllib.error
import urllib.request
import uuid
import zipfile
import re
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
REPORT_PATH = ROOT / "reports" / "skill-marketplace-live-smoke.json"
DEFAULT_SITE = "https://twfzai.com"
_LOCAL_SKILL_ID_RE = re.compile(r"^[a-z][a-z0-9_\-]{2,63}$")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _request_json(url: str, *, method: str = "GET", token: str = "",
                  data: dict[str, Any] | None = None, timeout: float = 20.0) -> dict[str, Any]:
    body = None
    headers = {"User-Agent": "xiaoyan-skill-marketplace-smoke/1.0"}
    if data is not None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw) if raw else {}
            except ValueError:
                payload = {}
            return {"ok": 200 <= int(response.status) < 300, "status": int(response.status), "json": payload}
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", errors="replace")
            payload = json.loads(raw) if raw else {}
        except Exception:
            payload = {}
        return {"ok": False, "status": int(exc.code), "json": payload}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": 0, "error": type(exc).__name__, "json": {}}


def _request_bytes(url: str, *, timeout: float = 20.0) -> dict[str, Any]:
    request = urllib.request.Request(url, method="GET", headers={
        "User-Agent": "xiaoyan-skill-marketplace-smoke/1.0",
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return {
                "ok": 200 <= int(response.status) < 300,
                "status": int(response.status),
                "bytes": response.read(),
                "content_type": response.headers.get("Content-Type", ""),
            }
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": int(exc.code), "bytes": b"", "content_type": ""}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": 0, "error": type(exc).__name__, "bytes": b"", "content_type": ""}


def _desktop_token() -> str:
    """Read the desktop orb token when the operator opts into token-based smoke."""
    try:
        from app.orb import auth as orb_auth
        return str(orb_auth.stored_token() or "")
    except Exception:  # noqa: BLE001
        return ""


def _check_zip(blob: bytes, *, expected_skill_id: str, author_email: str = "") -> dict[str, Any]:
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            names = archive.namelist()
            blobs = {name: archive.read(name) for name in names}
            joined = b"".join(blobs.values())
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": f"bad_zip:{type(exc).__name__}"}
    has_manifest = any(name.endswith("/skill.json") for name in names)
    has_skill_md = any(name.endswith("/SKILL.md") for name in names)
    manifest_id = ""
    if has_manifest:
        manifest_name = next(name for name in names if name.endswith("/skill.json"))
        try:
            manifest = json.loads(blobs[manifest_name].decode("utf-8", errors="replace"))
            if isinstance(manifest, dict):
                manifest_id = str(manifest.get("id") or "")
        except Exception:  # noqa: BLE001
            manifest_id = ""
    expected_is_local_id = bool(_LOCAL_SKILL_ID_RE.match(str(expected_skill_id or "")))
    id_present = bool(expected_skill_id) and expected_skill_id.encode("utf-8") in joined
    manifest_id_valid = bool(_LOCAL_SKILL_ID_RE.match(manifest_id))
    id_ok = id_present if expected_is_local_id else manifest_id_valid
    leaked_author = bool(author_email and author_email.encode("utf-8") in joined)
    return {
        "ok": has_manifest and has_skill_md and id_ok and not leaked_author,
        "has_manifest": has_manifest,
        "has_skill_md": has_skill_md,
        "id_present": id_present,
        "expected_is_local_id": expected_is_local_id,
        "manifest_id": manifest_id,
        "manifest_id_valid": manifest_id_valid,
        "author_email_leaked": leaked_author,
        "file_count": len(names),
    }


def _check_installable_zip(blob: bytes) -> dict[str, Any]:
    """Verify the downloaded marketplace zip installs through the desktop importer.

    This uses a temporary XIAOYAN_DATA_ROOT so the smoke test never mutates the
    operator's real installed skills.
    """
    if not blob:
        return {"ok": False, "reason": "empty_zip"}
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        zip_path = tmp_path / "skill.zip"
        zip_path.write_bytes(blob)
        code = (
            "from pathlib import Path\n"
            "from app.skills import store\n"
            "data=Path(r'" + str(zip_path).replace("\\", "\\\\") + "').read_bytes()\n"
            "res=store.install_from_zip_bytes(data, owner_confirmed=True, source_name='market-smoke.zip')\n"
            "import json\n"
            # Subprocess stdout can inherit CP950 on Traditional Chinese
            # Windows. Keep the machine-readable frame ASCII-only so the
            # parent can decode it as UTF-8 without corrupting JSON.
            "print(json.dumps(res, ensure_ascii=True))\n"
            "raise SystemExit(0 if res.get('ok') else 2)\n"
        )
        env = {**os.environ, "XIAOYAN_DATA_ROOT": str(tmp_path / "data")}
        run = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        payload = _last_json_object(run.stdout or "")
        return {
            "ok": run.returncode == 0 and bool(payload.get("ok")),
            "returncode": run.returncode,
            "reason": payload.get("reason") or (run.stderr[-160:] if run.stderr else ""),
            "installed_id": ((payload.get("installed") or {}).get("id") if isinstance(payload, dict) else None),
        }


def _last_json_object(output: str) -> dict[str, Any]:
    """Return the last JSON object even when shutdown logs follow it."""
    for line in reversed(output.splitlines()):
        try:
            payload = json.loads(line)
        except (TypeError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict):
            return payload
    return {}


def _verify_public_skill_download(base: str, first: dict[str, Any]) -> dict[str, Any]:
    sid = first.get("id")
    detail = _request_json(base + f"/api/skills/{sid}") if sid else {"ok": False, "status": 0, "json": {}}
    download = _request_bytes(base + f"/api/skills/{sid}/download") if sid else {"ok": False, "status": 0}
    zip_check = {"ok": False, "reason": "download_failed"}
    install_check = {"ok": False, "reason": "download_failed"}
    if download.get("ok"):
        skill = (detail.get("json") or {}).get("skill") or {}
        expected_skill_id = str(
            skill.get("skill_id")
            or skill.get("id")
            or first.get("skill_id")
            or first.get("id")
            or ""
        )
        zip_check = _check_zip(download.get("bytes", b""), expected_skill_id=expected_skill_id)
        install_check = _check_installable_zip(download.get("bytes", b""))
    return {
        "skill_id": first.get("skill_id") or first.get("id"),
        "row_id": sid,
        "detail": {
            "ok": detail["ok"] and bool((detail.get("json") or {}).get("ok")),
            "status": detail.get("status"),
        },
        "download": {
            "ok": bool(download.get("ok")) and str(download.get("content_type", "")).startswith("application/zip"),
            "status": download.get("status"),
        },
        "zip_content": zip_check,
        "zip_installable": install_check,
        "ok": bool(
            detail["ok"]
            and (detail.get("json") or {}).get("ok")
            and download.get("ok")
            and str(download.get("content_type", "")).startswith("application/zip")
            and zip_check.get("ok")
            and install_check.get("ok")
        ),
    }


def _skill_id_hash(value: Any) -> str:
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()[:16]


def _public_skill_reason(row: dict[str, Any]) -> str:
    if not (row.get("detail") or {}).get("ok"):
        return "detail_unavailable"
    if not (row.get("download") or {}).get("ok"):
        return "download_failed"
    if not (row.get("zip_content") or {}).get("ok"):
        return str((row.get("zip_content") or {}).get("reason") or "zip_contract_invalid")
    if not (row.get("zip_installable") or {}).get("ok"):
        return str((row.get("zip_installable") or {}).get("reason") or "desktop_install_failed")
    return "verified"


def check_read_only(site: str) -> dict[str, Any]:
    base = site.rstrip("/")
    skills = _request_json(base + "/api/skills")
    market = _request_json(base + "/api/skills/market")
    checks = [
        {
            "name": "skills_api",
            "ok": skills["ok"] and bool((skills.get("json") or {}).get("ok")),
            "status": skills.get("status"),
        },
        {
            "name": "skills_market_alias",
            "ok": market["ok"] and bool((market.get("json") or {}).get("ok")),
            "status": market.get("status"),
        },
    ]
    listed = (skills.get("json") or {}).get("skills") or []
    if listed:
        candidates = [
            _verify_public_skill_download(base, first)
            for first in listed[:10]
            if isinstance(first, dict)
        ]
        verified = next((row for row in candidates if row.get("ok") is True), candidates[0] if candidates else {})
        installable_count = sum(1 for row in candidates if row.get("ok") is True)
        failed_rows = [row for row in candidates if row.get("ok") is not True]
        checks.extend([
            {
                "name": "public_skill_detail",
                "ok": bool((verified.get("detail") or {}).get("ok")),
                "status": (verified.get("detail") or {}).get("status"),
            },
            {
                "name": "public_skill_download_zip",
                "ok": bool((verified.get("download") or {}).get("ok")),
                "status": (verified.get("download") or {}).get("status"),
            },
            {
                "name": "public_skill_zip_content",
                "ok": bool((verified.get("zip_content") or {}).get("ok")),
                "detail": verified.get("zip_content") or {},
            },
            {
                "name": "public_skill_zip_installable",
                "ok": bool((verified.get("zip_installable") or {}).get("ok")),
                "detail": verified.get("zip_installable") or {},
            },
            {
                "name": "public_skill_scan",
                "ok": bool(candidates) and not failed_rows,
                "checked": len(candidates),
                "installable": installable_count,
                "failures": [
                    {
                        "skill_id_hash": _skill_id_hash(row.get("skill_id") or row.get("row_id")),
                        "reason": _public_skill_reason(row),
                    }
                    for row in failed_rows
                ],
            },
        ])
    else:
        checks.append({
            "name": "public_skill_download_zip",
            "ok": None,
            "status": None,
            "skipped": True,
            "reason": "marketplace_empty",
        })
    scan = next((row for row in checks if row.get("name") == "public_skill_scan"), {})
    visible_count = len(listed)
    installable_count = int(scan.get("installable") or 0)
    failed_count = max(0, visible_count - installable_count)
    download_install_verified = bool(visible_count and failed_count == 0)
    return {
        "mode": "read_only",
        "ok": all(row["ok"] is True or row.get("skipped") for row in checks),
        "api_ok": all(
            row["ok"] is True
            for row in checks
            if row.get("name") in ("skills_api", "skills_market_alias")
        ),
        "download_install_verified": download_install_verified,
        "skill_count": len(listed),
        "visible_public_skill_count": visible_count,
        "installable_public_skill_count": installable_count,
        "failed_public_skill_count": failed_count,
        "checks": checks,
        "privacy": "public_endpoints_only_no_login_no_tokens_no_user_data",
    }


def publish_test_skill(site: str, *, email: str = "", password: str = "", token: str = "") -> dict[str, Any]:
    base = site.rstrip("/")
    device_id = "live-smoke-" + uuid.uuid4().hex[:12]
    auth = {"ok": False, "status": 0, "json": {}, "skipped": bool(token)}
    token_from_auth = ""
    if not token:
        auth = _request_json(base + "/api/desktop/auth", method="POST", data={
            "email": email,
            "password": password,
            "device_id": device_id,
            "device_name": "Skill Marketplace Live Smoke",
        })
        token = str((auth.get("json") or {}).get("token") or "")
        token_from_auth = token
    me = {"ok": False, "status": 0, "json": {}, "skipped": not bool(token)}
    if token:
        me = _request_json(base + "/api/desktop/me", token=token)
    skill_id = "live_smoke_" + uuid.uuid4().hex[:10]
    publish = {"ok": False, "status": 0, "json": {}}
    public_list = {"ok": False, "status": 0, "json": {}}
    detail = {"ok": False, "status": 0, "json": {}}
    zip_check = {"ok": False, "reason": "not_run"}
    install_check = {"ok": False, "reason": "not_run"}
    if token and me.get("ok") and (me.get("json") or {}).get("ok"):
        publish = _request_json(base + "/api/skills", method="POST", token=token, data={
            "skill_id": skill_id,
            "name": "Xiaoyan live smoke skill",
            "description": "Temporary public live smoke skill for release verification.",
            "skill_json": json.dumps({
                "id": skill_id,
                "name": "Xiaoyan live smoke skill",
                "description": "Temporary public live smoke skill for release verification.",
            }),
            "skill_md": "# Xiaoyan live smoke skill\n\nThis public row verifies marketplace upload/download.",
        })
        row_id = (publish.get("json") or {}).get("id")
        if row_id:
            public_list = _request_json(base + "/api/skills")
            detail = _request_json(base + f"/api/skills/{row_id}")
            downloaded = _request_bytes(base + f"/api/skills/{row_id}/download")
            if downloaded.get("ok"):
                zip_check = _check_zip(downloaded.get("bytes", b""), expected_skill_id=skill_id, author_email=email)
                install_check = _check_installable_zip(downloaded.get("bytes", b""))
            else:
                install_check = {"ok": False, "reason": "download_failed"}
    checks = [
        {"name": "desktop_auth", "ok": bool((auth.get("ok") or auth.get("skipped")) and token), "status": auth.get("status")},
        {
            "name": "desktop_token_valid",
            "ok": bool(me.get("ok") and (me.get("json") or {}).get("ok")),
            "status": me.get("status"),
        },
        {"name": "publish_skill", "ok": bool(publish.get("ok") and (publish.get("json") or {}).get("ok")), "status": publish.get("status")},
        {
            "name": "public_skill_listed",
            "ok": bool(
                public_list.get("ok")
                and any(
                    str(row.get("id")) == str((publish.get("json") or {}).get("id"))
                    or str(row.get("skill_id")) == skill_id
                    for row in ((public_list.get("json") or {}).get("skills") or [])
                    if isinstance(row, dict)
                )
            ),
            "status": public_list.get("status"),
        },
        {"name": "skill_detail", "ok": bool(detail.get("ok") and (detail.get("json") or {}).get("ok")), "status": detail.get("status")},
        {"name": "download_zip_content", "ok": bool(zip_check.get("ok")), "detail": zip_check},
        {"name": "download_zip_installable", "ok": bool(install_check.get("ok")), "detail": install_check},
    ]
    return {
        "mode": "publish_test_skill",
        "ok": all(row["ok"] for row in checks),
        "cross_user_verified": all(row["ok"] for row in checks),
        "skill_id": skill_id,
        "row_id": (publish.get("json") or {}).get("id"),
        "_cleanup_token": token_from_auth,
        "checks": checks,
        "cleanup": "author_token_can_hide_this_test_skill_when_cleanup_is_requested",
        "privacy": "does_not_store_password_or_token_in_report",
    }


def create_temp_author(site: str) -> dict[str, Any]:
    """Create a disposable marketplace author account for live smoke.

    This is only called after the operator explicitly opts into publishing a
    public test skill.  The generated password and email are never written to the
    final report; only status and a reason code are returned.
    """
    base = site.rstrip("/")
    suffix = uuid.uuid4().hex[:12]
    # Use a documentation-only domain that passes stricter email validators if
    # the website later moves beyond the current "contains @" check.
    email = f"xiaoyan-smoke-{suffix}@example.com"
    password = "xySmoke-" + uuid.uuid4().hex + "-A1"
    registered = _request_json(base + "/api/register", method="POST", data={
        "email": email,
        "password": password,
        "name": "Xiaoyan Smoke Author",
    })
    return {
        "ok": bool(registered.get("ok") and (registered.get("json") or {}).get("ok")),
        "status": registered.get("status"),
        "email": email,
        "password": password,
        "privacy": "credentials_generated_in_memory_only_not_written_to_report",
    }


def _opener_json(opener: urllib.request.OpenerDirector, url: str, *, method: str = "GET",
                 data: dict[str, Any] | None = None, csrf: str = "",
                 timeout: float = 20.0) -> dict[str, Any]:
    body = None
    headers = {"User-Agent": "xiaoyan-skill-marketplace-smoke/1.0"}
    if data is not None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if csrf:
        headers["X-CSRF-Token"] = csrf
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw) if raw else {}
            except ValueError:
                payload = {}
            return {"ok": 200 <= int(response.status) < 300, "status": int(response.status), "json": payload}
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", errors="replace")
            payload = json.loads(raw) if raw else {}
        except Exception:
            payload = {}
        return {"ok": False, "status": int(exc.code), "json": payload}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": 0, "error": type(exc).__name__, "json": {}}


def hide_published_test_skill(site: str, *, skill_id: int | str, admin_email: str = "",
                              admin_password: str = "", admin_2fa_code: str = "") -> dict[str, Any]:
    """Hide a public test skill after live smoke verification, when admin auth is provided.

    Credentials and CSRF tokens are intentionally never returned in the report.
    """
    if not skill_id:
        return {"ok": False, "skipped": True, "reason": "missing_skill_id"}
    email = admin_email or os.environ.get("XIAOYAN_E2E_ADMIN_EMAIL", "")
    password = admin_password or os.environ.get("XIAOYAN_E2E_ADMIN_PASSWORD", "")
    code = admin_2fa_code or os.environ.get("XIAOYAN_E2E_ADMIN_2FA_CODE", "")
    if not email or not password:
        return {"ok": False, "skipped": True, "reason": "missing_admin_credentials",
                "privacy": "no_admin_credentials_in_report"}

    base = site.rstrip("/")
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    login = _opener_json(opener, base + "/api/login", method="POST", data={
        "email": email,
        "password": password,
    })
    login_json = login.get("json") or {}
    if login_json.get("requires_2fa"):
        if not code:
            return {"ok": False, "skipped": True, "reason": "admin_2fa_required",
                    "status": login.get("status"), "privacy": "no_admin_credentials_in_report"}
        csrf = (_opener_json(opener, base + "/api/csrf").get("json") or {}).get("csrf_token") or ""
        login = _opener_json(opener, base + "/api/login/2fa", method="POST",
                             data={"code": code}, csrf=csrf)
        login_json = login.get("json") or {}
    if not (login.get("ok") and login_json.get("ok")):
        return {"ok": False, "skipped": True, "reason": "admin_login_failed",
                "status": login.get("status"), "privacy": "no_admin_credentials_in_report"}

    csrf = (_opener_json(opener, base + "/api/csrf").get("json") or {}).get("csrf_token") or ""
    hidden = _opener_json(opener, f"{base}/api/admin/skills/{skill_id}/hide",
                          method="POST", data={"hidden": True}, csrf=csrf)
    return {
        "ok": bool(hidden.get("ok") and (hidden.get("json") or {}).get("ok")),
        "status": hidden.get("status"),
        "reason": "hidden" if hidden.get("ok") else "hide_failed",
        "privacy": "no_admin_credentials_in_report",
    }


def hide_published_test_skill_with_author_token(site: str, *, row_id: int | str,
                                                token: str = "") -> dict[str, Any]:
    """Hide the smoke skill through the author's desktop token.

    This is the preferred cleanup path because it exercises the same desktop auth
    model as skill publishing and avoids requiring admin credentials.
    """
    if not row_id:
        return {"ok": False, "skipped": True, "reason": "missing_row_id"}
    if not token:
        return {"ok": False, "skipped": True, "reason": "missing_author_token",
                "privacy": "no_author_token_in_report"}
    hidden = _request_json(site.rstrip("/") + f"/api/skills/{row_id}/hide",
                           method="POST", token=token)
    return {
        "ok": bool(hidden.get("ok") and (hidden.get("json") or {}).get("ok")),
        "status": hidden.get("status"),
        "reason": "hidden" if hidden.get("ok") else "hide_failed",
        "privacy": "no_author_token_in_report",
    }


def desktop_token_status(site: str, *, token: str = "", use_desktop_token: bool = False) -> dict[str, Any]:
    """Return a privacy-safe desktop token diagnostic for marketplace publishing.

    No token, email, user payload, or device id is written.  The status is enough
    to distinguish "not logged in" from "stored token expired" and from a
    website auth endpoint problem.
    """
    if use_desktop_token and not token:
        token = _desktop_token()
    present = bool(token)
    status = {
        "use_desktop_token": bool(use_desktop_token),
        "present": present,
        "valid": False,
        "status": None,
        "reason": "not_requested" if not use_desktop_token else "missing",
        "privacy": "no_token_no_email_no_user_payload",
    }
    if not present:
        return status
    me = _request_json(site.rstrip("/") + "/api/desktop/me", token=token)
    valid = bool(me.get("ok") and (me.get("json") or {}).get("ok"))
    status.update({
        "valid": valid,
        "status": me.get("status"),
        "reason": "ok" if valid else "invalid_or_expired",
    })
    return status


def local_upload_queue_status() -> dict[str, Any]:
    """Read privacy-safe desktop skill upload queue status.

    This proves whether user-taught skills are waiting to upload without
    exposing token, email, path, URL parameters, or skill content.
    """
    try:
        from app.agent import skill_share

        status = skill_share.queued_upload_status()
        return {
            "ok": bool(status.get("ok")),
            "queued": int(status.get("queued") or 0),
            "reasons": list(status.get("reasons") or [])[:10],
            "privacy": status.get("privacy") or "counts_and_reason_codes_only_no_token_no_skill_content",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "queued": None,
            "reasons": [type(exc).__name__],
            "privacy": "counts_and_reason_codes_only_no_token_no_skill_content",
        }


def _token_next_actions(status: dict[str, Any]) -> list[str]:
    if not status.get("use_desktop_token"):
        return []
    if status.get("valid") is True:
        return []
    if status.get("reason") == "missing":
        return [
            "Log in from the Xiaoyan desktop orb on this machine.",
            "Rerun: python scripts/skill_marketplace_live_smoke.py --publish-test-skill --i-understand-this-publishes-test-skill --use-desktop-token",
        ]
    if status.get("reason") == "invalid_or_expired":
        return [
            "Log out and log in again from the Xiaoyan desktop orb to refresh the desktop token.",
            "Rerun: python scripts/skill_marketplace_live_smoke.py --publish-test-skill --i-understand-this-publishes-test-skill --use-desktop-token",
        ]
    return []


def _marketplace_evidence(report: dict[str, Any]) -> dict[str, Any]:
    read_only = report.get("read_only") if isinstance(report.get("read_only"), dict) else {}
    publish = report.get("publish_test_skill") if isinstance(report.get("publish_test_skill"), dict) else {}
    read_only_verified = bool(read_only.get("download_install_verified"))
    publish_verified = bool(publish.get("cross_user_verified"))
    cleanup = report.get("cleanup_published_test_skill") if isinstance(
        report.get("cleanup_published_test_skill"), dict) else {}
    publish_requested = not bool(publish.get("skipped"))
    cleanup_verified = bool(cleanup.get("ok")) if publish_requested else True
    visible_count = int(read_only.get("visible_public_skill_count") or read_only.get("skill_count") or 0)
    installable_count = int(read_only.get("installable_public_skill_count") or 0)
    failed_count = int(read_only.get("failed_public_skill_count") or max(0, visible_count - installable_count))
    latest_verified_skill: dict[str, Any] = {}
    if publish_verified:
        latest_verified_skill = {
            "source": "publish_test_skill",
            "skill_id_hash": _skill_id_hash(publish.get("skill_id") or publish.get("row_id")),
        }
    elif read_only_verified:
        latest_verified_skill = {
            "source": "read_only_public_marketplace",
            "skill_id": None,
            "row_id": None,
        }
    return {
        "public_list_skill_count": visible_count,
        "visible_public_skill_count": visible_count,
        "installable_public_skill_count": installable_count,
        "failed_public_skill_count": failed_count,
        "read_only_download_install_verified": read_only_verified,
        "publish_test_skill_verified": publish_verified,
        "cleanup_verified": cleanup_verified,
        "verified_public_skill_count": 1 if (read_only_verified or publish_verified) else 0,
        "latest_verified_skill": latest_verified_skill,
        "cross_user_learning_verified": bool(
            read_only_verified and failed_count == 0 and (not publish_requested or publish_verified)
            and cleanup_verified
        ),
        "note": (
            "public list can be empty when no persistent public skills are visible; "
            "publish_test_skill_verified proves upload, listing, download, and local install."
        ),
        "privacy": "counts_ids_and_reason_codes_only_no_tokens_no_passwords_no_skill_private_content",
    }


def build_report(args: argparse.Namespace) -> dict[str, Any]:
    from app.runtime import quality_session

    site = args.site.rstrip("/")
    desktop_token = ""
    if args.use_desktop_token:
        desktop_token = os.environ.get("XIAOYAN_E2E_AUTHOR_TOKEN", "") or _desktop_token()
    report = {
        "schema_version": 1,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        **quality_session.event_identity(create=True),
        "site": site,
        "read_only": check_read_only(site),
        "desktop_token_status": desktop_token_status(
            site, token=desktop_token, use_desktop_token=args.use_desktop_token,
        ),
        "local_upload_queue": local_upload_queue_status(),
    }
    report["desktop_token_next_actions"] = _token_next_actions(report["desktop_token_status"])
    report["publish_test_skill"] = {"skipped": True, "reason": "not_requested"}
    report["temp_author"] = {"skipped": True, "reason": "not_requested"}
    report["cleanup_published_test_skill"] = {"skipped": True, "reason": "not_requested"}
    if args.publish_test_skill:
        email = args.author_email or os.environ.get("XIAOYAN_E2E_AUTHOR_EMAIL", "")
        password = args.author_password or os.environ.get("XIAOYAN_E2E_AUTHOR_PASSWORD", "")
        token = desktop_token or os.environ.get("XIAOYAN_E2E_AUTHOR_TOKEN", "")
        if not args.i_understand_this_publishes_test_skill:
            report["publish_test_skill"] = {"ok": False, "skipped": True, "reason": "missing_explicit_publish_confirmation"}
        elif args.create_temp_author and token:
            report["publish_test_skill"] = {
                "ok": False,
                "skipped": True,
                "reason": "create_temp_author_conflicts_with_token",
            }
        elif args.create_temp_author:
            created = create_temp_author(site)
            report["temp_author"] = {
                "ok": bool(created.get("ok")),
                "status": created.get("status"),
                "privacy": created.get("privacy"),
            }
            if not created.get("ok"):
                report["publish_test_skill"] = {
                    "ok": False,
                    "skipped": True,
                    "reason": "temp_author_create_failed",
                    "status": created.get("status"),
                }
            else:
                report["publish_test_skill"] = publish_test_skill(
                    site,
                    email=str(created.get("email") or ""),
                    password=str(created.get("password") or ""),
                )
        elif not token and (not email or not password):
            report["publish_test_skill"] = {
                "ok": False,
                "skipped": True,
                "reason": "missing_author_credentials_or_valid_desktop_token",
            }
        else:
            report["publish_test_skill"] = publish_test_skill(site, email=email, password=password, token=token)
    if args.cleanup_published_test_skill:
        publish_data = report.get("publish_test_skill") or {}
        row_id = publish_data.get("row_id")
        author_cleanup_token = str(publish_data.get("_cleanup_token") or desktop_token or "")
        if not row_id:
            report["cleanup_published_test_skill"] = {
                "ok": False,
                "skipped": True,
                "reason": "no_published_skill_to_cleanup",
            }
        elif author_cleanup_token:
            report["cleanup_published_test_skill"] = hide_published_test_skill_with_author_token(
                site,
                row_id=row_id,
                token=author_cleanup_token,
            )
        else:
            report["cleanup_published_test_skill"] = hide_published_test_skill(
                site,
                skill_id=row_id,
                admin_email=args.cleanup_admin_email,
                admin_password=args.cleanup_admin_password,
                admin_2fa_code=args.cleanup_admin_2fa_code,
            )
    if isinstance(report.get("publish_test_skill"), dict):
        report["publish_test_skill"].pop("_cleanup_token", None)
    publish_result = report["publish_test_skill"]
    publish_ok = (
        (publish_result.get("skipped") is True and publish_result.get("reason") == "not_requested")
        or bool(publish_result.get("ok"))
    )
    report["ok"] = bool(report["read_only"].get("ok")) and publish_ok
    report["marketplace_evidence"] = _marketplace_evidence(report)
    if isinstance(report.get("publish_test_skill"), dict):
        published = report["publish_test_skill"]
        if published.get("skill_id") or published.get("row_id"):
            published["skill_id_hash"] = _skill_id_hash(
                published.get("skill_id") or published.get("row_id")
            )
        published.pop("skill_id", None)
        published.pop("row_id", None)
    report["cross_user_verified"] = bool(
        report["marketplace_evidence"].get("cross_user_learning_verified")
    )
    report["privacy"] = "no_passwords_tokens_emails_or_skill_private_content_in_report"
    return report


def write_report(report: dict[str, Any], path: Path = REPORT_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Verify Xiaoyan live skill marketplace readiness.")
    parser.add_argument("--site", default=os.environ.get("XIAOYAN_SITE_URL", DEFAULT_SITE))
    parser.add_argument("--publish-test-skill", action="store_true",
                        help="Opt in to publishing a public temporary test skill.")
    parser.add_argument("--i-understand-this-publishes-test-skill", action="store_true",
                        help="Required with --publish-test-skill.")
    parser.add_argument("--author-email", default="")
    parser.add_argument("--author-password", default="")
    parser.add_argument("--use-desktop-token", action="store_true",
                        help="Use the currently stored desktop orb login token instead of passing a password.")
    parser.add_argument("--create-temp-author", action="store_true",
                        help="Create a disposable website account for this live smoke. Requires explicit publish confirmation.")
    parser.add_argument("--cleanup-published-test-skill", action="store_true",
                        help="After a successful publish smoke, hide the public test skill using admin credentials.")
    parser.add_argument("--cleanup-admin-email", default="")
    parser.add_argument("--cleanup-admin-password", default="")
    parser.add_argument("--cleanup-admin-2fa-code", default="")
    parser.add_argument("--report", default=str(REPORT_PATH))
    parser.add_argument("--no-promote", action="store_true",
                        help="do not publish a passing run as the current release evidence")
    return parser.parse_args(argv)


CURRENT_REPORT_PATH = ROOT / "reports" / "skill-marketplace-live-smoke-current.json"


def promote_current(report: dict[str, Any], *, path: Path = CURRENT_REPORT_PATH) -> str:
    """Publish a passing run as the CURRENT evidence the release gate reads.

    The gate reads skill-marketplace-live-smoke-current.json; this script only ever
    wrote skill-marketplace-live-smoke.json, and nothing carried one to the other.
    So the gate kept scoring a run from 0.1.16 against 0.1.31 and reporting
    release_identity_mismatch - a required gate held down by a file nobody updated,
    not by anything actually wrong with the marketplace.

    Only a passing run from THIS build is promoted: evidence is bound to a release
    version and commit, so promoting a stale or failing run would be manufacturing
    the very thing the identity check exists to catch.
    """
    from app.runtime import quality_session

    if not report.get("ok"):
        return "not_promoted:run_failed"
    window = quality_session.window()
    if not window.get("active"):
        return "not_promoted:no_quality_session"
    for key in ("release_version", "git_commit"):
        if report.get(key) != window.get(key):
            return f"not_promoted:{key}_mismatch"
    write_report(report, path)
    return str(path)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    report = build_report(args)
    path = write_report(report, Path(args.report))
    report["report"] = str(path)
    if not args.no_promote:
        report["promoted_current"] = promote_current(report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
