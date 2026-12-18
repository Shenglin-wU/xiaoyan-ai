from __future__ import annotations

import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "prepare_public_release.py"
SPEC = importlib.util.spec_from_file_location("prepare_public_release", SCRIPT)
prepare_public_release = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(prepare_public_release)


def _seed_installer(root: Path, *, version: str = "0.0.62") -> str:
    dist = root / "dist"
    dist.mkdir()
    installer = dist / "XiaoyanAI-Setup.exe"
    installer.write_bytes(b"installer")
    sha = prepare_public_release._sha256(installer)
    (dist / "installer-report.json").write_text(
        json.dumps({
            "ok": True,
            "version": version,
            "sha256": sha,
            "size_mb": 15.6,
        }),
        encoding="utf-8",
    )
    return sha


def _with_fake_public_asset(monkeypatch, *, ok: bool = True, sha: str = "") -> list[str]:
    probed_urls: list[str] = []

    monkeypatch.setattr(
        prepare_public_release,
        "_probe_url",
        lambda url: probed_urls.append(url) or {"ok": True, "status": 200, "content_length": "123"},
    )
    monkeypatch.setattr(
        prepare_public_release,
        "_probe_asset_hash",
        lambda url, expected_sha256: {
            "ok": ok,
            "sha256": sha or expected_sha256,
            "sha256_matches_expected": ok,
            "reason": "" if ok else "sha256_mismatch",
        },
    )
    return probed_urls


def test_prepare_public_release_packet_contains_render_env(tmp_path, monkeypatch):
    sha = _seed_installer(tmp_path)
    _with_fake_public_asset(monkeypatch, ok=True)

    packet = prepare_public_release.build_packet(root=tmp_path, notes="Stable update.")

    assert packet["ok"] is True
    assert packet["release"]["tag"] == "v0.0.62"
    assert packet["release"]["download_url"].endswith("/v0.0.62/XiaoyanAI-Setup.exe")
    assert packet["render_env"] == {
        "LATEST_APP_VERSION": "0.0.62",
        "WIN_DOWNLOAD_URL": packet["release"]["download_url"],
        "WIN_DOWNLOAD_SHA256": sha,
        "UPDATE_NOTES": "Stable update.",
    }
    assert packet["release"]["asset_probe"]["ok"] is True
    assert packet["release"]["asset_probe"]["sha256_matches_expected"] is True
    assert packet["privacy"] == "no_tokens_no_passwords_no_user_data"


def test_prepare_public_release_fails_when_sha_does_not_match(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "XiaoyanAI-Setup.exe").write_bytes(b"installer")
    (dist / "installer-report.json").write_text(
        json.dumps({
            "ok": True,
            "version": "0.0.62",
            "sha256": "a" * 64,
        }),
        encoding="utf-8",
    )
    _with_fake_public_asset(monkeypatch, ok=False)

    packet = prepare_public_release.build_packet(root=tmp_path)

    assert packet["ok"] is False
    sha_check = next(row for row in packet["checks"] if row["name"] == "sha256_matches_file")
    assert sha_check["ok"] is False


def test_prepare_public_release_accepts_download_url_override(tmp_path, monkeypatch):
    _seed_installer(tmp_path)
    override_url = (
        "https://raw.githubusercontent.com/Shenglin-wU/xiaoyan-releases/"
        "main/downloads/0.0.62/XiaoyanAI-Setup.exe"
    )
    probed_urls = _with_fake_public_asset(monkeypatch, ok=True)

    packet = prepare_public_release.build_packet(root=tmp_path, download_url=override_url)

    assert packet["ok"] is True
    assert packet["release"]["download_url"] == override_url
    assert packet["render_env"]["WIN_DOWNLOAD_URL"] == override_url
    assert probed_urls == [override_url]


def test_prepare_public_release_flags_public_asset_sha_mismatch(tmp_path, monkeypatch):
    _seed_installer(tmp_path)
    _with_fake_public_asset(monkeypatch, ok=False, sha="b" * 64)

    packet = prepare_public_release.build_packet(root=tmp_path)

    assert packet["ok"] is False
    assert packet["release"]["asset_probe"]["ok"] is False
    assert packet["release"]["asset_probe"]["reason"] == "sha256_mismatch"
