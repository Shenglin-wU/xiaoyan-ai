"""Two required release gates were red because of plumbing, not the product.

Both are the same shape: something produces evidence, something else reads a
different thing, and the mismatch reads as failure.

1. sync_web_release_manifest deliberately does NOT use the packet's
   github.com/.../releases/download/vX URL - no such GitHub release is ever
   created, and the 0.1.25 one still 404s - so it derives a raw URL pinned to the
   asset repo commit. official_site_readiness went on comparing the live site
   against the packet URL, so official_site_update could never pass however
   correctly the site was published.

2. skill_marketplace_live_smoke wrote skill-marketplace-live-smoke.json; the
   release gate reads skill-marketplace-live-smoke-current.json; nothing carried
   one to the other. The gate kept scoring a run from 0.1.16 against 0.1.31 and
   calling it release_identity_mismatch.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


readiness = _load("official_site_readiness")
smoke = _load("skill_marketplace_live_smoke")
publisher = _load("sync_web_release_manifest")


def test_the_site_is_checked_against_the_url_the_publisher_actually_writes(monkeypatch, tmp_path):
    (tmp_path / "dist").mkdir()
    (tmp_path / "reports").mkdir()
    (tmp_path / "dist" / "installer-report.json").write_text(
        json.dumps({"version": "9.9.9", "sha256": "a" * 64}), encoding="utf-8")
    (tmp_path / "reports" / "public-release-packet.json").write_text(
        json.dumps({"release": {"download_url": "https://github.com/o/r/releases/download/v9.9.9/x.exe"}}),
        encoding="utf-8")
    monkeypatch.setattr(publisher, "asset_download_url",
                        lambda v, **kw: f"https://raw.githubusercontent.com/o/r/deadbeef/downloads/{v}/x.exe")
    import sys
    monkeypatch.setitem(sys.modules, "sync_web_release_manifest", publisher)

    expected = readiness._expected_release(tmp_path)
    assert expected["download_url"].startswith("https://raw.githubusercontent.com/"), (
        "the gate must expect the link the publisher writes, not one nobody creates")
    assert expected["version"] == "9.9.9"


def test_the_packet_url_is_still_the_fallback(monkeypatch, tmp_path):
    (tmp_path / "dist").mkdir()
    (tmp_path / "reports").mkdir()
    (tmp_path / "dist" / "installer-report.json").write_text(
        json.dumps({"version": "", "sha256": ""}), encoding="utf-8")
    (tmp_path / "reports" / "public-release-packet.json").write_text(
        json.dumps({"release": {"download_url": "https://example.invalid/x.exe"}}), encoding="utf-8")
    # No version -> asset_download_url returns "" -> fall back rather than check nothing.
    assert readiness._expected_release(tmp_path)["download_url"] == "https://example.invalid/x.exe"


def _window(monkeypatch, **kw):
    from app.runtime import quality_session
    base = {"active": True, "release_version": "1.2.3", "git_commit": "c" * 40}
    base.update(kw)
    monkeypatch.setattr(quality_session, "window", lambda: base)


def test_a_passing_run_from_this_build_becomes_the_evidence_the_gate_reads(monkeypatch, tmp_path):
    _window(monkeypatch)
    out = tmp_path / "current.json"
    report = {"ok": True, "release_version": "1.2.3", "git_commit": "c" * 40, "cross_user_verified": True}
    assert smoke.promote_current(report, path=out) == str(out)
    assert json.loads(out.read_text(encoding="utf-8"))["release_version"] == "1.2.3"


def test_a_failing_run_is_never_promoted(monkeypatch, tmp_path):
    _window(monkeypatch)
    out = tmp_path / "current.json"
    assert smoke.promote_current(
        {"ok": False, "release_version": "1.2.3", "git_commit": "c" * 40}, path=out
    ) == "not_promoted:run_failed"
    assert not out.exists()


def test_a_run_from_another_build_is_never_promoted(monkeypatch, tmp_path):
    """Promoting one would manufacture exactly what the identity check exists to catch."""
    _window(monkeypatch)
    out = tmp_path / "current.json"
    assert smoke.promote_current(
        {"ok": True, "release_version": "0.1.16", "git_commit": "c" * 40}, path=out
    ) == "not_promoted:release_version_mismatch"
    assert smoke.promote_current(
        {"ok": True, "release_version": "1.2.3", "git_commit": "d" * 40}, path=out
    ) == "not_promoted:git_commit_mismatch"
    assert not out.exists()


def test_evidence_needs_an_open_window(monkeypatch, tmp_path):
    _window(monkeypatch, active=False)
    out = tmp_path / "current.json"
    assert smoke.promote_current(
        {"ok": True, "release_version": "1.2.3", "git_commit": "c" * 40}, path=out
    ) == "not_promoted:no_quality_session"
    assert not out.exists()
