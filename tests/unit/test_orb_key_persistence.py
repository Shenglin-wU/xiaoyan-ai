"""金鑰設一次就好、過期也留著:orb auth.has_key 的持久化與離線回退。

使用者回報「每次都要我重設金鑰」。根因:has_key() 一連不到本機大腦(開機大腦還沒起來
/逾時)就回 False,把已存的金鑰誤判成沒設。這裡鎖住修正後的行為:
  - save_key 成功 → 本機記號 saved=True
  - 後端連不到 → has_key 用本機記號回退(設過就當有),不再誤要求重設
  - 後端明確回答沒金鑰 → has_key False(並清掉記號)
  - 登出(clear_token)不清金鑰記號 → 過期/重登金鑰仍在
"""
from __future__ import annotations

import io
import json

import app.orb.auth as auth


def _fake_resp(payload: dict):
    return io.BytesIO(json.dumps(payload).encode("utf-8"))


def _reset_marker():
    auth._mark_key_saved(False)


def test_save_key_marks_local_and_survives_backend_outage(monkeypatch):
    _reset_marker()
    # 存金鑰:後端回 ok=True
    monkeypatch.setattr(auth.urllib.request, "urlopen",
                        lambda *a, **k: _fake_resp({"ok": True}))
    assert auth.save_key("AIzaTESTKEY") is True
    assert auth._key_marked() is True

    # 之後開機,後端還沒起來 → urlopen 直接爆 → 不該誤判沒金鑰
    def boom(*a, **k):
        raise OSError("brain not ready")

    monkeypatch.setattr(auth.urllib.request, "urlopen", boom)
    assert auth.has_key() is True          # 用本機記號回退,不再逼使用者重設


def test_backend_says_no_key_returns_false_and_clears_mark(monkeypatch):
    auth._mark_key_saved(True)
    monkeypatch.setattr(auth.urllib.request, "urlopen",
                        lambda *a, **k: _fake_resp({"ai_api_key_set": False}))
    assert auth.has_key() is False
    assert auth._key_marked() is False     # 後端是唯一真相,同步清掉記號


def test_backend_confirms_key_sets_mark(monkeypatch):
    _reset_marker()
    monkeypatch.setattr(auth.urllib.request, "urlopen",
                        lambda *a, **k: _fake_resp({"ai_api_key_set": True}))
    assert auth.has_key() is True
    assert auth._key_marked() is True


def test_logout_keeps_key_marker(monkeypatch):
    """登出/會員到期清 token,但金鑰記號要留著——金鑰設一次就好。"""
    auth._mark_key_saved(True)
    auth._write({"token": "t", "email": "a@b.c"})
    auth.clear_token()                     # 登出/到期路徑
    assert auth.stored_token() == ""       # token 清了
    assert auth._key_marked() is True      # 金鑰記號還在
