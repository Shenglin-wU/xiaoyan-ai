from __future__ import annotations

import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "official_site_readiness.py"
SPEC = importlib.util.spec_from_file_location("official_site_readiness", SCRIPT)
official_site_readiness = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(official_site_readiness)


def test_official_site_readiness_passes_required_and_warns_optional_alias(monkeypatch):
    def fake_json(url: str, *, method: str = "GET", timeout: float = 12.0):
        if url.endswith("/healthz"):
            return {"ok": True, "status": 200, "json": {
                "ok": True,
                "diagnostics_version": "site-health-v2",
                "storage_route_version": "admin-storage-v1",
            }}
        if url.endswith("/api/skills"):
            return {"ok": True, "status": 200, "json": {"ok": True, "skills": []}}
        if url.endswith("/api/skills/market"):
            return {"ok": False, "status": 404, "json": {}}
        if url.endswith("/api/version"):
            return {"ok": True, "status": 200, "json": {
                "version": "0.0.62",
                "sha256": "a" * 64,
                "windows": {
                    "sha256": "a" * 64,
                    "download_url": "https://github.com/Shenglin-wU/xiaoyan-releases/releases/download/v0.0.62/XiaoyanAI-Setup.exe",
                },
            }}
        if url.endswith("/api/desktop/problem-reports"):
            return {"ok": False, "status": 405, "json": {}}
        if url.endswith("/api/admin/storage"):
            return {"ok": False, "status": 401, "json": {}}
        raise AssertionError(url)

    def fake_text(url: str, *, timeout: float = 12.0):
        if url.endswith("/skills"):
            return {"ok": True, "status": 200, "text": "技能市集"}
        if url.endswith("/download"):
            return {"ok": True, "status": 200, "text": "XiaoyanAI-Setup.exe"}
        raise AssertionError(url)

    monkeypatch.setattr(official_site_readiness, "_fetch_json", fake_json)
    monkeypatch.setattr(official_site_readiness, "_fetch_text", fake_text)
    monkeypatch.setattr(
        official_site_readiness,
        "_probe_download",
        lambda url, timeout=12.0: {"ok": True, "status": 302, "content_length": "12345678"},
    )

    result = official_site_readiness.check_site(
        "https://twfzai.com/",
        expected={"version": "0.0.62", "sha256": "a" * 64},
    )

    assert result["required_ok"] is True
    assert result["ok"] is True
    assert result["compatibility_warnings"][0]["name"] == "skills_market_alias"
    assert result["privacy"] == "public_endpoints_only_no_login_no_tokens_no_user_data"
    assert next(row for row in result["checks"]
                if row["name"] == "version_api_matches_current_installer")["ok"] is True
    assert next(row for row in result["checks"]
                if row["name"] == "version_api_download_url_matches_current_release")["ok"] is True
    assert next(row for row in result["checks"]
                if row["name"] == "version_api_download_asset")["ok"] is True


def test_official_site_readiness_fails_when_required_endpoint_is_missing(monkeypatch):
    def fake_json(url: str, *, method: str = "GET", timeout: float = 12.0):
        if url.endswith("/healthz"):
            return {"ok": True, "status": 200, "json": {
                "ok": True,
                "diagnostics_version": "site-health-v2",
                "storage_route_version": "admin-storage-v1",
            }}
        if url.endswith("/api/skills"):
            return {"ok": False, "status": 500, "json": {}}
        if url.endswith("/api/skills/market"):
            return {"ok": False, "status": 404, "json": {}}
        if url.endswith("/api/version"):
            return {"ok": True, "status": 200, "json": {
                "version": "0.0.62",
                "sha256": "a" * 64,
                "windows": {
                    "sha256": "a" * 64,
                    "download_url": "https://github.com/Shenglin-wU/xiaoyan-releases/releases/download/v0.0.62/XiaoyanAI-Setup.exe",
                },
            }}
        if url.endswith("/api/desktop/problem-reports"):
            return {"ok": False, "status": 405, "json": {}}
        if url.endswith("/api/admin/storage"):
            return {"ok": False, "status": 401, "json": {}}
        raise AssertionError(url)

    def fake_text(url: str, *, timeout: float = 12.0):
        return {"ok": True, "status": 200, "text": "技能市集 XiaoyanAI-Setup.exe"}

    monkeypatch.setattr(official_site_readiness, "_fetch_json", fake_json)
    monkeypatch.setattr(official_site_readiness, "_fetch_text", fake_text)
    monkeypatch.setattr(
        official_site_readiness,
        "_probe_download",
        lambda url, timeout=12.0: {"ok": True, "status": 302, "content_length": "12345678"},
    )

    result = official_site_readiness.check_site("https://twfzai.com")

    assert result["required_ok"] is False
    assert next(row for row in result["checks"] if row["name"] == "skills_api")["ok"] is False


def test_official_site_readiness_fails_when_healthz_is_old_deploy(monkeypatch):
    def fake_json(url: str, *, method: str = "GET", timeout: float = 12.0):
        if url.endswith("/healthz"):
            return {"ok": True, "status": 200, "json": {
                "ok": True,
                "reset_token_version": "pr1",
            }}
        if url.endswith("/api/skills") or url.endswith("/api/skills/market"):
            return {"ok": True, "status": 200, "json": {"ok": True, "skills": []}}
        if url.endswith("/api/version"):
            return {"ok": True, "status": 200, "json": {
                "version": "0.0.62",
                "sha256": "a" * 64,
                "windows": {
                    "sha256": "a" * 64,
                    "download_url": "https://github.com/Shenglin-wU/xiaoyan-releases/releases/download/v0.0.62/XiaoyanAI-Setup.exe",
                },
            }}
        if url.endswith("/api/desktop/problem-reports"):
            return {"ok": False, "status": 405, "json": {}}
        if url.endswith("/api/admin/storage"):
            return {"ok": False, "status": 401, "json": {}}
        raise AssertionError(url)

    def fake_text(url: str, *, timeout: float = 12.0):
        return {"ok": True, "status": 200, "text": "??賢???XiaoyanAI-Setup.exe"}

    monkeypatch.setattr(official_site_readiness, "_fetch_json", fake_json)
    monkeypatch.setattr(official_site_readiness, "_fetch_text", fake_text)
    monkeypatch.setattr(
        official_site_readiness,
        "_probe_download",
        lambda url, timeout=12.0: {"ok": True, "status": 302, "content_length": "12345678"},
    )

    result = official_site_readiness.check_site(
        "https://twfzai.com",
        expected={"version": "0.0.62", "sha256": "a" * 64},
    )

    health_check = next(row for row in result["checks"]
                        if row["name"] == "site_health_diagnostics_version")
    assert result["required_ok"] is False
    assert health_check["ok"] is False
    assert "diagnostics=None" in health_check["detail"]


def test_official_site_readiness_fails_when_storage_diagnostics_route_is_missing(monkeypatch):
    def fake_json(url: str, *, method: str = "GET", timeout: float = 12.0):
        if url.endswith("/healthz"):
            return {"ok": True, "status": 200, "json": {
                "ok": True,
                "diagnostics_version": "site-health-v2",
                "storage_route_version": "admin-storage-v1",
            }}
        if url.endswith("/api/skills") or url.endswith("/api/skills/market"):
            return {"ok": True, "status": 200, "json": {"ok": True, "skills": []}}
        if url.endswith("/api/version"):
            return {"ok": True, "status": 200, "json": {
                "version": "0.0.62",
                "sha256": "a" * 64,
                "windows": {
                    "sha256": "a" * 64,
                    "download_url": "https://github.com/Shenglin-wU/xiaoyan-releases/releases/download/v0.0.62/XiaoyanAI-Setup.exe",
                },
            }}
        if url.endswith("/api/desktop/problem-reports"):
            return {"ok": False, "status": 405, "json": {}}
        if url.endswith("/api/admin/storage"):
            return {"ok": False, "status": 404, "json": {}}
        raise AssertionError(url)

    def fake_text(url: str, *, timeout: float = 12.0):
        return {"ok": True, "status": 200, "text": "??賢???XiaoyanAI-Setup.exe"}

    monkeypatch.setattr(official_site_readiness, "_fetch_json", fake_json)
    monkeypatch.setattr(official_site_readiness, "_fetch_text", fake_text)
    monkeypatch.setattr(
        official_site_readiness,
        "_probe_download",
        lambda url, timeout=12.0: {"ok": True, "status": 302, "content_length": "12345678"},
    )

    result = official_site_readiness.check_site(
        "https://twfzai.com",
        expected={"version": "0.0.62", "sha256": "a" * 64},
    )

    storage_check = next(row for row in result["checks"]
                         if row["name"] == "admin_storage_diagnostics_endpoint")
    assert result["required_ok"] is False
    assert storage_check["ok"] is False
    assert "status=404" in storage_check["detail"]


def test_official_site_readiness_fails_when_version_api_is_stale(monkeypatch):
    def fake_json(url: str, *, method: str = "GET", timeout: float = 12.0):
        if url.endswith("/healthz"):
            return {"ok": True, "status": 200, "json": {
                "ok": True,
                "diagnostics_version": "site-health-v2",
                "storage_route_version": "admin-storage-v1",
            }}
        if url.endswith("/api/skills") or url.endswith("/api/skills/market"):
            return {"ok": True, "status": 200, "json": {"ok": True, "skills": []}}
        if url.endswith("/api/version"):
            return {"ok": True, "status": 200, "json": {
                "version": "0.0.48",
                "sha256": "b" * 64,
                "windows": {
                    "sha256": "b" * 64,
                    "download_url": "https://github.com/Shenglin-wU/xiaoyan-releases/releases/download/v0.0.48/XiaoyanAI-Setup.exe",
                },
            }}
        if url.endswith("/api/desktop/problem-reports"):
            return {"ok": False, "status": 405, "json": {}}
        if url.endswith("/api/admin/storage"):
            return {"ok": False, "status": 401, "json": {}}
        raise AssertionError(url)

    def fake_text(url: str, *, timeout: float = 12.0):
        return {"ok": True, "status": 200, "text": "??賢???XiaoyanAI-Setup.exe"}

    monkeypatch.setattr(official_site_readiness, "_fetch_json", fake_json)
    monkeypatch.setattr(official_site_readiness, "_fetch_text", fake_text)
    monkeypatch.setattr(
        official_site_readiness,
        "_probe_download",
        lambda url, timeout=12.0: {"ok": True, "status": 302, "content_length": "12345678"},
    )

    result = official_site_readiness.check_site(
        "https://twfzai.com",
        expected={"version": "0.0.62", "sha256": "a" * 64},
    )

    version_check = next(row for row in result["checks"]
                         if row["name"] == "version_api_matches_current_installer")
    assert result["required_ok"] is False
    assert version_check["ok"] is False
    assert "expected_version=0.0.62" in version_check["detail"]
    assert "expected_sha=" in version_check["detail"]


def test_official_site_readiness_fails_when_download_asset_hash_mismatches(monkeypatch):
    def fake_json(url: str, *, method: str = "GET", timeout: float = 12.0):
        if url.endswith("/healthz"):
            return {"ok": True, "status": 200, "json": {
                "ok": True,
                "diagnostics_version": "site-health-v2",
                "storage_route_version": "admin-storage-v1",
            }}
        if url.endswith("/api/skills") or url.endswith("/api/skills/market"):
            return {"ok": True, "status": 200, "json": {"ok": True, "skills": []}}
        if url.endswith("/api/version"):
            return {"ok": True, "status": 200, "json": {
                "version": "0.0.62",
                "sha256": "a" * 64,
                "windows": {
                    "sha256": "a" * 64,
                    "download_url": "https://github.com/Shenglin-wU/xiaoyan-releases/releases/download/v0.0.62/XiaoyanAI-Setup.exe",
                },
            }}
        if url.endswith("/api/desktop/problem-reports"):
            return {"ok": False, "status": 405, "json": {}}
        if url.endswith("/api/admin/storage"):
            return {"ok": False, "status": 401, "json": {}}
        raise AssertionError(url)

    def fake_text(url: str, *, timeout: float = 12.0):
        return {"ok": True, "status": 200, "text": "XiaoyanAI-Setup.exe"}

    monkeypatch.setattr(official_site_readiness, "_fetch_json", fake_json)
    monkeypatch.setattr(official_site_readiness, "_fetch_text", fake_text)
    monkeypatch.setattr(
        official_site_readiness,
        "_probe_download",
        lambda url, expected_sha256="", timeout=12.0: {
            "ok": False,
            "status": 200,
            "content_length": "123",
            "sha256": "b" * 64,
            "sha256_matches_expected": False,
        },
    )

    result = official_site_readiness.check_site(
        "https://twfzai.com",
        expected={"version": "0.0.62", "sha256": "a" * 64},
    )

    asset_check = next(row for row in result["checks"]
                       if row["name"] == "version_api_download_asset")
    assert result["required_ok"] is False
    assert asset_check["ok"] is False
    assert "sha256_mismatch" in asset_check["detail"]


def test_official_site_readiness_fails_when_installer_url_is_missing(monkeypatch):
    def fake_json(url: str, *, method: str = "GET", timeout: float = 12.0):
        if url.endswith("/healthz"):
            return {"ok": True, "status": 200, "json": {
                "ok": True,
                "diagnostics_version": "site-health-v2",
                "storage_route_version": "admin-storage-v1",
            }}
        if url.endswith("/api/skills") or url.endswith("/api/skills/market"):
            return {"ok": True, "status": 200, "json": {"ok": True, "skills": []}}
        if url.endswith("/api/version"):
            return {"ok": True, "status": 200, "json": {
                "version": "0.0.62",
                "sha256": "a" * 64,
                "windows": {"sha256": "a" * 64},
            }}
        if url.endswith("/api/desktop/problem-reports"):
            return {"ok": False, "status": 405, "json": {}}
        if url.endswith("/api/admin/storage"):
            return {"ok": False, "status": 401, "json": {}}
        raise AssertionError(url)

    def fake_text(url: str, *, timeout: float = 12.0):
        return {"ok": True, "status": 200, "text": "???鞈???XiaoyanAI-Setup.exe"}

    monkeypatch.setattr(official_site_readiness, "_fetch_json", fake_json)
    monkeypatch.setattr(official_site_readiness, "_fetch_text", fake_text)
    monkeypatch.setattr(
        official_site_readiness,
        "_probe_download",
        lambda url, timeout=12.0: {"ok": False, "status": None, "error": "missing_url"},
    )

    result = official_site_readiness.check_site(
        "https://twfzai.com",
        expected={"version": "0.0.62", "sha256": "a" * 64},
    )

    asset_check = next(row for row in result["checks"]
                       if row["name"] == "version_api_download_asset")
    assert result["required_ok"] is False
    assert asset_check["ok"] is False
    assert "missing_url" in asset_check["detail"]


def test_official_site_readiness_fails_when_download_url_is_stale(monkeypatch):
    def fake_json(url: str, *, method: str = "GET", timeout: float = 12.0):
        if url.endswith("/healthz"):
            return {"ok": True, "status": 200, "json": {
                "ok": True,
                "diagnostics_version": "site-health-v2",
                "storage_route_version": "admin-storage-v1",
            }}
        if url.endswith("/api/skills") or url.endswith("/api/skills/market"):
            return {"ok": True, "status": 200, "json": {"ok": True, "skills": []}}
        if url.endswith("/api/version"):
            return {"ok": True, "status": 200, "json": {
                "version": "0.0.62",
                "sha256": "a" * 64,
                "windows": {
                    "sha256": "a" * 64,
                    "download_url": "https://github.com/Shenglin-wU/xiaoyan-releases/releases/download/v0.0.48/XiaoyanAI-Setup.exe",
                },
            }}
        if url.endswith("/api/desktop/problem-reports"):
            return {"ok": False, "status": 405, "json": {}}
        if url.endswith("/api/admin/storage"):
            return {"ok": False, "status": 401, "json": {}}
        raise AssertionError(url)

    def fake_text(url: str, *, timeout: float = 12.0):
        return {"ok": True, "status": 200, "text": "小言技能 XiaoyanAI-Setup.exe"}

    monkeypatch.setattr(official_site_readiness, "_fetch_json", fake_json)
    monkeypatch.setattr(official_site_readiness, "_fetch_text", fake_text)
    monkeypatch.setattr(
        official_site_readiness,
        "_probe_download",
        lambda url, timeout=12.0: {"ok": True, "status": 302, "content_length": "12345678"},
    )

    result = official_site_readiness.check_site(
        "https://twfzai.com",
        expected={
            "version": "0.0.62",
            "sha256": "a" * 64,
            "download_url": "https://github.com/Shenglin-wU/xiaoyan-releases/releases/download/v0.0.62/XiaoyanAI-Setup.exe",
        },
    )

    url_check = next(row for row in result["checks"]
                     if row["name"] == "version_api_download_url_matches_current_release")
    asset_check = next(row for row in result["checks"]
                       if row["name"] == "version_api_download_asset")
    assert result["required_ok"] is False
    assert url_check["ok"] is False
    assert "expected_download_url_mismatch" in url_check["detail"]
    assert asset_check["ok"] is True
