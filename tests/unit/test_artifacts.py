"""Phase 2 (Slice 4B) Artifact store tests: model, store, tokens, permissions."""

import time

from app.artifacts import model, permissions, service, store


def test_create_text_and_get():
    a = service.create_text("task-1", "note.txt", "你好世界", type=model.TEXT)
    assert a.size > 0 and a.type == model.TEXT
    got = service.get(a.artifact_id)
    assert got is not None and got.name == "note.txt"


def test_public_view_hides_local_path_and_adds_token_urls():
    a = service.create_from_bytes("task-2", "pic.png", b"\x89PNG\r\n", type=model.IMAGE,
                                  mime_type="image/png")
    pub = service.public_view(a)
    assert "local_path" not in pub
    assert pub["download_url"].startswith(f"/api/artifacts/{a.artifact_id}/download?token=")
    assert pub["preview_url"]  # images are previewable


def test_token_roundtrip_and_expiry():
    a = service.create_text("task-3", "x.txt", "hi")
    tok = permissions.make_token(a.artifact_id, ttl_s=600)
    assert permissions.verify_token(a.artifact_id, tok)["valid"] is True
    # wrong artifact id fails
    assert permissions.verify_token("art_other", tok)["valid"] is False
    # expired token fails
    old = permissions.make_token(a.artifact_id, ttl_s=-5)
    assert permissions.verify_token(a.artifact_id, old)["reason"] == "expired"
    # tampered signature fails
    import base64
    raw = base64.urlsafe_b64decode(tok).decode()
    aid, exp, _sig = raw.rsplit(":", 2)
    forged = base64.urlsafe_b64encode(f"{aid}:{exp}:deadbeef".encode()).decode()
    assert permissions.verify_token(a.artifact_id, forged)["valid"] is False


def test_download_gate_requires_valid_token():
    a = service.create_text("task-4", "d.txt", "data")
    bad = service.open_for_download(a.artifact_id, "garbage")
    assert bad["ok"] is False
    good_tok = permissions.make_token(a.artifact_id)
    ok = service.open_for_download(a.artifact_id, good_tok)
    assert ok["ok"] is True and ok["path"].endswith("d.txt")


def test_sensitive_artifact_gets_no_public_link():
    a = service.create_text("task-5", "secret.txt", "ssn", sensitive=True)
    assert permissions.can_emit_public_url(a) is False
    # device allow-list: a restricted artifact is only for listed devices
    a2 = service.create_text("task-5b", "r.txt", "x")
    a2.allowed_devices = ["mobile-123"]
    assert permissions.device_allowed(a2, "mobile-123") is True
    assert permissions.device_allowed(a2, "other") is False


def test_list_for_task_and_cleanup_expired():
    service.create_text("task-6", "a.txt", "1")
    service.create_text("task-6", "b.txt", "2", ttl_s=-1)  # already expired
    arts = service.list_for_task("task-6")
    assert len(arts) >= 2
    res = service.cleanup_expired()
    assert res["count"] >= 1
    # the non-expired one survives
    names = [a.name for a in service.list_for_task("task-6")]
    assert "a.txt" in names


def test_register_existing_indexes_without_copy(tmp_path):
    from app import paths

    # a screenshot in its LEGIT location (under ARTIFACTS_PATH) is indexed in place
    paths.SCREENSHOTS_PATH.mkdir(parents=True, exist_ok=True)
    p = paths.SCREENSHOTS_PATH / "shot.png"
    p.write_bytes(b"\x89PNG\r\nshot")
    a = service.register_screenshot("task-7", str(p))
    assert a is not None and a.type == model.SCREENSHOT
    assert a.local_path == str(p.resolve())  # referenced in place, not copied


def test_register_existing_refuses_files_outside_allowed_roots(tmp_path):
    """安全:不在 artifact/uploads/workspace 內的檔(或密鑰/.env)不得被索引成可下載 artifact。"""
    from app import paths
    from app.artifacts import store

    outside = tmp_path / "anything.png"           # arbitrary path outside the allowed roots
    outside.write_bytes(b"\x89PNGxx")
    assert store.register_existing("t", str(outside)) is None

    secret = paths.SECRETS_ROOT / "leak.png"      # inside a FORBIDDEN root
    secret.parent.mkdir(parents=True, exist_ok=True)
    secret.write_bytes(b"\x89PNGyy")
    assert store.register_existing("t", str(secret)) is None


def test_url_artifact():
    a = service.create_url("task-8", "preview", "http://127.0.0.1:8800/preview")
    pub = service.public_view(a)
    assert pub["type"] == model.URL and pub["url_value"].endswith("/preview")


def test_a_film_just_saved_to_an_everyday_folder_gets_its_link(monkeypatch, tmp_path):
    """Every film and cover saved to the owner's Desktop\剪影片 was refused (「outside
    allowed roots」): where 小言 may save a new file it may hand it back - only a file
    written in the last hour, never in 小言's own project tree."""
    import os
    import time as _t

    from app.artifacts import store
    from app.files import workspace_policy

    film = tmp_path / "尾牙精華.mp4"
    film.write_bytes(b"x" * 16)
    monkeypatch.setattr(workspace_policy, "can_create_new", lambda p: True)
    monkeypatch.setattr("app.paths.PROJECT_ROOT", tmp_path / "not-here")
    assert store.register_existing("t", str(film), made_here=True) is not None
    assert store.register_existing("t", str(film)) is None          # not made here (a download)
    old = _t.time() - 7200
    os.utime(film, (old, old))
    assert store.register_existing("t", str(film), made_here=True) is None   # an older file
