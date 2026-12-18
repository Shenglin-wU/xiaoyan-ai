from __future__ import annotations

import importlib.util
import json
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "sync_web_release_manifest.py"
SPEC = importlib.util.spec_from_file_location("sync_web_release_manifest", SCRIPT)
sync_mod = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(sync_mod)


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_build_manifest_uses_public_release_packet(tmp_path):
    _write_json(tmp_path / "dist" / "installer-report.json", {
        "version": "0.0.63",
        "sha256": "a" * 64,
    })
    _write_json(tmp_path / "reports" / "public-release-packet.json", {
        "release": {
            "download_url": "https://example.test/XiaoyanAI-Setup.exe",
        },
        "render_env": {
            "UPDATE_NOTES": "小言 AI Windows 0.0.63 穩定版更新。",
        },
    })

    manifest = sync_mod.build_manifest(tmp_path)

    assert manifest == {
        "version": "0.0.63",
        "download_url": "https://example.test/XiaoyanAI-Setup.exe",
        "sha256": "a" * 64,
        "notes": "小言 AI Windows 0.0.63 測試版更新。",
    }
    assert sync_mod.validate_manifest(manifest) == []


def test_build_manifest_stable_channel_can_use_render_update_notes(tmp_path):
    _write_json(tmp_path / "dist" / "installer-report.json", {
        "version": "0.0.63",
        "sha256": "a" * 64,
    })
    _write_json(tmp_path / "reports" / "public-release-packet.json", {
        "release": {
            "download_url": "https://example.test/XiaoyanAI-Setup.exe",
        },
        "render_env": {
            "UPDATE_NOTES": "小言 AI Windows 0.0.63 穩定版更新。",
        },
    })

    manifest = sync_mod.build_manifest(tmp_path, channel="stable")

    assert manifest["notes"] == "小言 AI Windows 0.0.63 穩定版更新。"


def test_explicit_notes_override_channel_default(tmp_path):
    _write_json(tmp_path / "dist" / "installer-report.json", {
        "version": "0.0.63",
        "sha256": "a" * 64,
    })
    _write_json(tmp_path / "reports" / "public-release-packet.json", {
        "release": {
            "download_url": "https://example.test/XiaoyanAI-Setup.exe",
        },
        "render_env": {
            "UPDATE_NOTES": "小言 AI Windows 0.0.63 穩定版更新。",
        },
    })

    manifest = sync_mod.build_manifest(tmp_path, notes="同步測試", channel="beta")

    assert manifest["notes"] == "同步測試"


def test_validate_manifest_rejects_bad_public_update_metadata():
    errors = sync_mod.validate_manifest({
        "version": "",
        "download_url": "http://example.test/XiaoyanAI-Setup.exe",
        "sha256": "not-a-sha",
        "notes": "",
    })

    assert "missing_version" in errors
    assert "download_url_must_be_https" in errors
    assert "sha256_must_be_64_hex_chars" in errors


def test_main_writes_manifest_to_web_root(monkeypatch, tmp_path):
    root = tmp_path / "newxiaoyan"
    web = tmp_path / "xiaoyan-web"
    _write_json(root / "dist" / "installer-report.json", {
        "version": "0.0.63",
        "sha256": "b" * 64,
    })
    _write_json(root / "reports" / "public-release-packet.json", {
        "release": {"download_url": "https://example.test/XiaoyanAI-Setup.exe"},
    })
    monkeypatch.setattr(sync_mod, "ROOT", root)
    # The real publish checks that the link answers; this test is about the file it
    # writes, so the network half is stubbed rather than relaxed.
    monkeypatch.setattr(sync_mod, "url_is_live", lambda url, timeout=20.0: (True, "http_200"))

    assert sync_mod.main(["--web-root", str(web), "--notes", "同步測試"]) == 0

    payload = json.loads((web / "release_manifest.json").read_text(encoding="utf-8"))
    assert payload["version"] == "0.0.63"
    assert payload["sha256"] == "b" * 64
    assert payload["notes"] == "同步測試"


def test_a_dead_link_is_not_published(monkeypatch, tmp_path):
    """The 0.1.25 manifest pointed at a GitHub release nobody ever created, and it
    404s to this day; it shipped only because someone hand-corrected the URL. A
    published update that cannot be downloaded is worse than no update."""
    root = tmp_path / "newxiaoyan"
    web = tmp_path / "xiaoyan-web"
    _write_json(root / "dist" / "installer-report.json", {"version": "0.0.63", "sha256": "c" * 64})
    _write_json(root / "reports" / "public-release-packet.json", {
        "release": {"download_url": "https://example.test/XiaoyanAI-Setup.exe"}})
    monkeypatch.setattr(sync_mod, "ROOT", root)
    monkeypatch.setattr(sync_mod, "url_is_live", lambda url, timeout=20.0: (False, "http_404"))

    assert sync_mod.main(["--web-root", str(web), "--notes", "x"]) != 0
    assert not (web / "release_manifest.json").exists()

