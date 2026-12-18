"""安全強化回歸測試:上傳來源白名單、簽章密鑰非路徑派生、token 不可被路徑偽造。"""
from __future__ import annotations

import hashlib

from app import paths
from app.agent import safety


# ── A) 瀏覽器上傳來源白名單 ──────────────────────────────────
def test_upload_source_allows_image_under_artifacts():
    paths.ARTIFACTS_PATH.mkdir(parents=True, exist_ok=True)
    p = paths.ARTIFACTS_PATH / "pic.png"
    p.write_bytes(b"\x89PNG")
    ok, why = safety.upload_source_allowed(str(p))
    assert ok and why == "ok"


def test_upload_source_rejects_secrets_and_outside(tmp_path):
    # 密鑰/.env → forbidden
    env = tmp_path / ".env"
    env.write_text("SECRET=1", encoding="utf-8")
    assert safety.upload_source_allowed(str(env))[0] is False
    key = tmp_path / "id.key"
    key.write_bytes(b"x")
    assert safety.upload_source_allowed(str(key))[0] is False
    # workspace 外的任意圖片 → 拒絕
    outside = tmp_path / "any.png"
    outside.write_bytes(b"\x89PNG")
    ok, why = safety.upload_source_allowed(str(outside))
    assert ok is False and why == "outside_allowed_roots"
    # 非圖片(即使在 artifacts) → 拒絕
    paths.ARTIFACTS_PATH.mkdir(parents=True, exist_ok=True)
    txt = paths.ARTIFACTS_PATH / "notes.txt"
    txt.write_text("hi", encoding="utf-8")
    assert safety.upload_source_allowed(str(txt))[1] == "not_an_image"


# ── C) 簽章密鑰是高熵、不是安裝路徑派生的 ────────────────────
def test_app_secret_is_stable_and_not_path_derived():
    from app.security import keystore

    s1 = keystore.get_or_create_app_secret()
    s2 = keystore.get_or_create_app_secret()
    assert s1 == s2 and len(s1) >= 32
    path_derived = hashlib.sha256(str(paths.DATABASE_PATH).encode("utf-8")).hexdigest()
    assert s1 != path_derived                     # 不再用路徑 hash


def test_mobile_and_artifact_secrets_not_forgeable_from_path():
    from app.artifacts import permissions
    from app.mobile import auth as mauth

    path_derived = hashlib.sha256(str(paths.DATABASE_PATH).encode("utf-8")).hexdigest().encode("utf-8")
    assert mauth._secret() != path_derived
    assert permissions._secret() != path_derived
    # domain separation: 手機與 artifact 用不同的有效密鑰
    assert mauth._secret() != permissions._secret()


def test_artifact_token_rejects_forged_signature():
    from app.artifacts import permissions

    tok = permissions.make_token("art-1", ttl_s=60)
    assert permissions.verify_token("art-1", tok)["valid"] is True
    # 用錯的 artifact id 或亂改簽章都要失敗
    assert permissions.verify_token("art-2", tok)["valid"] is False
    assert permissions.verify_token("art-1", tok[:-4] + "0000")["valid"] is False
