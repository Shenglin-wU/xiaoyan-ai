"""Offline preflight for user-taught skill marketplace sync.

This validates the desktop-side contract without contacting the real website:

1. a user-taught skill can be uploaded with a desktop token,
2. failed uploads can be queued and retried later,
3. marketplace list rows are redacted,
4. another user can download the public ZIP and install it locally.

The report is intentionally privacy-safe. It never writes tokens, emails, local
paths, skill markdown, or skill JSON content.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import tempfile
import urllib.error
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("XIAOYAN_JSON_STDOUT", "1")
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.agent import skill_share  # noqa: E402


class _JsonResponse:
    def __init__(self, payload: dict[str, Any]):
        self._payload = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self) -> bytes:
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class _BytesResponse:
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def _skill_zip(skill_id: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{skill_id}/skill.json", json.dumps({
            "id": skill_id,
            "name": "市場測試技能",
            "description": "download install contract",
            "permissions": [],
        }, ensure_ascii=False))
        zf.writestr(f"{skill_id}/SKILL.md", "# 市場測試技能\n這是離線 preflight 技能。")
    return buf.getvalue()


@contextmanager
def _isolated_runtime(root: Path):
    old_values = {
        "DATA_ROOT": paths.DATA_ROOT,
        "DATABASE_PATH": paths.DATABASE_PATH,
        "RUNTIME_PATH": paths.RUNTIME_PATH,
        "LOGS_PATH": paths.LOGS_PATH,
        "BROWSER_PROFILE_PATH": paths.BROWSER_PROFILE_PATH,
        "OUTPUT_WORKSPACE_PATH": paths.OUTPUT_WORKSPACE_PATH,
        "SKILLS_PATH": paths.SKILLS_PATH,
        "SKILL_DRAFTS_PATH": paths.SKILL_DRAFTS_PATH,
        "ARTIFACTS_PATH": paths.ARTIFACTS_PATH,
        "SCREENSHOTS_PATH": paths.SCREENSHOTS_PATH,
        "UPLOADS_PATH": paths.UPLOADS_PATH,
        "SECRETS_ROOT": paths.SECRETS_ROOT,
    }
    paths.DATA_ROOT = root
    paths.DATABASE_PATH = root / "db" / "xiaoyan.db"
    paths.RUNTIME_PATH = root
    paths.LOGS_PATH = root / "logs"
    paths.BROWSER_PROFILE_PATH = root / "browser_profile"
    paths.OUTPUT_WORKSPACE_PATH = root / "workspace"
    paths.SKILLS_PATH = root / "skills"
    paths.SKILL_DRAFTS_PATH = root / "skill_drafts"
    paths.ARTIFACTS_PATH = root / "artifacts"
    paths.SCREENSHOTS_PATH = paths.ARTIFACTS_PATH / "screenshots"
    paths.UPLOADS_PATH = root / "uploads"
    paths.SECRETS_ROOT = root / "secrets"
    try:
        paths.ensure_dirs()
        yield
    finally:
        for key, value in old_values.items():
            setattr(paths, key, value)


@contextmanager
def _patched_skill_share(urlopen, token: str = "desktop-token"):
    old_urlopen = skill_share.urllib.request.urlopen
    old_token = skill_share._orb_token
    old_site = skill_share._site
    skill_share.urllib.request.urlopen = urlopen
    skill_share._orb_token = lambda: token
    skill_share._site = lambda: "https://example.test"
    try:
        yield
    finally:
        skill_share.urllib.request.urlopen = old_urlopen
        skill_share._orb_token = old_token
        skill_share._site = old_site


def _make_skill(skill_dir: Path) -> None:
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "skill.json").write_text(json.dumps({
        "id": "market_preflight",
        "name": "市場同步測試",
        "description": "preflight",
        "permissions": [],
    }, ensure_ascii=False), encoding="utf-8")
    (skill_dir / "SKILL.md").write_text("# 市場同步測試\n請整理重點。", encoding="utf-8")


def build_report() -> dict[str, Any]:
    tmp_parent = ROOT / "runtime" / "_skill_marketplace_preflight"
    tmp_parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="session-", dir=tmp_parent) as tmp:
        runtime = Path(tmp)
        with _isolated_runtime(runtime):
            skill_dir = runtime / "candidate_skill"
            _make_skill(skill_dir)

            upload_capture: dict[str, Any] = {}

            def upload_urlopen(req, timeout=0):  # noqa: ANN001
                upload_capture["url_ok"] = req.full_url == "https://example.test/api/skills"
                upload_capture["auth_present"] = str(req.get_header("Authorization") or "").startswith("Bearer ")
                body = json.loads(req.data.decode("utf-8"))
                upload_capture["skill_id_ok"] = body.get("skill_id") == "market_preflight"
                upload_capture["has_skill_payload"] = bool(body.get("skill_json")) and bool(body.get("skill_md"))
                return _JsonResponse({"ok": True, "id": 101})

            with _patched_skill_share(upload_urlopen):
                uploaded = skill_share.upload_skill_dir(str(skill_dir))

            skill_share._enqueue_upload(
                str(skill_dir),
                "upload_unreachable:TimeoutError user@example.com Bearer SECRET",
            )
            queued_before = skill_share.queued_upload_status()
            old_upload = skill_share.upload_skill_dir
            old_token = skill_share._orb_token
            try:
                skill_share._orb_token = lambda: "desktop-token"
                skill_share.upload_skill_dir = lambda _path: {"ok": True, "id": 102}
                retried = skill_share.process_upload_queue(limit=5)
            finally:
                skill_share.upload_skill_dir = old_upload
                skill_share._orb_token = old_token

            def market_urlopen(req, timeout=0):  # noqa: ANN001
                url = req.full_url
                if url.endswith("/api/skills"):
                    return _JsonResponse({
                        "ok": True,
                        "skills": [{
                            "id": 101,
                            "skill_id": "market_preflight",
                            "name": "市場同步測試 user@example.com",
                            "description": "Bearer SECRET C:\\Users\\boss\\secret.txt https://x.test?a=1",
                            "skill_json": '{"secret":"do_not_list"}',
                            "skill_md": "# hidden",
                            "downloads": 1,
                        }],
                    })
                if url.endswith("/api/skills/101/download"):
                    return _BytesResponse(_skill_zip("market_preflight_download"))
                raise urllib.error.HTTPError(url, 404, "not found", {}, io.BytesIO(b"{}"))

            with _patched_skill_share(market_urlopen):
                listed = skill_share.market_list(limit=5)
                installed = skill_share.install_from_market(101)

            class _ImmediateThread:
                def __init__(self, target, daemon=False):
                    self.target = target
                    self.daemon = daemon

                def start(self):
                    self.target()

            from app.agent.skills import teach_skill

            old_thread = skill_share.threading.Thread
            old_token = skill_share._orb_token
            try:
                teach_skill._PENDING.pop("market-preflight-teach", None)
                skill_share.threading.Thread = _ImmediateThread
                skill_share._orb_token = lambda: ""
                taught_preview = teach_skill.run(
                    "教你一個技能，叫市集同步，內容是整理客戶問題成三點回覆",
                    "market-preflight-teach",
                ) or {}
                taught_confirm = teach_skill.run("好", "market-preflight-teach") or {}
                # Saving and publishing are two answers now. The first yes only stores the
                # skill locally; this one answers the separate 「上架嗎」 question, and it is
                # the only thing that may reach the marketplace.
                taught_share = teach_skill.run("好", "market-preflight-teach") or {}
                taught_queue = skill_share.queued_upload_status()
            finally:
                skill_share.threading.Thread = old_thread
                skill_share._orb_token = old_token
                teach_skill._PENDING.pop("market-preflight-teach", None)
                teach_skill._PENDING_SHARE.pop("market-preflight-teach", None)

            row_dump = json.dumps((listed.get("skills") or [{}])[0], ensure_ascii=False)
            checks = {
                "upload_ok": bool(uploaded.get("ok")),
                "upload_url_ok": bool(upload_capture.get("url_ok")),
                "upload_auth_present": bool(upload_capture.get("auth_present")),
                "upload_skill_id_ok": bool(upload_capture.get("skill_id_ok")),
                "upload_payload_present": bool(upload_capture.get("has_skill_payload")),
                "queue_records_failed_upload": queued_before.get("queued") == 1,
                "queue_reason_redacted": "user@example.com" not in json.dumps(queued_before, ensure_ascii=False)
                and "SECRET" not in json.dumps(queued_before, ensure_ascii=False),
                "queue_retry_uploads": retried.get("uploaded") == 1 and retried.get("remaining") == 0,
                "market_list_ok": bool(listed.get("ok")),
                "market_list_redacted": all(
                    secret not in row_dump
                    for secret in ("user@example.com", "SECRET", "C:\\Users", "skill_json", "hidden")
                ),
                "market_zip_install_ok": bool(installed.get("ok")),
                "market_zip_source_used": (installed.get("market") or {}).get("source") == "download_zip",
                "installed_skill_id_ok": ((installed.get("installed") or {}).get("id")
                                          == "market_preflight_download"),
                "user_taught_preview_keeps_it_local": (
                    (taught_preview.get("meta") or {}).get("reason") == "skill_teach_preview"
                    and "不會上傳" in str(taught_preview.get("friendly_message") or "")
                    and "技能市集" not in str(taught_preview.get("friendly_message") or "")
                ),
                "user_taught_confirm_installs_and_asks_before_publishing": (
                    (taught_confirm.get("meta") or {}).get("reason") == "skill_learned"
                    and "要不要" in str(taught_confirm.get("friendly_message") or "")
                ),
                # This step runs with no site token on purpose (the queue check below
                # needs that), so the honest outcome here is 「先登入」, not 「已上架」.
                "publishing_needs_its_own_yes": (
                    (taught_share.get("meta") or {}).get("reason")
                    in {"skill_shared", "skill_share_needs_login"}
                ),
                "logged_out_publish_is_not_claimed_as_done": (
                    (taught_share.get("meta") or {}).get("reason") == "skill_share_needs_login"
                    and "登入" in str(taught_share.get("friendly_message") or "")
                    and "放上去了" not in str(taught_share.get("friendly_message") or "")
                ),
                "shared_skill_queued_when_logged_out": (
                    int(taught_queue.get("queued") or 0) >= 1
                    and "not_logged_in" in (taught_queue.get("reasons") or [])
                    and "no_token_no_skill_content" in str(taught_queue.get("privacy") or "")
                ),
            }

    failed = [name for name, ok in checks.items() if not ok]
    return {
        "schema_version": 1,
        "passed": not failed,
        "failed_checks": failed,
        "checks": checks,
        "upload": {
            "ok": uploaded.get("ok"),
            "status": uploaded.get("status"),
            "reason": uploaded.get("reason", ""),
        },
        "queue": {
            "queued_before": queued_before.get("queued"),
            "retry_uploaded": retried.get("uploaded"),
            "retry_remaining": retried.get("remaining"),
            "reasons_redacted": checks["queue_reason_redacted"],
        },
        "market": {
            "list_ok": listed.get("ok"),
            "list_count": len(listed.get("skills") or []),
            "zip_install_ok": installed.get("ok"),
            "install_source": (installed.get("market") or {}).get("source"),
        },
        "user_taught_auto_upload": {
            "preview_reason": (taught_preview.get("meta") or {}).get("reason"),
            "confirm_reason": (taught_confirm.get("meta") or {}).get("reason"),
            "queued_when_logged_out": taught_queue.get("queued"),
            "reasons": taught_queue.get("reasons") or [],
            "privacy": taught_queue.get("privacy"),
        },
        "evidence_kind": "offline_contract_preflight_not_live_website_evidence",
        "privacy": "booleans_counts_status_and_reason_codes_only_no_token_no_email_no_skill_content_no_paths",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="reports/skill-marketplace-preflight.json")
    args = parser.parse_args(argv)
    report = build_report()
    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
