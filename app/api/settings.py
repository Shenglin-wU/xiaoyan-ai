"""Settings API — assistant name, AI provider/key, net toggle, workspaces.

API keys are written to the keystore only; they are never returned. The UI sees
booleans like ai_api_key_set, never the key itself.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.agent.providers.base import capabilities
from app.db import database
from app.logging_setup import get_logger
from app.security import keystore
from app.voice import wake_names

logger = get_logger("app.api.settings")
api = APIRouter(prefix="/api/settings")

DEFAULT_NICK = "小言"
SUPPORTED_PROVIDERS = ("gemini", "openai", "claude")


def _provider() -> str:
    from app.providers import provider_config

    return provider_config.active_provider()


@api.get("")
@api.get("/")
def get_settings(provider: str = "") -> dict:
    """Settings snapshot. With ?provider=X, report THAT provider's key status (so the
    UI can show 已設定/未設定 the moment the dropdown changes, before saving) — this is
    a read-only query and does NOT change the stored current provider."""
    queried = (provider or "").lower().strip()
    use = queried if queried in SUPPORTED_PROVIDERS else _provider()
    return {
        "assistant_nickname": database.get_setting("assistant_nickname", DEFAULT_NICK),
        "user_title": database.get_setting("user_title", ""),  # 小言怎麼稱呼使用者;空=不稱呼
        "ai_provider": use,
        "ai_model": database.get_setting("ai_model", ""),
        "ai_api_key_set": keystore.has_api_key(use),   # per-provider, independent
        "net_enabled": bool(database.get_setting("net_enabled", True)),  # 預設開(隱藏設定;不再讓用戶調)
        "browser_background_mode": _browser_background_on(),  # 獨立後端瀏覽器(背景)
        "workspaces": database.list_workspaces(),
        "capabilities": capabilities(use),
    }


def _browser_background_on() -> bool:
    """True when the effective browser runtime is the independent bundled (background)
    browser rather than driving the user's real Chrome."""
    try:
        from app.browser import runtime_router as rr

        return rr.runtime_mode() == rr.ISOLATED
    except Exception:  # noqa: BLE001
        return False


class StyleRulesRequest(BaseModel):
    rules: str = ""


@api.get("/style-rules")
def get_style_rules() -> dict:
    """The user's natural-language 'how to judge my posts' rules (local, per-machine)."""
    from app.agent import user_rules

    return {"rules": user_rules.get_style_rules()}


@api.post("/style-rules")
def set_style_rules(req: StyleRulesRequest) -> dict:
    from app.agent import user_rules

    return {"ok": True, "rules": user_rules.set_rules(req.rules)}


class AiKeyRequest(BaseModel):
    provider: str = "gemini"
    key: str


@api.post("/ai-key")
def set_ai_key(req: AiKeyRequest) -> dict:
    from app.providers import provider_config

    provider = (req.provider or "").lower().strip()
    if provider not in SUPPORTED_PROVIDERS:
        return {"ok": False, "error": "unsupported_provider"}
    if not (req.key or "").strip():
        raise HTTPException(status_code=400, detail="API 金鑰不能是空白，請貼上完整的金鑰。")
    from app.security import key_format

    # The key out of what was pasted (full-width, invisible spaces, a key inside a
    # sentence); a shape that looks wrong is kept as a hint for when the test fails.
    key, hint = key_format.clean(provider, req.key)
    _KEY_HINTS[provider] = hint
    try:
        previous = keystore.get_api_key(provider)
    except Exception:  # noqa: BLE001 - an unreadable old key is a different key
        previous = None
    try:
        keystore.save_api_key(provider, key)
        try:
            from app.providers import provider_health

            provider_health.forget()          # what was probed was the old key, or none
        except Exception:  # noqa: BLE001
            pass
    except keystore.KeystoreError as e:
        logger.error("saving API key failed: %s", type(e).__name__)
        raise HTTPException(status_code=500,
                            detail="金鑰沒有存成功：這台電腦的安全金鑰儲存區目前無法寫入。") from e
    if previous != key:
        # A free key's spent models, refused models and the models found for the old key
        # say nothing about this one: a key moved to paid billing (or a new free project)
        # would otherwise be walked past models it can call until the marks expired.
        try:
            from app.agent import model_availability

            model_availability.forget_key(provider)
        except Exception:  # noqa: BLE001 - stale verdicts expire on their own
            logger.warning("model verdicts of the old key not cleared")
    if provider == "gemini":
        _learn_whether_free_in_background(key)
    provider_config.select_provider(provider)
    return {"ok": True, "ai_api_key_set": keystore.has_api_key(provider), "ai_provider": provider,
            "key_hint": hint}


def _learn_whether_free_in_background(key: str) -> None:
    """A new key is asked once whether it is a free one (gemini.learn_whether_free), so a
    new user's first sentences already race a silent model; never holds the save up."""
    import threading

    def _ask() -> None:
        try:
            from app.agent.providers import gemini

            logger.info("new gemini key: free tier = %s", gemini.learn_whether_free(key))
        except Exception as e:  # noqa: BLE001 - learned later from the first refusal
            logger.info("new gemini key: tier not learned (%s)", type(e).__name__)

    threading.Thread(target=_ask, name="xiaoyan-key-tier", daemon=True).start()


# The shape hint of the key last saved for each provider, said only when it is refused.
_KEY_HINTS: dict[str, str] = {}


class AiProviderRequest(BaseModel):
    provider: str


@api.post("/ai-provider")
def set_ai_provider(req: AiProviderRequest) -> dict:
    from app.providers import provider_config

    provider = (req.provider or "").lower().strip()
    if provider not in SUPPORTED_PROVIDERS:
        return {"ok": False, "error": "unsupported_provider"}
    provider_config.select_provider(provider)
    return {"ok": True, "ai_provider": provider,
            "ai_api_key_set": keystore.has_api_key(provider)}


@api.delete("/ai-key")
def delete_ai_key(provider: str = "") -> dict:
    """Delete the key for the provider the UI currently shows (?provider=X), not just
    the stored current one — so deleting acts on the family the user selected."""
    p = (provider or "").lower().strip()
    p = p if p in SUPPORTED_PROVIDERS else _provider()
    keystore.delete_api_key(p)
    try:
        from app.providers import provider_health

        provider_health.forget()
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "provider": p, "ai_api_key_set": keystore.has_api_key(p)}


def _classify_test_error(e: Exception, provider: str = "") -> dict:
    """Turn a provider exception into a specific, human message (401 key vs 429 quota
    vs billing vs timeout) instead of a bare exception name."""
    from app.security import key_format

    status = getattr(e, "status_code", None) or getattr(e, "code", None)
    if status is None:
        status = getattr(getattr(e, "response", None), "status_code", None)
    # Google answers a key it does not recognise with 400 API_KEY_INVALID; the reason
    # rides in the error text. 「連線失敗（HTTP 400）」 told the user nothing to do.
    said = key_format.explain(provider, status, f"{getattr(e, 'reason', '')} {e}")
    if said:
        hint = _KEY_HINTS.get(provider, "")
        if hint and ("正確做法" in hint or "不像" in hint):
            # What was pasted is not a key: say what it is and how to copy the real one,
            # not 「wait a minute and try again」, which cannot help.
            if "正確做法" not in hint:
                hint += key_format.HOW_TO_COPY.get(provider, "")
            return {"code": status or "", "message": hint}
        return {"code": status or "", "message": (hint + said) if hint else said}
    msg = str(getattr(e, "message", "") or e).lower()
    name = type(e).__name__.lower()
    if any(k in msg for k in ("credit", "balance", "billing", "quota", "insufficient", "餘額")):
        return {"code": status or "", "message": "餘額不足或額度用罄，請到該服務商後台儲值或確認額度。"}
    if status in (401, 403) or "authenticat" in name or "permission" in name:
        return {"code": status or 401, "message": "API 金鑰錯誤或無效，請確認金鑰與所選服務商相符。"}
    if status == 429 or "ratelimit" in name:
        return {"code": 429, "message": "請求過於頻繁或額度受限（429），請稍後再試或確認額度。"}
    if isinstance(status, int) and status >= 500:
        return {"code": status, "message": f"服務商伺服器錯誤（{status}），請稍後再試。"}
    if any(k in name for k in ("timeout", "connection", "urlerror", "apiconnection")):
        return {"code": "", "message": "逾時或無法連線到服務商，請檢查網路或稍後再試。"}
    if isinstance(status, int):
        return {"code": status, "message": f"連線失敗（HTTP {status}）。"}
    return {"code": "", "message": f"連線失敗（{type(e).__name__}）。"}


def _gemini_models_answer(key: str) -> tuple[int, str]:
    """(HTTP status, Google's error text) of a one-model list read with this key."""
    import urllib.error
    import urllib.request

    from app.providers import http_client_factory

    req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1",
                                 headers={"x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=15, context=http_client_factory.urllib_context()) as resp:
            return int(resp.status), ""
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            detail = ""
        return int(e.code), detail
    except Exception as e:  # noqa: BLE001 - no network is not a bad key
        return 0, type(e).__name__


# A key Google has just made can be refused for a little while (it is still being
# rolled out); a key-shaped paste is asked again over this many seconds.
FRESH_KEY_WAIT = (3, 5, 8, 9)


def _test_gemini_key(provider) -> dict:
    """Does this Gemini key work? Owner, 2026-10-10: 「我只要你保證，使用者複製金鑰就能用」.

    The key itself is checked first, by the model list: it answers in about a second,
    costs no quota and does not depend on any model being free right now. The old
    test asked a model for a reply - a slow or busy free-tier answer (up to 30 s, then
    another model, another 30 s) ran past the orb's wait and a working key was told
    it failed. A key Google has only just created is asked again for ~25 s before it
    is called refused. Once the key is accepted, one short reply is tried; if THAT
    is slow or busy the key still passes (that is Google's load, not the key)."""
    import time

    from app.security import key_format

    key = keystore.get_api_key("gemini") or ""
    looks_like_a_key = not _KEY_HINTS.get("gemini")
    status, detail = _gemini_models_answer(key)
    for wait in FRESH_KEY_WAIT:
        if status == 200 or not looks_like_a_key or not key_format.explain("gemini", status, detail):
            break
        time.sleep(wait)                              # just created: give Google a moment
        status, detail = _gemini_models_answer(key)
    if status == 0:
        return {"ok": False, "provider": "gemini", "code": "",
                "message": "連不到 Google（網路沒通或被擋），金鑰先存好了，網路恢復後就能用。"}
    if status != 200:
        said = key_format.explain("gemini", status, detail)
        hint = _KEY_HINTS.get("gemini", "")
        if hint and ("正確做法" in hint or "不像" in hint):
            if "正確做法" not in hint:
                hint += key_format.HOW_TO_COPY.get("gemini", "")
            message = hint
        elif said:
            message = said
        elif status in (429, 500, 502, 503, 504):
            # The list itself is crowded: the key was not refused.
            return {"ok": True, "provider": "gemini", "degraded": True, "model": provider.model,
                    "message": "金鑰可以用。Google 現在比較忙，剛開始回覆可能會慢一點。"}
        else:
            message = f"Google 沒有接受這把金鑰（HTTP {status}）。"
        return {"ok": False, "provider": "gemini", "code": status, "message": message}
    # The key is good. One short reply, bounded; only a refusal about where the person
    # is (a region Google does not serve) stops it here.
    from app.agent import model_router

    provider.model = model_router.select_model("gemini", model_router.FAST) or provider.model
    provider.TIMEOUT = 15
    try:
        resp = provider.generate(provider.build_initial_messages("回覆「ok」即可。", "ok"), [])
        return {"ok": True, "provider": "gemini", "message": "連線成功", "model": provider.model,
                "sample": (resp.text or "")[:40]}
    except Exception as e:  # noqa: BLE001
        said = key_format.explain("gemini", getattr(e, "code", None), f"{getattr(e, 'reason', '')} {e}")
        if said and "地區" in said:
            return {"ok": False, "provider": "gemini", "code": getattr(e, "code", ""), "message": said}
        return {"ok": True, "provider": "gemini", "degraded": True, "model": provider.model,
                "message": "金鑰可以用。Google 這一刻回覆比較慢（免費金鑰常見），開始用就好。"}


def _retry_on_a_model_the_key_can_call(p: str, provider, error: Exception) -> dict | None:
    from app.agent import model_availability, model_router
    from app.security import key_format

    status = getattr(error, "code", None) or getattr(error, "status_code", None)
    if key_format.explain(p, status, f"{getattr(error, 'reason', '')} {error}"):
        return None                                   # the key itself was refused
    if status not in (400, 404, 429, 500, 502, 503, 504) and not model_availability.looks_retired(error):
        return None
    try:
        if status not in (500, 502, 503, 504):          # busy is not dead
            model_availability.mark_unusable(p, str(provider.model), "key_test_refused")
        model_availability.refresh(p, ("fast",), defaults={
            "fast": model_router.select_model(p, model_router.FAST) or ""})
        model = model_router.select_model(p, model_router.FAST)
        if not model or model == provider.model:
            model = model_router.select_model(p, model_router.VISION) or ""
        if not model or model == provider.model:
            return None
        provider.model = model
        resp = provider.generate(provider.build_initial_messages("回覆「ok」即可。", "ok"), [])
    except Exception:  # noqa: BLE001 - the first error is the one worth explaining
        return None
    return {"ok": True, "provider": p, "message": "連線成功", "model": model,
            "sample": (resp.text or "")[:40]}


class TestKeyRequest(BaseModel):
    provider: str = ""


@api.post("/ai-key/test")
def test_ai_key(req: TestKeyRequest = TestKeyRequest()) -> dict:
    """Test the provider the UI currently shows (req.provider), built from THAT
    provider's stored key — not the DB current — so a not-yet-saved switch tests the
    right family. Returns a specific error code/message on failure."""
    from app.agent.providers.select import build_provider_for

    p = (req.provider or "").lower().strip()
    p = p if p in SUPPORTED_PROVIDERS else _provider()
    provider, reason = build_provider_for(p)
    if provider is None:
        hint = "尚未設定這家的 API 金鑰" if reason == "no_api_key" else reason
        return {"ok": False, "provider": p, "message": hint, "hint": reason}
    if p == "gemini":
        return _test_gemini_key(provider)
    try:
        # The test asks the fast model: it is the one a FREE key can always call (the
        # reasoning tier may not be on the free tier, and the brain falls back to this
        # one on its own when it is not).
        from app.agent import model_router

        fast = model_router.select_model(p, model_router.FAST) if p in ("gemini", "openai", "claude") else ""
        if fast:
            provider.model = fast
        resp = provider.generate(provider.build_initial_messages("回覆「ok」即可。", "ok"), [])
        return {"ok": True, "provider": p, "message": "連線成功", "model": provider.model,
                "sample": (resp.text or "")[:40]}
    except Exception as e:  # noqa: BLE001
        # A refusal that is about the MODEL, not the key (retired, not on this key's
        # tier): find the models this key can really call and try once more, instead
        # of telling a working key it failed.
        retried = _retry_on_a_model_the_key_can_call(p, provider, e)
        if retried is not None:
            return retried
        cls = _classify_test_error(e, p)
        return {"ok": False, "provider": p, "message": cls["message"],
                "code": cls["code"], "hint": type(e).__name__}


class NameRequest(BaseModel):
    name: str


@api.post("/assistant-name")
def set_name(req: NameRequest) -> dict:
    name = wake_names.normalize(req.name, DEFAULT_NICK)
    database.set_setting("assistant_nickname", name)
    from app.voice import runtime as voice_runtime

    voice_runtime.configure(wakeword=name)
    return {"ok": True, "assistant_nickname": name}


class NamePronunciationRequest(BaseModel):
    pronunciation: str


@api.get("/assistant-name/pronunciations")
def get_name_pronunciations() -> dict:
    name = wake_names.configured_name()
    return {
        "assistant_nickname": name,
        "pronunciations": list(wake_names.pronunciations_for(name)),
        "stores_audio": False,
    }


@api.post("/assistant-name/pronunciations")
def add_name_pronunciation(req: NamePronunciationRequest) -> dict:
    name = wake_names.configured_name()
    try:
        values = wake_names.add_pronunciation(req.pronunciation, name=name)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    return {
        "ok": True,
        "assistant_nickname": name,
        "pronunciations": values,
        "stores_audio": False,
    }


class UserTitleRequest(BaseModel):
    title: str = ""


@api.post("/user-title")
def set_user_title(req: UserTitleRequest) -> dict:
    """How 小言 addresses the user (name / 老闆 / blank). Blank = 不稱呼 (the default,
    generic/multi-user). Capped to a short label so it stays a 稱呼, not a sentence."""
    database.set_setting("user_title", (req.title or "").strip()[:40])
    return {"ok": True}


class BrowserModeRequest(BaseModel):
    background: bool = True


@api.post("/browser-mode")
def set_browser_mode(req: BrowserModeRequest) -> dict:
    """Toggle the independent BACKGROUND browser (on) vs driving the user's real Chrome
    (off). Stored as the browser_runtime user override, which takes precedence over the
    launcher env — so this is the real-Chrome retreat."""
    from app.browser import runtime_router as rr

    rr.set_persisted_mode(rr.ISOLATED if req.background else rr.AUTO, explicit=True)
    return {"ok": True, "background": req.background}


class NetRequest(BaseModel):
    enabled: bool


@api.post("/net-enabled")
def set_net(req: NetRequest) -> dict:
    database.set_setting("net_enabled", bool(req.enabled))
    return {"ok": True}


@api.get("/workspaces")
def list_ws() -> dict:
    return {"workspaces": database.list_workspaces()}


class WorkspaceRequest(BaseModel):
    display_name: str
    path: str
    permission_level: str = "organize"


WORKSPACE_LEVELS = ("read_only", "organize", "output")


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _workspace_path_problem(raw: str) -> tuple[Path | None, dict | None]:
    """Validate a folder the owner wants to register. Returns (path, None) when it
    is acceptable, else (None, refusal).

    An empty path used to become "." — the server's working directory, i.e. 小言's
    own install folder — and was stored as a WRITABLE workspace; a relative path
    likewise meant whatever the server's cwd happened to be."""
    from app import paths

    text = (raw or "").strip()
    if not text:
        return None, {"ok": False, "error": "empty_path",
                      "message": "請提供資料夾的完整路徑。"}
    p = Path(text).expanduser()
    if not p.is_absolute():
        return None, {"ok": False, "error": "relative_path",
                      "message": "請提供完整路徑（例如 C:\\Users\\你的名字\\Documents\\工作），"
                                 "不要用相對路徑。"}
    try:
        resolved = p.resolve()
    except OSError:
        resolved = p
    if resolved.parent == resolved:
        return None, {"ok": False, "error": "drive_root",
                      "message": "不能把整個磁碟（例如 C:\\）設成工作資料夾，請選一個裡面的資料夾。"}
    for protected in (paths.PROJECT_ROOT, paths.DATA_ROOT):
        try:
            protected = Path(protected).resolve()
        except OSError:
            protected = Path(protected)
        if _is_within(resolved, protected):
            return None, {"ok": False, "error": "app_folder",
                          "message": "這是小言自己的程式或資料所在的資料夾，不能設成工作資料夾。"}
    return p, None


@api.post("/workspaces")
def add_ws(req: WorkspaceRequest) -> dict:
    from app.agent import safety

    level = req.permission_level if req.permission_level in WORKSPACE_LEVELS else "organize"
    p, refusal = _workspace_path_problem(req.path)
    if refusal is not None:
        return refusal
    # A workspace 小言 may not READ is not half a workspace, it is a trap. A real run
    # proved it: a folder under AppData passed the write boundary (is_forbidden_path
    # said no) but failed the read wall, so a file was created and then could not be
    # read back — the owner saw 「安全機制擋住了」 about a folder they had just authorised.
    # Refusing at registration says which folder and why, once, instead of one
    # confusing failure per later task.
    if safety.is_read_blocked(str(p)):
        return {"ok": False, "error": "read_blocked",
                "message": "這個資料夾在系統保護區裡（例如 AppData、Windows、程式集），"
                           "我不能讀它，所以也不該寫進去。請改用桌面、文件、下載這類一般資料夾。"}
    warning = None if p.exists() else "這個資料夾目前不存在，仍會記錄；使用時請確認路徑。"
    ws_id = database.add_workspace(req.display_name, str(p), level)
    return {"ok": True, "id": ws_id, "permission_level": level, "warning": warning}


@api.delete("/workspaces/{ws_id}")
def del_ws(ws_id: int) -> dict:
    from app.files import known_folders

    gone = next((w for w in database.list_workspaces() if w["id"] == ws_id), None)
    ok = database.delete_workspace(ws_id)
    if ok and gone:
        known_folders.note_declined(gone["path"])     # not registered again at startup
    return {"ok": ok}


@api.post("/workspaces/setup-common")
def setup_common() -> dict:
    from app.files import known_folders

    # 影片 is here because a video to upload to an online editor lives there more
    # often than anywhere, and a file outside every registered folder is refused by
    # the upload boundary -- correctly, but with the most common place missing.
    # Where Windows really keeps each one (OneDrive moves the Desktop to 「OneDrive\桌面」).
    common = [(label, path) for label, name in (("桌面", "Desktop"), ("下載", "Downloads"),
                                                 ("文件", "Documents"), ("圖片", "Pictures"),
                                                 ("影片", "Videos"))
              for path in known_folders.all_places(name)]
    existing = {w["path"] for w in database.list_workspaces()}
    added = 0
    for name, path in common:
        if str(path) not in existing and path.exists():
            database.add_workspace(name, str(path), "organize")
            added += 1
    return {"ok": True, "added": added}
