"""球端會員登入 + 自備金鑰(BYOK)。

- 登入:憑 email+密碼向官網換一個長期 desktop token,存本機使用者狀態檔。
- 授權:憑 token 讀方案/試用狀態(can_use);推廣期免費會員用到官網給的 free_until,之後要升級。
- 金鑰:BYOK——使用者貼自己的 Gemini 金鑰,存在本機大腦的 OS keystore(經 8800 API,永不外傳)。

官網位址用 XIAOYAN_SITE_URL(預設 twfzai.com;本機測試設 http://127.0.0.1:5000)。
純 urllib,不依賴 requests。
"""
from __future__ import annotations

import json
import os
import platform
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
_LEGACY_DATA = os.environ.get("XIAOYAN_DATA_ROOT") or os.path.join(_ROOT, "runtime")


def _default_user_state_dir() -> str:
    if os.environ.get("XIAOYAN_ORB_STATE_DIR"):
        return os.environ["XIAOYAN_ORB_STATE_DIR"]
    # Tests and portable/dev runs set XIAOYAN_DATA_ROOT; keep that behaviour so
    # isolated runs never write into the real user's AppData.
    if os.environ.get("XIAOYAN_DATA_ROOT"):
        return os.environ["XIAOYAN_DATA_ROOT"]
    base = (os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"))
    return os.path.join(base, "XiaoyanAI", "state")


_DATA = _default_user_state_dir()
_AUTH_FILE = os.path.join(_DATA, "orb_auth.json")
# 金鑰記號:與登入 token 分開存,登出/會員到期都不清——金鑰設一次就永久保存,
# 只用來避免「後端大腦還沒起來」時把已存的金鑰誤判成沒設。
_KEY_FILE = os.path.join(_DATA, "orb_key.json")
_CONFIG_FILE = os.path.join(_DATA, "orb_config.json")
_LEGACY_AUTH_FILE = os.path.join(_LEGACY_DATA, "orb_auth.json")
_LEGACY_KEY_FILE = os.path.join(_LEGACY_DATA, "orb_key.json")
_LEGACY_CONFIG_FILE = os.path.join(_LEGACY_DATA, "orb_config.json")


def _migrate_legacy_file(new_path: str, legacy_path: str) -> None:
    if os.path.abspath(new_path) == os.path.abspath(legacy_path):
        return
    if os.path.exists(new_path) or not os.path.exists(legacy_path):
        return
    try:
        os.makedirs(os.path.dirname(new_path), exist_ok=True)
        with open(legacy_path, "rb") as src, open(new_path, "wb") as dst:
            dst.write(src.read())
        _lock_down(new_path)
    except Exception:  # noqa: BLE001
        pass


def _migrate_legacy_state() -> None:
    # Keeps login/key/site config through installer updates or moving away from
    # install-local runtime. No password is ever stored or migrated.
    _migrate_legacy_file(_AUTH_FILE, _LEGACY_AUTH_FILE)
    _migrate_legacy_file(_KEY_FILE, _LEGACY_KEY_FILE)
    _migrate_legacy_file(_CONFIG_FILE, _LEGACY_CONFIG_FILE)


def _normalize_site(value: str) -> str:
    """Normalize the official website base URL used by the desktop orb.

    The desktop auth endpoint is served on twfzai.com.  Some machines may keep
    an old environment/config value with the www host, which currently returns
    an empty 307 for /api/desktop/auth and makes desktop login look like the
    password was not accepted.  Keep localhost/dev URLs intact.
    """
    v = (value or "").strip().rstrip("/")
    if v.lower() in {"https://www.twfzai.com", "http://www.twfzai.com"}:
        return "https://twfzai.com"
    return v


def _persisted_site_allowed(value: str) -> bool:
    """Only the official host is trusted from update-persistent state.

    Developers can still select localhost or a staging host explicitly through
    XIAOYAN_SITE_URL.  A persisted development URL must not survive into an
    installed production build and silently divert login/relay traffic.
    """
    try:
        parsed = urllib.parse.urlparse(value)
    except Exception:  # noqa: BLE001
        return False
    return parsed.scheme == "https" and (parsed.hostname or "").lower() == "twfzai.com"


def _resolve_site() -> str:
    """官網位址,優先序:環境變數 > 本機設定檔(orb_config.json {"site":...}) > 正式站。
    用設定檔而非只靠環境變數 → 不管球被哪個 python、有沒有設 env 啟動,都讀同一個位址,
    避免『舊球/背景球指向錯站』導致登入一直失敗(使用者回報)。"""
    v = _normalize_site(os.environ.get("XIAOYAN_SITE_URL", ""))
    if v:
        return v
    for path in (_CONFIG_FILE, _LEGACY_CONFIG_FILE):
        try:
            with open(path, encoding="utf-8") as f:
                import json as _json
                s = _normalize_site(_json.load(f).get("site") or "")
                if s and _persisted_site_allowed(s):
                    return s
        except Exception:  # noqa: BLE001
            pass
    return "https://twfzai.com"


SITE = _resolve_site()
BACKEND = "http://127.0.0.1:8800"


def _key_marked() -> bool:
    """本機是否記錄過「已成功存過金鑰」(後端連不到時的可靠回退)。"""
    _migrate_legacy_state()
    try:
        with open(_KEY_FILE, encoding="utf-8") as f:
            return bool(json.load(f).get("saved"))
    except Exception:  # noqa: BLE001
        return False


def _mark_key_saved(saved: bool = True) -> None:
    try:
        os.makedirs(_DATA, exist_ok=True)
        with open(_KEY_FILE, "w", encoding="utf-8") as f:
            json.dump({"saved": bool(saved)}, f)
    except Exception:  # noqa: BLE001
        pass


def _read() -> dict:
    _migrate_legacy_state()
    try:
        with open(_AUTH_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def _write(d: dict) -> None:
    try:
        os.makedirs(_DATA, exist_ok=True)
        with open(_AUTH_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f)
        _lock_down(_AUTH_FILE)   # 只有本使用者能讀(token 不給同機其他帳號看)
    except Exception:  # noqa: BLE001
        pass


def _device_id() -> str:
    d = _read()
    did = (d.get("device_id") or "").strip()
    if did:
        return did
    did = "win-" + uuid.uuid4().hex
    d["device_id"] = did
    _write(d)
    return did


def _device_name() -> str:
    try:
        return platform.node() or "Xiaoyan PC"
    except Exception:  # noqa: BLE001
        return "Xiaoyan PC"


def _lock_down(path: str) -> None:
    """把 token 檔設成只有目前使用者可讀寫(降低同機外洩)。best-effort、失敗不影響功能。"""
    try:
        import sys

        if sys.platform == "win32":
            import getpass
            import subprocess

            user = getpass.getuser()
            # 移除繼承 + 只給本人完整權限
            subprocess.run(["icacls", path, "/inheritance:r", "/grant:r", f"{user}:F"],
                           capture_output=True, creationflags=0x08000000)
        else:
            import stat

            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)   # 0600
    except Exception:  # noqa: BLE001
        pass


def stored_token() -> str:
    return _read().get("token", "")


def stored_email() -> str:
    return _read().get("email", "")


def _retry_skill_upload_queue_background() -> None:
    """Retry user-taught skill uploads after a successful desktop login.

    This keeps login fast and avoids importing the agent layer at module import
    time, which would create a circular dependency through skill_share -> auth.
    """
    def _work() -> None:
        try:
            from app.agent import skill_share
            skill_share.process_upload_queue(limit=10)
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=_work, daemon=True).start()


def clear_token() -> None:
    """登出:清掉本機 token(官網端也會 revoke,見 logout())。"""
    did = (_read().get("device_id") or "").strip()
    _write({"device_id": did} if did else {})


def _login_transport_message(error: BaseException) -> str:
    reason = error.reason if isinstance(error, urllib.error.URLError) else error
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return "連線官網逾時，請確認網路穩定後再試一次"
    if isinstance(reason, ssl.SSLCertVerificationError) or (
            isinstance(reason, ssl.SSLError) and "CERTIFICATE_VERIFY_FAILED" in str(reason)):
        return "官網安全憑證驗證失敗，請檢查電腦日期時間或防毒軟體的 HTTPS 掃描設定"
    if isinstance(reason, socket.gaierror):
        return "找不到官網位址，請檢查 DNS 或網路連線"
    return "連不到官網，請檢查網路、防火牆或防毒軟體設定"


def login(email: str, password: str, totp_code: str = "") -> dict:
    """email+密碼 → 官網換 token。成功則存本機。回 {ok, user?, message?}。"""
    email = (email or "").strip()
    password = password or ""
    body = json.dumps({"email": email, "password": password,
                       "totp_code": (totp_code or "").strip(),
                       "device_id": _device_id(), "device_name": _device_name()}).encode()
    for attempt in range(2):
        try:
            req = urllib.request.Request(SITE + "/api/desktop/auth", data=body,
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=12) as r:
                d = json.loads(r.read().decode("utf-8"))
            if d.get("ok") and d.get("token"):
                _write({"token": d["token"], "email": email, "device_id": _device_id(),
                        "license": d.get("license") or {}, "device": d.get("device") or {}})
                if d.get("user"):
                    _cache_me(d["user"])   # 立刻同步身分(role/plan/name),不必等下次 fetch_me
                _retry_skill_upload_queue_background()
            return d
        except urllib.error.HTTPError as e:
            try:
                return json.loads(e.read().decode("utf-8"))
            except Exception:  # noqa: BLE001
                return {"ok": False, "message": "登入失敗"}
        except (urllib.error.URLError, TimeoutError, socket.timeout) as exc:
            if attempt == 0:
                time.sleep(0.35)
                continue
            return {"ok": False, "message": _login_transport_message(exc)}
        except Exception:  # noqa: BLE001
            return {"ok": False, "message": "連不到官網，請檢查網路、防火牆或防毒軟體設定"}
    return {"ok": False, "message": "連不到官網，請稍後再試"}


def logout() -> None:
    """通知官網 revoke 這個 token,再清本機。"""
    tok = stored_token()
    if tok:
        try:
            body = json.dumps({"token": tok}).encode()
            urllib.request.urlopen(urllib.request.Request(
                SITE + "/api/desktop/logout", data=body,
                headers={"Content-Type": "application/json"}), timeout=8)
        except Exception:  # noqa: BLE001
            pass
    clear_token()


def _cache_me(u: dict) -> None:
    d = _read()
    d["me"] = u
    _write(d)


def _cache_license(payload: dict) -> None:
    d = _read()
    if payload:
        d["license"] = payload
    _write(d)


def _cached_me() -> dict:
    return _read().get("me") or {}


def role() -> str:
    """目前登入帳號的角色(同步自官網):user/support/admin/super_admin。"""
    return (_cached_me().get("role") or "user")


def role_label() -> str:
    return _cached_me().get("role_label") or "用戶"


def is_staff() -> bool:
    """客服/管理員/超管——球上顯示身分並給後台入口。"""
    return bool(_cached_me().get("is_staff"))


def user_name() -> str:
    return _cached_me().get("name") or ""


def user_email() -> str:
    return _cached_me().get("email") or stored_email()


def fetch_me() -> dict:
    """憑存的 token 拿 public_user。登入一次就一直用——回:
      {ok:True, user}      線上驗證通過(順便快取方案)
      {ok:False, offline:True, user}  有 token 但連不到官網 → 離線寬限,放行(用上次快取)
      {ok:False}           沒 token / token 失效(401,已清掉)→ 要登入
    """
    tok = stored_token()
    if not tok:
        return {"ok": False}
    try:
        req = urllib.request.Request(SITE + "/api/desktop/me",
                                     headers={"Authorization": "Bearer " + tok})
        with urllib.request.urlopen(req, timeout=10) as r:
            d = json.loads(r.read().decode("utf-8"))
        if d.get("ok") and d.get("user"):
            _cache_me(d["user"])
            _cache_license(d.get("license") or {})
            return {"ok": True, "user": d["user"]}
        return {"ok": False}
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            clear_token()          # token 真的失效 → 清掉,要重登
            return {"ok": False}
        return {"ok": False, "offline": True, "user": _cached_me()}
    except Exception:  # noqa: BLE001 — 網路問題 → 離線寬限,有 token 就放行
        return {"ok": False, "offline": True, "user": _cached_me()}


def send_feedback(body: str, app_version: str = "") -> dict:
    """意見回饋 → 官網(進客服收件匣,並寄到開發者信箱)。回 {ok, message}。

    用登入的帳號送,開發者才能回覆;沒登入就誠實說要先登入。"""
    tok = stored_token()
    if not tok:
        return {"ok": False, "message": "請先登入小言，再送出回饋。"}
    data = json.dumps({"body": body, "app_version": app_version}).encode("utf-8")
    req = urllib.request.Request(SITE + "/api/desktop/feedback", data=data, method="POST",
                                 headers={"Authorization": "Bearer " + tok,
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            d = json.loads(r.read().decode("utf-8"))
        return {"ok": bool(d.get("ok")), "message": d.get("message") or ""}
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("message") or ""
        except Exception:  # noqa: BLE001
            msg = ""
        if e.code == 401:
            msg = msg or "登入已過期，請重新登入小言再送出。"
        return {"ok": False, "message": msg or f"官網暫時無法接收（{e.code}），請稍後再試。"}
    except Exception:  # noqa: BLE001 - offline / DNS / TLS
        return {"ok": False, "message": "連不上官網，請確認網路後再送一次。"}


def latest_version() -> dict:
    """問官網目前最新版本(自動更新提醒用)。回 {version, download_url, notes} 或 {}。"""
    try:
        with urllib.request.urlopen(SITE + "/api/version", timeout=8) as r:
            d = json.loads(r.read().decode("utf-8"))
        return d if d.get("ok") else {}
    except Exception:  # noqa: BLE001
        return {}


def has_key() -> bool:
    """本機是否已設 Gemini 金鑰(問大腦;金鑰本身永不回傳,只回 bool)。

    金鑰存在本機大腦的 keystore,設一次就永久保存。此處只在「後端明確回答沒有」時
    才判定沒金鑰;若後端還沒起來/逾時,退回本機記號(設過就當有),避免每次開機都被
    誤要求重設金鑰。"""
    try:
        # Without a provider the brain answers about the one that is SELECTED. Asking
        # about gemini specifically meant that an owner who set an OpenAI key was
        # asked for a Gemini key again on every launch.
        with urllib.request.urlopen(BACKEND + "/api/settings", timeout=5) as r:
            v = bool(json.loads(r.read().decode("utf-8")).get("ai_api_key_set"))
        _mark_key_saved(v)          # 後端是唯一真相,順手同步本機記號
        return v
    except Exception:  # noqa: BLE001 — 後端連不到 → 別誤判沒金鑰,用本機記號回退
        return _key_marked()


def test_key(provider: str = "gemini") -> dict:
    """Ask the brain to make one real call with the stored key.

    save_key only ever checked that the HTTP request to store it succeeded, so a
    mistyped or revoked key was saved, the onboarding closed, and the failure
    surfaced on the buyer's FIRST question as 「Gemini 連線暫時不可用」 - a
    message that reads like Google is down. Telling them while the box is still
    open is the difference between a typo and a refund."""
    try:
        body = json.dumps({"provider": provider}).encode()
        req = urllib.request.Request(BACKEND + "/api/settings/ai-key/test", data=body,
                                     headers={"Content-Type": "application/json"})
        # The brain may wait for a key Google has only just made (up to ~25 s) and then
        # for one short reply; 30 s ran out on slow free-tier answers and told a
        # working key 「沒能驗證金鑰（TimeoutError）」.
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"沒能驗證金鑰（{type(exc).__name__}）"}


def current_provider() -> str:
    """Which brain is selected right now (empty when the backend is not up)."""
    try:
        with urllib.request.urlopen(BACKEND + "/api/settings", timeout=5) as r:
            return str(json.loads(r.read().decode("utf-8")).get("ai_provider") or "")
    except Exception:  # noqa: BLE001
        return ""


def select_provider(provider: str) -> bool:
    """Make this the brain that answers. 「更換金鑰這部份不要指定只有 gemini」."""
    provider = (provider or "").strip().lower()
    if not provider:
        return False
    try:
        body = json.dumps({"provider": provider}).encode()
        req = urllib.request.Request(BACKEND + "/api/settings/ai-provider", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return bool(json.loads(r.read().decode("utf-8")).get("ok"))
    except Exception:  # noqa: BLE001
        return False


def save_key(key: str, provider: str = "gemini") -> bool:
    """把使用者自備的金鑰存進本機 keystore(經大腦 API)。"""
    key = (key or "").strip()
    provider = (provider or "gemini").strip().lower()
    if not key:
        return False
    try:
        body = json.dumps({"provider": provider, "key": key}).encode()
        req = urllib.request.Request(BACKEND + "/api/settings/ai-key", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            ok = bool(json.loads(r.read().decode("utf-8")).get("ok"))
        if ok:
            _mark_key_saved(True)   # 存成功 → 記在本機,之後開機不再誤要求重設
        return ok
    except Exception:  # noqa: BLE001
        return False
