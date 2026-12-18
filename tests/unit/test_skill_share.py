"""技能市集分享:上傳/清單/安裝的離線測試(不連真的官網,urlopen 全部 monkeypatch)。"""
from __future__ import annotations

import io
import json
import urllib.error
import zipfile

from app.agent import skill_share


class _Resp:
    def __init__(self, payload: dict):
        self._b = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _BytesResp:
    def __init__(self, payload: bytes):
        self._b = payload

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _http_error(code: int, payload: dict | str) -> urllib.error.HTTPError:
    if isinstance(payload, dict):
        body = json.dumps(payload).encode("utf-8")
    else:
        body = payload.encode("utf-8")
    return urllib.error.HTTPError("http://site/api/skills", code, "ERR", {}, io.BytesIO(body))


def _skill_zip(skill_id: str, *, name: str = "早報") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{skill_id}/skill.json", json.dumps({
            "id": skill_id,
            "name": name,
            "description": "market download",
            "permissions": [],
        }))
        zf.writestr(f"{skill_id}/SKILL.md", f"# {name}\n從官網市集下載安裝。")
    return buf.getvalue()


def test_site_env_override(monkeypatch):
    monkeypatch.setenv("XIAOYAN_SITE_URL", "http://127.0.0.1:5000/")
    assert skill_share._site() == "http://127.0.0.1:5000"


def test_upload_skipped_when_not_logged_in(monkeypatch, tmp_path):
    monkeypatch.setattr(skill_share, "_orb_token", lambda: "")
    (tmp_path / "skill.json").write_text('{"id":"x","name":"X"}', encoding="utf-8")
    (tmp_path / "SKILL.md").write_text("# X", encoding="utf-8")
    r = skill_share.upload_skill_dir(str(tmp_path))
    assert r == {"ok": False, "reason": "not_logged_in"}


def test_upload_posts_manifest_with_bearer(monkeypatch, tmp_path):
    monkeypatch.setattr(skill_share, "_orb_token", lambda: "TOK123")
    monkeypatch.setenv("XIAOYAN_SITE_URL", "http://site")
    (tmp_path / "skill.json").write_text(
        '{"id":"morning","name":"早報","description":"新聞"}', encoding="utf-8")
    (tmp_path / "SKILL.md").write_text("# 早報\n做法", encoding="utf-8")

    captured = {}

    def fake_urlopen(req, timeout=0):
        captured["url"] = req.full_url
        captured["auth"] = req.get_header("Authorization")
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return _Resp({"ok": True, "id": 7})

    monkeypatch.setattr(skill_share.urllib.request, "urlopen", fake_urlopen)
    r = skill_share.upload_skill_dir(str(tmp_path))
    assert r == {"ok": True, "id": 7}
    assert captured["url"] == "http://site/api/skills"
    assert captured["auth"] == "Bearer TOK123"
    assert captured["body"]["skill_id"] == "morning"
    assert captured["body"]["name"] == "早報"
    assert "早報" in captured["body"]["skill_md"]


def test_market_list_and_install(monkeypatch):
    monkeypatch.setenv("XIAOYAN_SITE_URL", "http://site")
    calls = []

    def fake_urlopen(req, timeout=0):
        calls.append(req.full_url)
        if req.full_url.endswith("/api/skills"):
            return _Resp({"ok": True, "skills": [{"id": 1, "name": "早報"}]})
        if req.full_url.endswith("/api/skills/1/download"):
            return _BytesResp(_skill_zip("morning"))
        raise AssertionError("unexpected url " + req.full_url)

    monkeypatch.setattr(skill_share.urllib.request, "urlopen", fake_urlopen)

    lst = skill_share.market_list()
    assert lst["ok"] and lst["skills"][0]["name"] == "早報"

    res = skill_share.install_from_market(1)
    assert res.get("ok") is True
    inst = res.get("installed") or {}
    assert (inst.get("skill_id") or inst.get("id")) == "morning"
    assert res["market"]["source"] == "download_zip"
    assert res["market"]["sha256"]
    assert calls == ["http://site/api/skills", "http://site/api/skills/1/download"]


def test_market_install_falls_back_to_detail_json_only_when_download_404(monkeypatch):
    monkeypatch.setenv("XIAOYAN_SITE_URL", "http://site")
    calls = []

    def fake_urlopen(req, timeout=0):
        calls.append(req.full_url)
        if req.full_url.endswith("/api/skills/99/download"):
            raise _http_error(404, {"message": "download endpoint missing"})
        if req.full_url.endswith("/api/skills/99"):
            return _Resp({"ok": True, "skill": {
                "id": 99,
                "name": "客戶回覆",
                "skill_json": "{}",
                "skill_md": "# 客戶回覆\n整理訊息後產出三點回覆。",
            }})
        raise AssertionError("unexpected url " + req.full_url)

    monkeypatch.setattr(skill_share.urllib.request, "urlopen", fake_urlopen)

    res = skill_share.install_from_market(99)

    assert res.get("ok") is True
    inst = res.get("installed") or {}
    assert inst.get("id", "").startswith("market_skill_")
    assert inst.get("name") == "客戶回覆"
    assert res["market"]["source"] == "detail_json_fallback"
    assert calls == ["http://site/api/skills/99/download", "http://site/api/skills/99"]


def test_market_install_does_not_hide_download_server_errors(monkeypatch):
    monkeypatch.setenv("XIAOYAN_SITE_URL", "http://site")

    def fake_urlopen(req, timeout=0):
        assert req.full_url.endswith("/api/skills/5/download")
        raise _http_error(500, {"message": "download broken"})

    monkeypatch.setattr(skill_share.urllib.request, "urlopen", fake_urlopen)

    res = skill_share.install_from_market(5)

    assert res == {
        "ok": False,
        "reason": "market_download_rejected:500:download broken",
        "status": 500,
    }


def test_market_list_sanitizes_rows_without_full_skill_payload(monkeypatch):
    monkeypatch.setenv("XIAOYAN_SITE_URL", "http://site")

    def fake_urlopen(req, timeout=0):
        assert req.full_url.endswith("/api/skills")
        return _Resp({"ok": True, "skills": [{
            "id": 1,
            "skill_id": "morning",
            "name": "早報 user@example.com",
            "description": "Bearer SECRET C:\\Users\\boss\\secret.txt https://x.test/a?token=123",
            "author_email": "user@example.com",
            "skill_json": '{"id":"morning","secret":"x"}',
            "skill_md": "# Full skill content",
            "tags": ["新聞", "user@example.com"],
            "downloads": 3,
        }]})

    monkeypatch.setattr(skill_share.urllib.request, "urlopen", fake_urlopen)

    r = skill_share.market_list()

    assert r["ok"] is True
    row = r["skills"][0]
    dumped = json.dumps(row, ensure_ascii=False)
    assert "skill_json" not in row
    assert "skill_md" not in row
    assert "author_email" not in row
    assert "Full skill content" not in dumped
    assert "user@example.com" not in dumped
    assert "SECRET" not in dumped
    assert "C:\\Users" not in dumped
    assert "token=123" not in dumped
    assert row["downloads"] == 3


def test_market_install_normalizes_missing_or_numeric_skill_id(monkeypatch):
    monkeypatch.setenv("XIAOYAN_SITE_URL", "http://site")

    def fake_urlopen(req, timeout=0):
        assert req.full_url.endswith("/api/skills/99/download")
        return _BytesResp(_skill_zip("market_skill_12345678", name="客戶回覆"))

    monkeypatch.setattr(skill_share.urllib.request, "urlopen", fake_urlopen)

    res = skill_share.install_from_market(99)
    assert res.get("ok") is True
    inst = res.get("installed") or {}
    assert inst.get("id") == "market_skill_12345678"
    assert inst.get("name") == "客戶回覆"


def test_market_unreachable_is_honest(monkeypatch):
    monkeypatch.setenv("XIAOYAN_SITE_URL", "http://site")

    def boom(req, timeout=0):
        raise OSError("no route")

    monkeypatch.setattr(skill_share.urllib.request, "urlopen", boom)
    r = skill_share.market_list()
    assert r["ok"] is False and "market_unreachable" in r["reason"]
    assert r["skills"] == []


def test_upload_http_error_reports_status_without_secrets(monkeypatch, tmp_path):
    monkeypatch.setattr(skill_share, "_orb_token", lambda: "SECRET_TOKEN_123")
    monkeypatch.setenv("XIAOYAN_SITE_URL", "http://site")
    (tmp_path / "skill.json").write_text('{"id":"morning","name":"Morning"}', encoding="utf-8")
    (tmp_path / "SKILL.md").write_text("# Morning", encoding="utf-8")

    def fake_urlopen(req, timeout=0):
        raise _http_error(400, {
            "message": "技能資料不完整 Bearer SECRET_TOKEN_123 C:\\Users\\boss\\secret.txt user@example.com"
        })

    monkeypatch.setattr(skill_share.urllib.request, "urlopen", fake_urlopen)
    r = skill_share.upload_skill_dir(str(tmp_path))
    assert r["ok"] is False
    assert r["status"] == 400
    assert r["reason"].startswith("upload_rejected:400:")
    assert "SECRET_TOKEN_123" not in r["reason"]
    assert "user@example.com" not in r["reason"]
    assert "C:\\Users" not in r["reason"]


def test_upload_401_clears_invalid_desktop_token(monkeypatch, tmp_path):
    cleared = []
    monkeypatch.setattr(skill_share, "_orb_token", lambda: "SECRET_TOKEN_123")
    monkeypatch.setattr(skill_share.orb_auth, "clear_token", lambda: cleared.append(True))
    monkeypatch.setenv("XIAOYAN_SITE_URL", "http://site")
    (tmp_path / "skill.json").write_text('{"id":"morning","name":"Morning"}', encoding="utf-8")
    (tmp_path / "SKILL.md").write_text("# Morning", encoding="utf-8")

    def fake_urlopen(req, timeout=0):
        raise _http_error(401, {
            "message": "invalid Bearer SECRET_TOKEN_123 C:\\Users\\boss\\secret.txt user@example.com"
        })

    monkeypatch.setattr(skill_share.urllib.request, "urlopen", fake_urlopen)
    r = skill_share.upload_skill_dir(str(tmp_path))

    assert cleared == [True]
    assert r["ok"] is False
    assert r["status"] == 401
    assert r["reason"].startswith("desktop_token_invalid:401:")
    assert "SECRET_TOKEN_123" not in r["reason"]
    assert "user@example.com" not in r["reason"]
    assert "C:\\Users" not in r["reason"]


def test_market_list_http_error_reports_rejected(monkeypatch):
    monkeypatch.setenv("XIAOYAN_SITE_URL", "http://site")

    def fake_urlopen(req, timeout=0):
        raise _http_error(503, {"error": "市集維護中"})

    monkeypatch.setattr(skill_share.urllib.request, "urlopen", fake_urlopen)
    r = skill_share.market_list()
    assert r == {
        "ok": False,
        "reason": "market_rejected:503:市集維護中",
        "status": 503,
        "skills": [],
    }


def test_fetch_market_skill_http_error_reports_rejected(monkeypatch):
    monkeypatch.setenv("XIAOYAN_SITE_URL", "http://site")

    def fake_urlopen(req, timeout=0):
        raise _http_error(404, {"message": "找不到技能"})

    monkeypatch.setattr(skill_share.urllib.request, "urlopen", fake_urlopen)
    r = skill_share.fetch_market_skill(999)
    assert r == {"ok": False, "reason": "market_rejected:404:找不到技能", "status": 404}


def test_market_url_error_reports_reason(monkeypatch):
    monkeypatch.setenv("XIAOYAN_SITE_URL", "http://site")

    def fake_urlopen(req, timeout=0):
        raise urllib.error.URLError(TimeoutError("timed out"))

    monkeypatch.setattr(skill_share.urllib.request, "urlopen", fake_urlopen)
    r = skill_share.fetch_market_skill(1)
    assert r == {"ok": False, "reason": "market_unreachable:TimeoutError"}


def test_failed_upload_can_be_queued_and_retried(monkeypatch, tmp_path):
    monkeypatch.setattr(skill_share.paths, "DATA_ROOT", tmp_path)
    skill_dir = tmp_path / "draft"
    skill_dir.mkdir()
    (skill_dir / "skill.json").write_text('{"id":"queued","name":"Queued"}', encoding="utf-8")
    (skill_dir / "SKILL.md").write_text("# Queued", encoding="utf-8")

    skill_share._enqueue_upload(str(skill_dir), "upload_unreachable:TimeoutError user@example.com")

    status = skill_share.queued_upload_status()
    assert status["queued"] == 1
    assert "user@example.com" not in json.dumps(status, ensure_ascii=False)

    calls = []
    monkeypatch.setattr(skill_share, "_orb_token", lambda: "TOK")
    monkeypatch.setattr(skill_share, "upload_skill_dir",
                        lambda path: calls.append(path) or {"ok": True, "id": 3})

    out = skill_share.process_upload_queue()

    assert out["ok"] is True
    assert out["uploaded"] == 1
    assert out["remaining"] == 0
    assert calls == [str(skill_dir.resolve())]
    assert skill_share.queued_upload_status()["queued"] == 0


def test_upload_queue_waits_for_login(monkeypatch, tmp_path):
    monkeypatch.setattr(skill_share.paths, "DATA_ROOT", tmp_path)
    skill_dir = tmp_path / "draft"
    skill_dir.mkdir()
    skill_share._enqueue_upload(str(skill_dir), "not_logged_in")
    monkeypatch.setattr(skill_share, "_orb_token", lambda: "")

    out = skill_share.process_upload_queue()

    assert out["ok"] is False
    assert out["reason"] == "not_logged_in"
    assert out["queued"] == 1


def test_upload_queue_drops_missing_drafts(monkeypatch, tmp_path):
    monkeypatch.setattr(skill_share.paths, "DATA_ROOT", tmp_path)
    missing = tmp_path / "missing"
    skill_share._enqueue_upload(str(missing), "upload_unreachable:TimeoutError")
    monkeypatch.setattr(skill_share, "_orb_token", lambda: "TOK")

    out = skill_share.process_upload_queue()

    assert out["dropped"] == 1
    assert out["remaining"] == 0


def test_upload_queue_retry_reports_remaining_reasons(monkeypatch, tmp_path):
    monkeypatch.setattr(skill_share.paths, "DATA_ROOT", tmp_path)
    skill_dir = tmp_path / "draft"
    skill_dir.mkdir()
    (skill_dir / "skill.json").write_text('{"id":"queued","name":"Queued"}', encoding="utf-8")
    (skill_dir / "SKILL.md").write_text("# Queued", encoding="utf-8")
    skill_share._enqueue_upload(str(skill_dir), "upload_unreachable:TimeoutError user@example.com")
    monkeypatch.setattr(skill_share, "_orb_token", lambda: "TOK")
    monkeypatch.setattr(skill_share, "upload_skill_dir",
                        lambda path: {"ok": False, "reason": "upload_unreachable:TimeoutError user@example.com"})

    out = skill_share.process_upload_queue()

    assert out["ok"] is True
    assert out["remaining"] == 1
    assert out["reasons"] == ["upload_unreachable:TimeoutError <email>"]
    assert "user@example.com" not in json.dumps(out, ensure_ascii=False)
