from __future__ import annotations

import importlib.util
import json
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "sync_public_release_asset.py"
SPEC = importlib.util.spec_from_file_location("sync_public_release_asset", SCRIPT)
sync_public_release_asset = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(sync_public_release_asset)


def _seed_installer(root: Path, *, version: str = "0.0.63", content: bytes = b"installer") -> str:
    dist = root / "dist"
    dist.mkdir(parents=True)
    installer = dist / "XiaoyanAI-Setup.exe"
    installer.write_bytes(content)
    sha = sync_public_release_asset._sha256(installer)
    (dist / "installer-report.json").write_text(
        json.dumps({"ok": True, "version": version, "sha256": sha}),
        encoding="utf-8",
    )
    return sha


def test_sync_public_release_asset_copies_installer_and_sha(tmp_path):
    root = tmp_path / "newxiaoyan"
    release_repo = tmp_path / "xiaoyan-releases"
    release_repo.mkdir()
    sha = _seed_installer(root, content=b"new installer")

    result = sync_public_release_asset.sync_asset(root=root, release_repo=release_repo)

    assert result["ok"] is True
    target = release_repo / "downloads" / "0.0.63" / "XiaoyanAI-Setup.exe"
    sha_file = release_repo / "downloads" / "0.0.63" / "XiaoyanAI-Setup.sha256"
    assert target.read_bytes() == b"new installer"
    assert sha_file.read_text(encoding="ascii") == f"{sha}  XiaoyanAI-Setup.exe\n"


def test_sync_public_release_asset_rejects_report_sha_mismatch(tmp_path):
    root = tmp_path / "newxiaoyan"
    release_repo = tmp_path / "xiaoyan-releases"
    release_repo.mkdir()
    _seed_installer(root, content=b"new installer")
    report = root / "dist" / "installer-report.json"
    payload = json.loads(report.read_text(encoding="utf-8"))
    payload["sha256"] = "a" * 64
    report.write_text(json.dumps(payload), encoding="utf-8")

    result = sync_public_release_asset.sync_asset(root=root, release_repo=release_repo)

    assert result["ok"] is False
    assert "installer_report_sha_mismatch" in result["errors"]
    assert not (release_repo / "downloads" / "0.0.63" / "XiaoyanAI-Setup.exe").exists()


def test_sync_public_release_asset_dry_run_does_not_write(tmp_path):
    root = tmp_path / "newxiaoyan"
    release_repo = tmp_path / "xiaoyan-releases"
    release_repo.mkdir()
    _seed_installer(root, content=b"new installer")

    result = sync_public_release_asset.sync_asset(root=root, release_repo=release_repo, dry_run=True)

    assert result["ok"] is True
    assert result["dry_run"] is True
    assert not (release_repo / "downloads" / "0.0.63" / "XiaoyanAI-Setup.exe").exists()
