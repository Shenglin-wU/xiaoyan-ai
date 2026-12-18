from __future__ import annotations

import importlib.util
import json
from pathlib import Path


_PATH = Path(__file__).resolve().parents[2] / "scripts" / "record_field_acceptance.py"
_SPEC = importlib.util.spec_from_file_location("record_field_acceptance", _PATH)
recorder = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(recorder)


def test_record_is_release_bound_and_contains_no_machine_identity(monkeypatch, tmp_path):
    installer = tmp_path / "dist" / "XiaoyanAI-Setup.exe"
    installer.parent.mkdir(parents=True)
    installer.write_bytes(b"installer")
    source = tmp_path / "redacted-diagnostic.txt"
    source.write_text("microphone calibration passed", encoding="utf-8")
    monkeypatch.setattr(recorder.platform, "system", lambda: "Windows")
    monkeypatch.setattr(recorder.platform, "version", lambda: "10.0.22631")
    monkeypatch.setattr(recorder.platform, "machine", lambda: "AMD64")
    monkeypatch.setenv("USERPROFILE", r"C:\Users\測試 使用者")

    output, record = recorder.create_record(
        check_id="physical_microphone_stt_tts",
        evidence_file=source,
        summary="實體麥克風校準、辨識與語音播放均通過",
        passed=True,
        root=tmp_path,
    )

    assert output.is_file()
    assert record["release_version"] == recorder.RELEASE_VERSION
    assert record["environment"]["user_profile_has_non_ascii"] is True
    serialized = output.read_text(encoding="utf-8")
    assert "測試 使用者" not in serialized
    assert "COMPUTERNAME" not in serialized
    assert json.loads(serialized)["evidence"]["size_bytes"] > 0


def test_record_rejects_sensitive_summary(tmp_path):
    installer = tmp_path / "dist" / "XiaoyanAI-Setup.exe"
    installer.parent.mkdir(parents=True)
    installer.write_bytes(b"installer")
    source = tmp_path / "proof.txt"
    source.write_text("proof", encoding="utf-8")

    try:
        recorder.create_record(
            check_id="signed_in_web_tools",
            evidence_file=source,
            summary="登入帳號 user@example.com 已通過",
            passed=True,
            root=tmp_path,
        )
    except ValueError as exc:
        assert "email" in str(exc)
    else:
        raise AssertionError("sensitive summary must be rejected")


def test_record_rejects_sensitive_text_evidence(tmp_path):
    installer = tmp_path / "dist" / "XiaoyanAI-Setup.exe"
    installer.parent.mkdir(parents=True)
    installer.write_bytes(b"installer")
    source = tmp_path / "proof.txt"
    source.write_text("api_key: should-not-be-here", encoding="utf-8")

    try:
        recorder.create_record(
            check_id="signed_in_web_tools",
            evidence_file=source,
            summary="已完成網頁工具實體操作驗證",
            passed=True,
            root=tmp_path,
        )
    except ValueError as exc:
        assert "text evidence" in str(exc)
    else:
        raise AssertionError("sensitive text evidence must be rejected")


def test_record_rejects_full_local_path_in_summary(tmp_path):
    installer = tmp_path / "dist" / "XiaoyanAI-Setup.exe"
    installer.parent.mkdir(parents=True)
    installer.write_bytes(b"installer")
    source = tmp_path / "proof.txt"
    source.write_text("proof", encoding="utf-8")

    try:
        recorder.create_record(
            check_id="windows_11_clean_install",
            evidence_file=source,
            summary=r"已在 C:\Users\Tester\Desktop 完成安裝驗證",
            passed=True,
            root=tmp_path,
        )
    except ValueError as exc:
        assert "full local path" in str(exc)
    else:
        raise AssertionError("full local paths must be rejected")


def test_record_rejects_url_query_parameters_in_text_evidence(tmp_path):
    installer = tmp_path / "dist" / "XiaoyanAI-Setup.exe"
    installer.parent.mkdir(parents=True)
    installer.write_bytes(b"installer")
    source = tmp_path / "proof.log"
    source.write_text("opened https://example.com/reset?token=secret", encoding="utf-8")

    try:
        recorder.create_record(
            check_id="slow_unstable_network",
            evidence_file=source,
            summary="已完成慢速網路安裝與語音備援驗證",
            passed=True,
            root=tmp_path,
        )
    except ValueError as exc:
        assert "URL query" in str(exc) or "token" in str(exc)
    else:
        raise AssertionError("URL query parameters must be rejected")


def test_record_does_not_text_scan_binary_evidence(tmp_path):
    installer = tmp_path / "dist" / "XiaoyanAI-Setup.exe"
    installer.parent.mkdir(parents=True)
    installer.write_bytes(b"installer")
    source = tmp_path / "redacted-screenshot.png"
    source.write_bytes(b"\x89PNG\r\n\x1a\n\x00password:=not-text")

    output, record = recorder.create_record(
        check_id="windows_10_clean_install",
        evidence_file=source,
        summary="已完成乾淨電腦安裝與啟動驗證",
        passed=True,
        root=tmp_path,
    )

    assert output.is_file()
    assert record["evidence"]["artifact"].endswith(".png")


def test_record_accepts_installer_outside_installed_app(tmp_path):
    root = tmp_path / "installed-app"
    installer = tmp_path / "Downloads" / "XiaoyanAI-Setup.exe"
    installer.parent.mkdir(parents=True)
    installer.write_bytes(b"downloaded installer")
    source = tmp_path / "proof.txt"
    source.write_text("verified result", encoding="utf-8")

    output, record = recorder.create_record(
        check_id="real_upgrade_and_uninstall",
        evidence_file=source,
        summary="已完成真實更新與解除安裝驗證",
        passed=True,
        root=root,
        installer_file=installer,
    )

    assert output.is_file()
    assert str(installer) not in output.read_text(encoding="utf-8")
    assert len(record["installer_sha256"]) == 64


def test_json_evidence_artifact_does_not_collide_with_record_file(tmp_path):
    installer = tmp_path / "dist" / "XiaoyanAI-Setup.exe"
    installer.parent.mkdir(parents=True)
    installer.write_bytes(b"installer")
    source = tmp_path / "redacted-smoke.json"
    source.write_text(json.dumps({"ok": True, "privacy": "redacted"}, ensure_ascii=False),
                      encoding="utf-8")

    output, record = recorder.create_record(
        check_id="skill_marketplace_cross_user",
        evidence_file=source,
        summary="Skill marketplace smoke test verified upload download and install.",
        passed=True,
        root=tmp_path,
    )

    artifact = output.parent / record["evidence"]["artifact"]
    assert artifact.is_file()
    assert artifact != output
    assert record["evidence"]["artifact"].endswith(".evidence.json")
    assert recorder._sha256(artifact) == record["evidence"]["sha256"]
