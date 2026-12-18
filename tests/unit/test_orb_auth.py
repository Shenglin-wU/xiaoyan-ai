import importlib
import json
import socket
import ssl
import urllib.error

from app.orb import auth as orb_auth


def _isolated_auth(monkeypatch, tmp_path):
    monkeypatch.setenv("XIAOYAN_DATA_ROOT", str(tmp_path))
    monkeypatch.delenv("XIAOYAN_ORB_STATE_DIR", raising=False)
    return importlib.reload(orb_auth)


def test_clear_token_preserves_device_id(monkeypatch, tmp_path):
    auth = _isolated_auth(monkeypatch, tmp_path)
    auth._write({
        "token": "secret-token",
        "email": "user@test.dev",
        "device_id": "win-existing",
        "license": {"payload": {"allowed": True}},
        "me": {"email": "user@test.dev"},
    })

    auth.clear_token()

    data = json.loads((tmp_path / "orb_auth.json").read_text(encoding="utf-8"))
    assert data == {"device_id": "win-existing"}


def test_device_id_is_stable_after_clear_token(monkeypatch, tmp_path):
    auth = _isolated_auth(monkeypatch, tmp_path)
    first = auth._device_id()

    auth._write({"token": "secret-token", "device_id": first})
    auth.clear_token()
    second = auth._device_id()

    assert second == first


def test_site_normalizes_www_official_host(monkeypatch, tmp_path):
    monkeypatch.setenv("XIAOYAN_SITE_URL", "https://www.twfzai.com/")
    auth = _isolated_auth(monkeypatch, tmp_path)

    assert auth.SITE == "https://twfzai.com"


def test_persisted_local_development_site_is_ignored(monkeypatch, tmp_path):
    monkeypatch.setenv("XIAOYAN_DATA_ROOT", str(tmp_path))
    monkeypatch.delenv("XIAOYAN_SITE_URL", raising=False)
    (tmp_path / "orb_config.json").write_text(
        json.dumps({"site": "http://127.0.0.1:5000"}),
        encoding="utf-8",
    )

    auth = importlib.reload(orb_auth)

    assert auth.SITE == "https://twfzai.com"


def test_explicit_environment_can_select_local_development_site(monkeypatch, tmp_path):
    monkeypatch.setenv("XIAOYAN_SITE_URL", "http://127.0.0.1:5000/")

    auth = _isolated_auth(monkeypatch, tmp_path)

    assert auth.SITE == "http://127.0.0.1:5000"


def test_login_posts_email_password_to_official_auth(monkeypatch, tmp_path):
    auth = _isolated_auth(monkeypatch, tmp_path)
    captured = {}
    retried = []

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self):
            return json.dumps({
                "ok": True,
                "token": "desktop-token",
                "user": {"email": "boss@example.com", "can_use": True},
                "license": {"allowed": True},
                "device": {"id": "dev-1"},
            }).encode("utf-8")

    def fake_urlopen(req, timeout=0):
        captured["url"] = req.full_url
        captured["timeout"] = timeout
        captured["headers"] = dict(req.header_items())
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return FakeResponse()

    monkeypatch.setattr(auth.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(auth, "_retry_skill_upload_queue_background", lambda: retried.append(True))

    result = auth.login(" boss@example.com ", "p@ss word")

    assert result["ok"] is True
    assert captured["url"] == "https://twfzai.com/api/desktop/auth"
    assert captured["timeout"] == 12
    assert captured["headers"]["Content-type"] == "application/json"
    assert captured["body"]["email"] == "boss@example.com"
    assert captured["body"]["password"] == "p@ss word"
    assert captured["body"]["device_id"].startswith("win-")
    saved = json.loads((tmp_path / "orb_auth.json").read_text(encoding="utf-8"))
    assert saved["token"] == "desktop-token"
    assert saved["email"] == "boss@example.com"
    assert saved["me"]["email"] == "boss@example.com"
    assert retried == [True]


def test_login_returns_official_json_error(monkeypatch, tmp_path):
    auth = _isolated_auth(monkeypatch, tmp_path)
    payload = json.dumps({"ok": False, "message": "Email 或密碼不對"}).encode("utf-8")
    retried = []

    def fake_urlopen(req, timeout=0):
        raise urllib.error.HTTPError(
            req.full_url,
            401,
            "Unauthorized",
            {"Content-Type": "application/json"},
            fp=type("Body", (), {"read": lambda self: payload})(),
        )

    monkeypatch.setattr(auth.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(auth, "_retry_skill_upload_queue_background", lambda: retried.append(True))

    assert auth.login("boss@example.com", "bad") == {"ok": False, "message": "Email 或密碼不對"}
    assert retried == []


def test_login_retries_one_transient_timeout_then_succeeds(monkeypatch, tmp_path):
    auth = _isolated_auth(monkeypatch, tmp_path)
    calls = 0

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self):
            return json.dumps({"ok": False, "message": "帳號尚未建立"}).encode("utf-8")

    def fake_urlopen(req, timeout=0):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise urllib.error.URLError(socket.timeout("timed out"))
        return FakeResponse()

    monkeypatch.setattr(auth.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(auth.time, "sleep", lambda _seconds: None)

    result = auth.login("nobody@example.com", "bad")

    assert calls == 2
    assert result == {"ok": False, "message": "帳號尚未建立"}


def test_login_reports_timeout_and_certificate_failures_precisely(monkeypatch, tmp_path):
    auth = _isolated_auth(monkeypatch, tmp_path)
    monkeypatch.setattr(auth.time, "sleep", lambda _seconds: None)

    monkeypatch.setattr(
        auth.urllib.request,
        "urlopen",
        lambda req, timeout=0: (_ for _ in ()).throw(
            urllib.error.URLError(socket.timeout("timed out"))
        ),
    )
    timeout_result = auth.login("nobody@example.com", "bad")
    assert "逾時" in timeout_result["message"]

    certificate_error = ssl.SSLCertVerificationError(1, "CERTIFICATE_VERIFY_FAILED")
    monkeypatch.setattr(
        auth.urllib.request,
        "urlopen",
        lambda req, timeout=0: (_ for _ in ()).throw(
            urllib.error.URLError(certificate_error)
        ),
    )
    certificate_result = auth.login("nobody@example.com", "bad")
    assert "安全憑證驗證失敗" in certificate_result["message"]


def test_login_state_migrates_from_install_runtime_to_user_state(monkeypatch, tmp_path):
    legacy = tmp_path / "install-runtime"
    state = tmp_path / "user-state"
    legacy.mkdir()
    (legacy / "orb_auth.json").write_text(json.dumps({
        "token": "old-desktop-token",
        "email": "user@example.com",
        "device_id": "win-old-device",
    }), encoding="utf-8")

    monkeypatch.setenv("XIAOYAN_DATA_ROOT", str(legacy))
    monkeypatch.setenv("XIAOYAN_ORB_STATE_DIR", str(state))
    auth = importlib.reload(orb_auth)

    assert auth.stored_token() == "old-desktop-token"
    migrated = json.loads((state / "orb_auth.json").read_text(encoding="utf-8"))
    assert migrated["device_id"] == "win-old-device"
    assert migrated["email"] == "user@example.com"
