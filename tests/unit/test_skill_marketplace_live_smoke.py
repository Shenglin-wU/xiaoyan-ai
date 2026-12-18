from __future__ import annotations

import io
import importlib.util
import json
import subprocess
import zipfile
from argparse import Namespace
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "skill_marketplace_live_smoke.py"
SPEC = importlib.util.spec_from_file_location("skill_marketplace_live_smoke", SCRIPT)
skill_marketplace_live_smoke = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(skill_marketplace_live_smoke)


def _args(**overrides):
    data = {
        "site": "https://twfzai.com",
        "publish_test_skill": False,
        "i_understand_this_publishes_test_skill": False,
        "author_email": "",
        "author_password": "",
        "use_desktop_token": False,
        "create_temp_author": False,
        "cleanup_published_test_skill": False,
        "cleanup_admin_email": "",
        "cleanup_admin_password": "",
        "cleanup_admin_2fa_code": "",
        "report": "unused.json",
    }
    data.update(overrides)
    return Namespace(**data)


def _zip_blob(skill_id: str, *, leaked_email: str = "") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{skill_id}/skill.json", f'{{"id":"{skill_id}"}}')
        archive.writestr(f"{skill_id}/SKILL.md", "body " + leaked_email)
    return buf.getvalue()


def _zip_blob_with_manifest_id(folder: str, manifest_id: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{folder}/skill.json", f'{{"id":"{manifest_id}"}}')
        archive.writestr(f"{folder}/SKILL.md", "body")
    return buf.getvalue()


def test_read_only_mode_checks_public_marketplace_without_credentials(monkeypatch):
    def fake_json(url: str, **kwargs):
        if url.endswith("/api/skills") or url.endswith("/api/skills/market"):
            return {"ok": True, "status": 200, "json": {"ok": True, "skills": [{"id": 7, "skill_id": "live_smoke_abc"}]}}
        if url.endswith("/api/skills/7"):
            return {"ok": True, "status": 200, "json": {"ok": True, "skill": {"id": 7, "skill_id": "live_smoke_abc"}}}
        raise AssertionError(url)

    def fake_bytes(url: str, **kwargs):
        assert url.endswith("/api/skills/7/download")
        return {
            "ok": True,
            "status": 200,
            "content_type": "application/zip",
            "bytes": _zip_blob("live_smoke_abc"),
        }

    monkeypatch.setattr(skill_marketplace_live_smoke, "_request_json", fake_json)
    monkeypatch.setattr(skill_marketplace_live_smoke, "_request_bytes", fake_bytes)
    monkeypatch.setattr(
        skill_marketplace_live_smoke,
        "_check_installable_zip",
        lambda blob: {"ok": True, "installed_id": "live_smoke_abc"},
    )

    report = skill_marketplace_live_smoke.build_report(_args())

    assert report["ok"] is True
    assert report["cross_user_verified"] is True
    assert report["read_only"]["skill_count"] == 1
    assert report["read_only"]["download_install_verified"] is True
    assert report["marketplace_evidence"]["verified_public_skill_count"] == 1
    assert report["marketplace_evidence"]["read_only_download_install_verified"] is True
    assert any(row["name"] == "public_skill_zip_installable" and row["ok"] is True
               for row in report["read_only"]["checks"])
    assert report["publish_test_skill"]["skipped"] is True
    assert report["privacy"] == "no_passwords_tokens_emails_or_skill_private_content_in_report"


def test_read_only_rejects_market_when_any_visible_skill_is_not_installable(monkeypatch):
    def fake_json(url: str, **kwargs):
        if url.endswith("/api/skills") or url.endswith("/api/skills/market"):
            return {"ok": True, "status": 200, "json": {"ok": True, "skills": [
                {"id": 7, "skill_id": "broken_skill"},
                {"id": 8, "skill_id": "good_skill"},
            ]}}
        if url.endswith("/api/skills/7"):
            return {"ok": True, "status": 200, "json": {"ok": True, "skill": {"id": 7, "skill_id": "broken_skill"}}}
        if url.endswith("/api/skills/8"):
            return {"ok": True, "status": 200, "json": {"ok": True, "skill": {"id": 8, "skill_id": "good_skill"}}}
        raise AssertionError(url)

    def fake_bytes(url: str, **kwargs):
        if url.endswith("/api/skills/7/download"):
            return {"ok": True, "status": 200, "content_type": "application/zip", "bytes": b"not a zip"}
        if url.endswith("/api/skills/8/download"):
            return {
                "ok": True,
                "status": 200,
                "content_type": "application/zip",
                "bytes": _zip_blob("good_skill"),
            }
        raise AssertionError(url)

    def fake_install(blob: bytes):
        return {"ok": blob != b"not a zip", "installed_id": "good_skill"}

    monkeypatch.setattr(skill_marketplace_live_smoke, "_request_json", fake_json)
    monkeypatch.setattr(skill_marketplace_live_smoke, "_request_bytes", fake_bytes)
    monkeypatch.setattr(skill_marketplace_live_smoke, "_check_installable_zip", fake_install)

    report = skill_marketplace_live_smoke.build_report(_args())

    assert report["cross_user_verified"] is False
    scan = next(row for row in report["read_only"]["checks"] if row["name"] == "public_skill_scan")
    assert scan["ok"] is False
    assert scan["checked"] == 2
    assert scan["installable"] == 1
    assert set(scan["failures"][0]) == {"skill_id_hash", "reason"}
    assert report["read_only"]["failed_public_skill_count"] == 1


def test_publish_mode_requires_explicit_confirmation():
    report = skill_marketplace_live_smoke.build_report(_args(
        publish_test_skill=True,
        author_email="author@test.dev",
        author_password="pw123456",
    ))

    assert report["ok"] is False
    assert report["publish_test_skill"]["reason"] == "missing_explicit_publish_confirmation"


def test_publish_mode_can_use_existing_desktop_token(monkeypatch):
    calls: list[tuple[str, str, bool]] = []
    published_skill_id = ""

    def fake_json(url: str, *, method: str = "GET", token: str = "", data=None, **kwargs):
        nonlocal published_skill_id
        calls.append((url, method, bool(token)))
        if (url.endswith("/api/skills") or url.endswith("/api/skills/market")) and method == "GET":
            skills = ([{"id": 9, "skill_id": published_skill_id}]
                      if published_skill_id and url.endswith("/api/skills") else [])
            return {"ok": True, "status": 200, "json": {"ok": True, "skills": skills}}
        if url.endswith("/api/desktop/me"):
            assert token == "stored-token"
            return {"ok": True, "status": 200, "json": {"ok": True, "user": {"email": "author@test.dev"}}}
        if url.endswith("/api/skills") and method == "POST":
            assert token == "stored-token"
            published_skill_id = data.get("skill_id") if data else ""
            return {"ok": True, "status": 200, "json": {"ok": True, "id": 9}}
        if url.endswith("/api/skills/9"):
            return {
                "ok": True,
                "status": 200,
                "json": {"ok": True, "skill": {"id": 9, "skill_id": data.get("skill_id") if data else "live_smoke_abc"}},
            }
        if url.endswith("/api/skills/9/hide") and method == "POST":
            assert token == "stored-token"
            return {"ok": True, "status": 200, "json": {"ok": True}}
        raise AssertionError(url)

    def fake_bytes(url: str, **kwargs):
        assert url.endswith("/api/skills/9/download")
        return {
            "ok": True,
            "status": 200,
            "content_type": "application/zip",
            "bytes": _zip_blob("live_smoke_abc"),
        }

    monkeypatch.setattr(skill_marketplace_live_smoke, "_request_json", fake_json)
    monkeypatch.setattr(skill_marketplace_live_smoke, "_request_bytes", fake_bytes)
    monkeypatch.setattr(skill_marketplace_live_smoke, "_desktop_token", lambda: "stored-token")
    monkeypatch.setattr(skill_marketplace_live_smoke, "_check_zip", lambda blob, expected_skill_id, author_email="": {"ok": True})
    monkeypatch.setattr(
        skill_marketplace_live_smoke,
        "_check_installable_zip",
        lambda blob: {"ok": True, "installed_id": "live_smoke_abc"},
    )

    report = skill_marketplace_live_smoke.build_report(_args(
        publish_test_skill=True,
        i_understand_this_publishes_test_skill=True,
        use_desktop_token=True,
        cleanup_published_test_skill=True,
    ))

    assert report["ok"] is True
    assert report["cross_user_verified"] is False
    assert report["marketplace_evidence"]["public_list_skill_count"] == 0
    assert report["marketplace_evidence"]["publish_test_skill_verified"] is True
    assert report["marketplace_evidence"]["cross_user_learning_verified"] is False
    assert report["marketplace_evidence"]["cleanup_verified"] is True
    assert report["marketplace_evidence"]["verified_public_skill_count"] == 1
    assert report["marketplace_evidence"]["latest_verified_skill"]["source"] == "publish_test_skill"
    assert report["desktop_token_status"]["present"] is True
    assert report["desktop_token_status"]["valid"] is True
    assert report["desktop_token_status"]["privacy"] == "no_token_no_email_no_user_payload"
    assert report["desktop_token_next_actions"] == []
    assert report["publish_test_skill"]["privacy"] == "does_not_store_password_or_token_in_report"
    listed_check = next(row for row in report["publish_test_skill"]["checks"]
                        if row["name"] == "public_skill_listed")
    assert listed_check["ok"] is True
    assert not any(url.endswith("/api/desktop/auth") for url, _, _ in calls)


def test_publish_mode_requires_public_list_visibility(monkeypatch):
    def fake_json(url: str, *, method: str = "GET", token: str = "", data=None, **kwargs):
        if (url.endswith("/api/skills") or url.endswith("/api/skills/market")) and method == "GET":
            return {"ok": True, "status": 200, "json": {"ok": True, "skills": []}}
        if url.endswith("/api/desktop/me"):
            return {"ok": True, "status": 200, "json": {"ok": True}}
        if url.endswith("/api/skills") and method == "POST":
            return {"ok": True, "status": 200, "json": {"ok": True, "id": 9}}
        if url.endswith("/api/skills/9"):
            return {"ok": True, "status": 200, "json": {"ok": True, "skill": {"id": 9, "skill_id": "live_smoke_abc"}}}
        raise AssertionError(url)

    def fake_bytes(url: str, **kwargs):
        return {
            "ok": True,
            "status": 200,
            "content_type": "application/zip",
            "bytes": _zip_blob("live_smoke_abc"),
        }

    monkeypatch.setattr(skill_marketplace_live_smoke, "_request_json", fake_json)
    monkeypatch.setattr(skill_marketplace_live_smoke, "_request_bytes", fake_bytes)
    monkeypatch.setattr(skill_marketplace_live_smoke, "_desktop_token", lambda: "stored-token")
    monkeypatch.setattr(skill_marketplace_live_smoke, "_check_zip", lambda blob, expected_skill_id, author_email="": {"ok": True})
    monkeypatch.setattr(
        skill_marketplace_live_smoke,
        "_check_installable_zip",
        lambda blob: {"ok": True, "installed_id": "live_smoke_abc"},
    )

    report = skill_marketplace_live_smoke.build_report(_args(
        publish_test_skill=True,
        i_understand_this_publishes_test_skill=True,
        use_desktop_token=True,
    ))

    listed_check = next(row for row in report["publish_test_skill"]["checks"]
                        if row["name"] == "public_skill_listed")
    assert report["ok"] is False
    assert report["cross_user_verified"] is False
    assert listed_check["ok"] is False


def test_publish_mode_can_create_temp_author_without_reporting_credentials(monkeypatch):
    calls: list[tuple[str, str, bool, dict | None]] = []
    published_skill_id = ""

    def fake_json(url: str, *, method: str = "GET", token: str = "", data=None, **kwargs):
        nonlocal published_skill_id
        calls.append((url, method, bool(token), data))
        if (url.endswith("/api/skills") or url.endswith("/api/skills/market")) and method == "GET":
            skills = ([{"id": 9, "skill_id": published_skill_id}]
                      if published_skill_id and url.endswith("/api/skills") else [])
            return {"ok": True, "status": 200, "json": {"ok": True, "skills": skills}}
        if url.endswith("/api/register"):
            assert data and str(data.get("email", "")).startswith("xiaoyan-smoke-")
            assert data and data.get("password")
            return {"ok": True, "status": 200, "json": {"ok": True, "user": {"email": data["email"]}}}
        if url.endswith("/api/desktop/auth"):
            assert data and str(data.get("email", "")).startswith("xiaoyan-smoke-")
            assert data and data.get("password")
            return {"ok": True, "status": 200, "json": {"ok": True, "token": "temp-token"}}
        if url.endswith("/api/desktop/me"):
            assert token == "temp-token"
            return {"ok": True, "status": 200, "json": {"ok": True}}
        if url.endswith("/api/skills") and method == "POST":
            assert token == "temp-token"
            published_skill_id = data.get("skill_id") if data else ""
            return {"ok": True, "status": 200, "json": {"ok": True, "id": 9}}
        if url.endswith("/api/skills/9"):
            return {"ok": True, "status": 200, "json": {"ok": True, "skill": {"id": 9, "skill_id": published_skill_id}}}
        raise AssertionError(url)

    def fake_bytes(url: str, **kwargs):
        assert url.endswith("/api/skills/9/download")
        return {
            "ok": True,
            "status": 200,
            "content_type": "application/zip",
            "bytes": _zip_blob(published_skill_id or "live_smoke_abc"),
        }

    monkeypatch.setattr(skill_marketplace_live_smoke, "_request_json", fake_json)
    monkeypatch.setattr(skill_marketplace_live_smoke, "_request_bytes", fake_bytes)
    monkeypatch.setattr(skill_marketplace_live_smoke, "_check_zip", lambda blob, expected_skill_id, author_email="": {"ok": True})
    monkeypatch.setattr(
        skill_marketplace_live_smoke,
        "_check_installable_zip",
        lambda blob: {"ok": True, "installed_id": published_skill_id or "live_smoke_abc"},
    )

    report = skill_marketplace_live_smoke.build_report(_args(
        publish_test_skill=True,
        i_understand_this_publishes_test_skill=True,
        create_temp_author=True,
    ))

    report_text = str(report)
    assert report["ok"] is True
    assert report["cross_user_verified"] is False
    assert report["temp_author"]["ok"] is True
    assert report["temp_author"]["privacy"] == "credentials_generated_in_memory_only_not_written_to_report"
    assert "row_id" not in report["publish_test_skill"]
    assert "skill_id" not in report["publish_test_skill"]
    assert len(report["publish_test_skill"]["skill_id_hash"]) == 16
    assert "_cleanup_token" not in report["publish_test_skill"]
    assert "temp-token" not in report_text
    assert "xySmoke-" not in report_text
    assert "xiaoyan-smoke-" not in report_text
    assert any(url.endswith("/api/register") for url, _, _, _ in calls)
    assert any(url.endswith("/api/desktop/auth") for url, _, _, _ in calls)


def test_temp_author_requires_explicit_publish_confirmation(monkeypatch):
    called = []
    monkeypatch.setattr(skill_marketplace_live_smoke, "create_temp_author",
                        lambda site: called.append(site) or {"ok": True})

    report = skill_marketplace_live_smoke.build_report(_args(
        publish_test_skill=True,
        create_temp_author=True,
    ))

    assert called == []
    assert report["ok"] is False
    assert report["publish_test_skill"]["reason"] == "missing_explicit_publish_confirmation"


def test_temp_author_conflicts_with_token(monkeypatch):
    monkeypatch.setattr(skill_marketplace_live_smoke, "_desktop_token", lambda: "stored-token")
    monkeypatch.setattr(
        skill_marketplace_live_smoke,
        "_request_json",
        lambda url, **kwargs: (
            {"ok": True, "status": 200, "json": {"ok": True}}
            if url.endswith("/api/desktop/me")
            else {"ok": True, "status": 200, "json": {"ok": True, "skills": []}}
        ),
    )

    report = skill_marketplace_live_smoke.build_report(_args(
        publish_test_skill=True,
        i_understand_this_publishes_test_skill=True,
        use_desktop_token=True,
        create_temp_author=True,
    ))

    assert report["ok"] is False
    assert report["publish_test_skill"]["reason"] == "create_temp_author_conflicts_with_token"


def test_cleanup_hides_published_test_skill_with_author_token_without_reporting_secrets(monkeypatch):
    published_skill_id = 77

    def fake_publish(site: str, *, email: str = "", password: str = "", token: str = ""):
        return {
            "ok": True,
            "cross_user_verified": True,
            "skill_id": "live_smoke_test",
            "row_id": published_skill_id,
            "_cleanup_token": "author-cleanup-token",
        }

    cleanup_calls = []

    def fake_hide(site: str, *, row_id, token: str = ""):
        cleanup_calls.append((site, row_id, token))
        return {"ok": True, "status": 200, "reason": "hidden",
                "privacy": "no_author_token_in_report"}

    monkeypatch.setattr(skill_marketplace_live_smoke, "check_read_only",
                        lambda site: {"ok": True, "download_install_verified": False})
    monkeypatch.setattr(skill_marketplace_live_smoke, "publish_test_skill", fake_publish)
    monkeypatch.setattr(skill_marketplace_live_smoke, "hide_published_test_skill_with_author_token", fake_hide)

    report = skill_marketplace_live_smoke.build_report(_args(
        publish_test_skill=True,
        i_understand_this_publishes_test_skill=True,
        author_email="author@example.com",
        author_password="author-password",
        cleanup_published_test_skill=True,
        cleanup_admin_email="admin@example.com",
        cleanup_admin_password="admin-password",
        cleanup_admin_2fa_code="123456",
    ))

    report_text = str(report)
    assert cleanup_calls == [("https://twfzai.com", published_skill_id, "author-cleanup-token")]
    assert report["cleanup_published_test_skill"]["ok"] is True
    assert report["cleanup_published_test_skill"]["reason"] == "hidden"
    assert "_cleanup_token" not in report["publish_test_skill"]
    assert "author-cleanup-token" not in report_text
    assert "admin-password" not in report_text
    assert "author-password" not in report_text
    assert "123456" not in report_text
    assert "admin@example.com" not in report_text
    assert "author@example.com" not in report_text


def test_cleanup_reuses_stored_desktop_token(monkeypatch):
    cleanup_calls = []
    monkeypatch.setattr(skill_marketplace_live_smoke, "_desktop_token", lambda: "stored-token")
    monkeypatch.setattr(skill_marketplace_live_smoke, "check_read_only", lambda site: {
        "ok": True, "download_install_verified": True,
    })
    monkeypatch.setattr(skill_marketplace_live_smoke, "publish_test_skill", lambda *args, **kwargs: {
        "ok": True, "cross_user_verified": True, "row_id": 77, "skill_id": "smoke",
    })
    monkeypatch.setattr(
        skill_marketplace_live_smoke,
        "hide_published_test_skill_with_author_token",
        lambda site, *, row_id, token="": cleanup_calls.append((row_id, token)) or {
            "ok": True, "reason": "hidden",
        },
    )

    report = skill_marketplace_live_smoke.build_report(_args(
        publish_test_skill=True,
        i_understand_this_publishes_test_skill=True,
        use_desktop_token=True,
        cleanup_published_test_skill=True,
    ))

    assert cleanup_calls == [(77, "stored-token")]
    assert report["cleanup_published_test_skill"]["ok"] is True
    assert "stored-token" not in str(report)


def test_cleanup_skips_when_no_skill_was_published(monkeypatch):
    called = []
    monkeypatch.setattr(skill_marketplace_live_smoke, "hide_published_test_skill",
                        lambda *a, **k: called.append((a, k)) or {"ok": True})

    report = skill_marketplace_live_smoke.build_report(_args(
        cleanup_published_test_skill=True,
    ))

    assert called == []
    assert report["cleanup_published_test_skill"]["skipped"] is True
    assert report["cleanup_published_test_skill"]["reason"] == "no_published_skill_to_cleanup"


def test_publish_mode_stops_when_desktop_token_is_invalid(monkeypatch):
    calls: list[str] = []

    def fake_json(url: str, *, method: str = "GET", token: str = "", data=None, **kwargs):
        calls.append(url)
        if (url.endswith("/api/skills") or url.endswith("/api/skills/market")) and method == "GET":
            return {"ok": True, "status": 200, "json": {"ok": True, "skills": []}}
        if url.endswith("/api/desktop/me"):
            return {"ok": False, "status": 401, "json": {"ok": False}}
        if url.endswith("/api/skills") and method == "POST":
            raise AssertionError("must not publish with an invalid desktop token")
        raise AssertionError(url)

    monkeypatch.setattr(skill_marketplace_live_smoke, "_request_json", fake_json)
    monkeypatch.setattr(skill_marketplace_live_smoke, "_desktop_token", lambda: "expired-token")

    report = skill_marketplace_live_smoke.build_report(_args(
        publish_test_skill=True,
        i_understand_this_publishes_test_skill=True,
        use_desktop_token=True,
    ))

    token_check = next(row for row in report["publish_test_skill"]["checks"]
                       if row["name"] == "desktop_token_valid")
    assert report["ok"] is False
    assert report["desktop_token_status"]["present"] is True
    assert report["desktop_token_status"]["valid"] is False
    assert report["desktop_token_status"]["status"] == 401
    assert any("Log out and log in again" in item
               for item in report["desktop_token_next_actions"])
    assert token_check["ok"] is False
    assert token_check["status"] == 401
    assert not any(url.endswith("/api/skills") and url not in {
        "https://twfzai.com/api/skills",
        "https://twfzai.com/api/skills/market",
    } for url in calls)


def test_empty_marketplace_is_api_ok_but_not_cross_user_verified(monkeypatch):
    def fake_json(url: str, **kwargs):
        if url.endswith("/api/skills") or url.endswith("/api/skills/market"):
            return {"ok": True, "status": 200, "json": {"ok": True, "skills": []}}
        raise AssertionError(url)

    monkeypatch.setattr(skill_marketplace_live_smoke, "_request_json", fake_json)

    report = skill_marketplace_live_smoke.build_report(_args())

    assert report["ok"] is True
    assert report["cross_user_verified"] is False
    assert report["read_only"]["api_ok"] is True
    assert report["read_only"]["download_install_verified"] is False
    assert report["read_only"]["checks"][-1]["reason"] == "marketplace_empty"


def test_publish_mode_reports_missing_credentials_or_token(monkeypatch):
    monkeypatch.setattr(skill_marketplace_live_smoke, "_desktop_token", lambda: "")
    monkeypatch.setattr(
        skill_marketplace_live_smoke,
        "_request_json",
        lambda url, **kwargs: {"ok": True, "status": 200, "json": {"ok": True, "skills": []}},
    )

    report = skill_marketplace_live_smoke.build_report(_args(
        publish_test_skill=True,
        i_understand_this_publishes_test_skill=True,
        use_desktop_token=True,
    ))

    assert report["ok"] is False
    assert report["desktop_token_status"]["present"] is False
    assert report["desktop_token_status"]["reason"] == "missing"
    assert any("Log in from the Xiaoyan desktop orb" in item
               for item in report["desktop_token_next_actions"])
    assert report["publish_test_skill"]["reason"] == "missing_author_credentials_or_valid_desktop_token"


def test_read_only_reports_token_not_requested(monkeypatch):
    monkeypatch.setattr(
        skill_marketplace_live_smoke,
        "_request_json",
        lambda url, **kwargs: {"ok": True, "status": 200, "json": {"ok": True, "skills": []}},
    )

    report = skill_marketplace_live_smoke.build_report(_args())

    assert report["desktop_token_status"] == {
        "use_desktop_token": False,
        "present": False,
        "valid": False,
        "status": None,
        "reason": "not_requested",
        "privacy": "no_token_no_email_no_user_payload",
    }
    assert report["desktop_token_next_actions"] == []
    assert report["local_upload_queue"]["privacy"] == "counts_and_reason_codes_only_no_token_no_skill_content"


def test_local_upload_queue_status_is_privacy_safe(monkeypatch):
    class FakeSkillShare:
        @staticmethod
        def queued_upload_status():
            return {
                "ok": True,
                "queued": 2,
                "reasons": ["not_logged_in", "upload_unreachable:TimeoutError"],
                "privacy": "counts_and_reason_codes_only_no_token_no_skill_content",
                "skill_dir": "C:\\Users\\boss\\secret",
            }

    import sys
    from types import SimpleNamespace

    monkeypatch.setitem(sys.modules, "app.agent.skill_share", FakeSkillShare)
    monkeypatch.setitem(sys.modules, "app.agent", SimpleNamespace(skill_share=FakeSkillShare))

    status = skill_marketplace_live_smoke.local_upload_queue_status()

    assert status == {
        "ok": True,
        "queued": 2,
        "reasons": ["not_logged_in", "upload_unreachable:TimeoutError"],
        "privacy": "counts_and_reason_codes_only_no_token_no_skill_content",
    }


def test_zip_check_requires_manifest_skill_md_id_and_no_author_email():
    good = skill_marketplace_live_smoke._check_zip(
        _zip_blob("live_smoke_abc"), expected_skill_id="live_smoke_abc",
        author_email="author@test.dev",
    )
    leaked = skill_marketplace_live_smoke._check_zip(
        _zip_blob("live_smoke_abc", leaked_email="author@test.dev"),
        expected_skill_id="live_smoke_abc", author_email="author@test.dev",
    )

    assert good["ok"] is True
    assert leaked["ok"] is False
    assert leaked["author_email_leaked"] is True


def test_zip_check_accepts_normalized_manifest_id_for_non_ascii_market_skill_id():
    checked = skill_marketplace_live_smoke._check_zip(
        _zip_blob_with_manifest_id("market_skill_abcd1234", "market_skill_abcd1234"),
        expected_skill_id="中文技能",
    )

    assert checked["ok"] is True
    assert checked["expected_is_local_id"] is False
    assert checked["manifest_id"] == "market_skill_abcd1234"
    assert checked["manifest_id_valid"] is True


def test_zip_check_rejects_wrong_manifest_for_ascii_market_skill_id():
    checked = skill_marketplace_live_smoke._check_zip(
        _zip_blob_with_manifest_id("wrong_skill", "wrong_skill"),
        expected_skill_id="expected_skill",
    )

    assert checked["ok"] is False
    assert checked["expected_is_local_id"] is True
    assert checked["id_present"] is False


def test_installable_zip_check_uses_isolated_desktop_importer():
    checked = skill_marketplace_live_smoke._check_installable_zip(_zip_blob("live_smoke_abc"))

    assert checked["ok"] is True
    assert checked["installed_id"] == "live_smoke_abc"


def test_installable_zip_check_ignores_logs_after_json(monkeypatch):
    payload = {"ok": True, "installed": {"id": "live_smoke_abc"}}
    monkeypatch.setattr(
        skill_marketplace_live_smoke.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0],
            0,
            stdout=json.dumps(payload) + "\nshutdown lifecycle log\n",
            stderr="",
        ),
    )

    checked = skill_marketplace_live_smoke._check_installable_zip(
        _zip_blob("live_smoke_abc")
    )

    assert checked["ok"] is True
    assert checked["installed_id"] == "live_smoke_abc"
