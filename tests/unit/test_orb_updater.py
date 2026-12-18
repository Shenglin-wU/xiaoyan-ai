import hashlib
import base64
import json
import sys

from app.orb import updater
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def test_download_installer_verifies_sha256(tmp_path):
    src = tmp_path / "XiaoyanAI-Setup.exe"
    src.write_bytes(b"installer-bytes")
    expected = hashlib.sha256(src.read_bytes()).hexdigest()

    result = updater.download_installer(
        {
            "version": "0.0.2",
            "installer_url": src.as_uri(),
            "sha256": expected,
        },
        tmp_path / "updates",
    )

    assert result["ok"] is True
    assert result["verified"] is True
    assert result["sha256"] == expected
    assert result["path"].endswith("XiaoyanAI-Setup-0.0.2.exe")


def test_download_installer_rejects_sha256_mismatch(tmp_path):
    src = tmp_path / "XiaoyanAI-Setup.exe"
    src.write_bytes(b"tampered")

    result = updater.download_installer(
        {
            "version": "0.0.2",
            "installer_url": src.as_uri(),
            "sha256": "0" * 64,
        },
        tmp_path / "updates",
    )

    assert result["ok"] is False
    assert result["reason"] == "sha256_mismatch"
    assert not list((tmp_path / "updates").glob("*.part"))


def test_download_installer_retries_transient_network_failure(tmp_path, monkeypatch):
    src = tmp_path / "XiaoyanAI-Setup.exe"
    src.write_bytes(b"installer-bytes")
    expected = hashlib.sha256(src.read_bytes()).hexdigest()
    original = updater.urllib.request.urlopen
    calls = []

    def flaky(url, timeout=60):
        calls.append(url)
        if len(calls) == 1:
            raise OSError("temporary network failure")
        return original(url, timeout=timeout)

    monkeypatch.setattr(updater.urllib.request, "urlopen", flaky)
    progress = []
    result = updater.download_installer(
        {"version": "0.0.2", "installer_url": src.as_uri(), "sha256": expected},
        tmp_path / "updates",
        progress=progress.append,
    )

    assert result["ok"] is True
    assert len(calls) == 2
    assert any("自動重試" in message for message in progress)


def test_launch_installer_passes_inno_update_flags(tmp_path, monkeypatch):
    installer = tmp_path / "XiaoyanAI-Setup.exe"
    installer.write_bytes(b"installer")
    launched = []
    monkeypatch.setattr(updater.sys, "platform", "win32")
    monkeypatch.setattr(
        updater.subprocess,
        "Popen",
        lambda args, cwd=None: launched.append((args, cwd)) or object(),
    )

    result = updater.launch_installer(installer)

    assert result["ok"] is True
    assert "/CLOSEAPPLICATIONS" in launched[0][0]
    assert "/RESTARTAPPLICATIONS" in launched[0][0]
    assert "/XIAOYANUPDATE=1" in launched[0][0]
    assert launched[0][1] == str(tmp_path)


def test_verify_manifest_signature_accepts_valid_signature():
    private = Ed25519PrivateKey.generate()
    public_b64 = base64.b64encode(private.public_key().public_bytes_raw()).decode()
    manifest = {"version": "0.0.2", "installer_url": "https://example.test/app.exe", "sha256": "a" * 64}
    body = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    sig = base64.b64encode(private.sign(body)).decode()

    result = updater.verify_manifest({"manifest": manifest, "signature": sig}, public_b64)

    assert result["ok"] is True
    assert result["enforced"] is True


def test_download_installer_uses_signed_manifest_not_outer_fields(tmp_path, monkeypatch):
    private = Ed25519PrivateKey.generate()
    public_b64 = base64.b64encode(private.public_key().public_bytes_raw()).decode()
    safe = tmp_path / "XiaoyanAI-Setup.exe"
    safe.write_bytes(b"safe-installer")
    evil = tmp_path / "evil.exe"
    evil.write_bytes(b"evil-installer")
    safe_sha = hashlib.sha256(safe.read_bytes()).hexdigest()
    evil_sha = hashlib.sha256(evil.read_bytes()).hexdigest()
    manifest = {
        "version": "0.0.3",
        "installer_url": safe.as_uri(),
        "sha256": safe_sha,
    }
    body = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    sig = base64.b64encode(private.sign(body)).decode()
    monkeypatch.setenv(updater.UPDATE_PUBLIC_KEY_ENV, public_b64)

    result = updater.download_installer({
        "manifest": manifest,
        "signature": sig,
        "version": "9.9.9",
        "installer_url": evil.as_uri(),
        "sha256": evil_sha,
    }, tmp_path / "updates")

    assert result["ok"] is True
    assert result["sha256"] == safe_sha
    assert result["path"].endswith("XiaoyanAI-Setup-0.0.3.exe")
    assert (tmp_path / "updates" / "XiaoyanAI-Setup-0.0.3.exe").read_bytes() == b"safe-installer"


def test_signed_manifest_requires_sha256(tmp_path, monkeypatch):
    private = Ed25519PrivateKey.generate()
    public_b64 = base64.b64encode(private.public_key().public_bytes_raw()).decode()
    src = tmp_path / "XiaoyanAI-Setup.exe"
    src.write_bytes(b"installer")
    manifest = {"version": "0.0.4", "installer_url": src.as_uri()}
    body = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    sig = base64.b64encode(private.sign(body)).decode()
    monkeypatch.setenv(updater.UPDATE_PUBLIC_KEY_ENV, public_b64)

    result = updater.download_installer({
        "manifest": manifest,
        "signature": sig,
    }, tmp_path / "updates")

    assert result["ok"] is False
    assert result["reason"] == "missing_signed_sha256"
    assert not (tmp_path / "updates").exists()


def test_invalid_sha256_is_rejected_before_download(tmp_path):
    src = tmp_path / "XiaoyanAI-Setup.exe"
    src.write_bytes(b"installer")

    result = updater.download_installer({
        "version": "0.0.4",
        "installer_url": src.as_uri(),
        "sha256": "not-a-real-sha",
    }, tmp_path / "updates")

    assert result["ok"] is False
    assert result["reason"] == "invalid_sha256"
    assert not (tmp_path / "updates").exists()


def test_bad_update_public_key_fails_closed(monkeypatch):
    monkeypatch.setenv(updater.UPDATE_PUBLIC_KEY_ENV, "not-base64")

    result = updater.installer_source({
        "manifest": {
            "version": "0.0.4",
            "installer_url": "https://example.test/XiaoyanAI-Setup.exe",
            "sha256": "a" * 64,
        },
        "signature": "also-not-base64",
    })

    assert result["ok"] is False
    assert result["reason"] == "bad_public_key"


def test_bad_manifest_signature_format_fails_closed():
    private = Ed25519PrivateKey.generate()
    public_b64 = base64.b64encode(private.public_key().public_bytes_raw()).decode()

    result = updater.verify_manifest({
        "manifest": {
            "version": "0.0.4",
            "installer_url": "https://example.test/XiaoyanAI-Setup.exe",
            "sha256": "a" * 64,
        },
        "signature": "not-base64",
    }, public_b64)

    assert result["ok"] is False
    assert result["reason"] == "bad_manifest_signature"


def test_installer_source_reads_signed_manifest(monkeypatch):
    private = Ed25519PrivateKey.generate()
    public_b64 = base64.b64encode(private.public_key().public_bytes_raw()).decode()
    manifest = {
        "version": "0.0.5",
        "installer_url": "https://example.test/XiaoyanAI-Setup.exe",
        "sha256": "c" * 64,
    }
    body = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    sig = base64.b64encode(private.sign(body)).decode()
    monkeypatch.setenv(updater.UPDATE_PUBLIC_KEY_ENV, public_b64)

    result = updater.installer_source({
        "manifest": manifest,
        "signature": sig,
        "installer_url": "https://evil.test/evil.exe",
        "sha256": "d" * 64,
    })

    assert result == {
        "ok": True,
        "url": "https://example.test/XiaoyanAI-Setup.exe",
        "sha256": "c" * 64,
        "enforced": True,
        "filename": "XiaoyanAI-Setup-0.0.5.exe",
    }


def test_update_plan_exposes_confirmation_ready_details(monkeypatch):
    private = Ed25519PrivateKey.generate()
    public_b64 = base64.b64encode(private.public_key().public_bytes_raw()).decode()
    manifest = {
        "version": "0.0.6",
        "installer_url": "https://example.test/XiaoyanAI-Setup.exe",
        "sha256": "e" * 64,
        "notes": "修正語音待機",
    }
    body = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    sig = base64.b64encode(private.sign(body)).decode()
    monkeypatch.setenv(updater.UPDATE_PUBLIC_KEY_ENV, public_b64)

    plan = updater.update_plan({"manifest": manifest, "signature": sig},
                               current_version="0.0.5")

    assert plan["can_install"] is True
    assert plan["requires_user_confirmation"] is True
    assert plan["signature_enforced"] is True
    assert plan["filename"] == "XiaoyanAI-Setup-0.0.6.exe"


def test_update_plan_marks_same_version_current():
    plan = updater.update_plan({
        "version": "0.0.6",
        "installer_url": "https://example.test/XiaoyanAI-Setup.exe",
        "sha256": "f" * 64,
    }, current_version="0.0.6")

    assert plan["can_install"] is False
    assert plan["stage"] == "already_current"


def test_version_compare_treats_newer_patch_as_update():
    assert updater.is_newer_version("0.0.69", "0.0.66") is True


def test_version_compare_handles_two_digit_patch_versions():
    assert updater.is_newer_version("0.0.10", "0.0.9") is True
    assert updater.is_newer_version("0.0.9", "0.0.10") is False


def test_update_plan_rejects_older_version():
    plan = updater.update_plan({
        "version": "0.0.66",
        "installer_url": "https://example.test/XiaoyanAI-Setup.exe",
        "sha256": "f" * 64,
    }, current_version="0.0.69")

    assert plan["can_install"] is False
    assert plan["stage"] == "already_current"
    assert plan["reason"] == "older_version"


def test_installer_filename_sanitizes_url_name():
    result = updater.installer_filename({
        "version": "0.0.6",
        "installer_url": "https://example.test/releases/XiaoyanAI Setup<script>.exe",
    })

    assert result == "XiaoyanAISetupscript.exe"


def test_verify_manifest_signature_rejects_tampering():
    private = Ed25519PrivateKey.generate()
    public_b64 = base64.b64encode(private.public_key().public_bytes_raw()).decode()
    manifest = {"version": "0.0.2", "installer_url": "https://example.test/app.exe", "sha256": "a" * 64}
    body = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    sig = base64.b64encode(private.sign(body)).decode()
    tampered = {**manifest, "sha256": "b" * 64}

    result = updater.verify_manifest({"manifest": tampered, "signature": sig}, public_b64)

    assert result["ok"] is False
    assert result["reason"] == "bad_manifest_signature"


def test_download_and_launch_stops_when_state_snapshot_fails(monkeypatch, tmp_path):
    from app.runtime import upgrade_guard

    installer = tmp_path / "update.exe"
    installer.write_bytes(b"installer")
    monkeypatch.setattr(updater, "download_installer", lambda *a, **k: {
        "ok": True, "path": str(installer), "sha256": "a" * 64, "verified": True,
    })
    monkeypatch.setattr(upgrade_guard, "capture_before_update", lambda **k: {
        "ok": False, "failed_states": ["memory_database"],
    })
    launched = []
    monkeypatch.setattr(updater, "launch_installer", lambda path: launched.append(path) or {"ok": True})

    result = updater.download_and_launch({"version": "0.0.63"}, tmp_path)

    assert result["ok"] is False
    assert result["reason"] == "update_state_capture_failed"
    assert result["failed_states"] == ["memory_database"]
    assert launched == []
