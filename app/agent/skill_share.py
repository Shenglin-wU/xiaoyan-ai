"""技能分享:把本機教會的技能『上傳』官網市集,以及把市集技能『安裝』到本機。

- 上傳:讀球端登入 token + 官網位址(env / orb_config.json),
  帶 token POST 到 /api/skills。沒登入官網就安靜略過(不報錯、不擋教技能)。
- 安裝:把下載的 skill.json + SKILL.md 寫成本機 skill 目錄,交給 app.skills.store 安裝。
純 urllib,不依賴 requests。
"""
from __future__ import annotations

import json
import hashlib
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from app import paths
from app.orb import auth as orb_auth
from app.logging_setup import get_logger

logger = get_logger("app.agent.skill_share")
_LOCAL_SKILL_ID_RE = re.compile(r"^[a-z][a-z0-9_\-]{2,63}$")
_QUEUE_LOCK = threading.Lock()
_QUEUE_MAX = 100
_SENSITIVE_REPLACEMENTS = [
    (re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+", re.I), "Bearer <redacted>"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "<email>"),
    (re.compile(r"[A-Za-z]:\\[^\s\"']+"), "<path>"),
    (re.compile(r"(https?://[^\s?]+)\?[^\s\"']+"), r"\1?<redacted>"),
]
_MARKET_LIST_ALLOWED_KEYS = {
    "id", "skill_id", "name", "description", "version", "author_name",
    "downloads", "download_count", "updated_at", "created_at", "category",
    "tags", "rating", "verified",
}


def _orb_token() -> str:
    return orb_auth.stored_token()


def _site() -> str:
    v = os.environ.get("XIAOYAN_SITE_URL", "").strip()
    if v:
        return v.rstrip("/")
    return orb_auth.SITE


def _queue_path() -> Path:
    return paths.DATA_ROOT / "skill_upload_queue.json"


def _clean_detail(value: object, *, default: str = "http_error") -> str:
    text = str(value or default).strip() or default
    text = re.sub(r"\s+", " ", text)
    for pattern, repl in _SENSITIVE_REPLACEMENTS:
        text = pattern.sub(repl, text)
    return text[:160]


def _http_error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read().decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        raw = ""
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                for key in ("message", "error", "reason", "detail"):
                    if data.get(key):
                        return _clean_detail(data.get(key))
        except Exception:  # noqa: BLE001
            pass
    return _clean_detail(getattr(exc, "reason", "") or getattr(exc, "msg", "") or "http_error")


def _url_error_reason(exc: urllib.error.URLError) -> str:
    reason = getattr(exc, "reason", None)
    if isinstance(reason, BaseException):
        return type(reason).__name__
    if reason:
        return _clean_detail(reason, default="url_error")
    return "url_error"


def _public_market_skill(row: object) -> dict:
    """Return a marketplace list row safe for desktop UI and diagnostics.

    Full skill_json / SKILL.md content is fetched only from the detail endpoint
    when the user installs a skill. The list should stay light and free of
    emails, tokens, local paths, and accidental large payloads.
    """
    if not isinstance(row, dict):
        return {}
    out: dict = {}
    for key in _MARKET_LIST_ALLOWED_KEYS:
        if key not in row:
            continue
        value = row.get(key)
        if isinstance(value, str):
            out[key] = _clean_detail(value, default="")
        elif isinstance(value, (int, float, bool)) or value is None:
            out[key] = value
        elif isinstance(value, list):
            out[key] = [_clean_detail(v, default="") for v in value[:12]]
    return out


def _read_queue() -> list[dict]:
    path = _queue_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(data, list):
        return []
    return [row for row in data if isinstance(row, dict)]


def _write_queue(rows: list[dict]) -> None:
    paths.ensure_dirs()
    _queue_path().write_text(
        json.dumps(rows[-_QUEUE_MAX:], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _enqueue_upload(skill_dir: str, reason: str) -> None:
    """Persist a retryable upload intent without tokens, email, or skill content."""
    skill_path = str(Path(skill_dir).resolve())
    now = time.time()
    clean_reason = _clean_detail(reason, default="upload_failed")
    with _QUEUE_LOCK:
        rows = _read_queue()
        for row in rows:
            if row.get("skill_dir") == skill_path:
                row["retry_count"] = int(row.get("retry_count") or 0) + 1
                row["last_reason"] = clean_reason
                row["updated_at"] = now
                _write_queue(rows)
                return
        rows.append({
            "skill_dir": skill_path,
            "created_at": now,
            "updated_at": now,
            "retry_count": 0,
            "last_reason": clean_reason,
        })
        _write_queue(rows)


def queued_upload_status() -> dict:
    """Privacy-safe queue summary for diagnostics/UI."""
    with _QUEUE_LOCK:
        rows = _read_queue()
    return {
        "ok": True,
        "queued": len(rows),
        "reasons": sorted({str(row.get("last_reason") or "")[:80]
                           for row in rows if row.get("last_reason")}),
        "privacy": "counts_and_reason_codes_only_no_token_no_skill_content",
    }


def signed_in_to_the_site() -> bool:
    """Is there a site login to publish under?

    Callers need this BEFORE they promise anything. Publishing is best-effort and
    queued, so the upload itself cannot answer in time -- and 「我放上去了。別人也能
    在官網技能市集找到它」 was being said to people who were not logged in, whose
    skill therefore sat in the retry queue and reached the market never.
    """
    return bool(_orb_token())


def upload_skill_dir(skill_dir: str) -> dict:
    """讀技能目錄的 skill.json + SKILL.md,帶球的 token 上傳官網市集。回 {ok,...}。
    沒登入官網 → {ok:False, reason:'not_logged_in'}(安靜略過,不影響教技能)。"""
    token = _orb_token()
    if not token:
        return {"ok": False, "reason": "not_logged_in"}
    try:
        p = Path(skill_dir)
        manifest = json.loads((p / "skill.json").read_text(encoding="utf-8"))
        md = (p / "SKILL.md").read_text(encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"read_failed:{type(e).__name__}"}
    body = json.dumps({
        "skill_id": str(manifest.get("id") or p.name),
        "name": str(manifest.get("name") or manifest.get("id") or p.name),
        "description": str(manifest.get("description") or ""),
        "skill_json": json.dumps(manifest, ensure_ascii=False),
        "skill_md": md,
    }).encode("utf-8")
    try:
        req = urllib.request.Request(
            _site() + "/api/skills", data=body, method="POST",
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + token})
        with urllib.request.urlopen(req, timeout=12) as r:
            d = json.loads(r.read().decode("utf-8"))
        logger.info("skill uploaded to market dir=%s -> %s", skill_dir, d)
        return d
    except urllib.error.HTTPError as e:
        detail = _http_error_detail(e)
        logger.info("skill upload rejected status=%s reason=%s", e.code, detail)
        if int(e.code) in {401, 403}:
            try:
                orb_auth.clear_token()
            except Exception:  # noqa: BLE001
                pass
            return {"ok": False, "reason": f"desktop_token_invalid:{e.code}:{detail}", "status": int(e.code)}
        return {"ok": False, "reason": f"upload_rejected:{e.code}:{detail}", "status": int(e.code)}
    except urllib.error.URLError as e:
        reason = _url_error_reason(e)
        logger.info("skill upload unreachable reason=%s", reason)
        return {"ok": False, "reason": f"upload_unreachable:{reason}"}
    except Exception as e:  # noqa: BLE001
        logger.info("skill upload skipped (%s)", type(e).__name__)
        return {"ok": False, "reason": f"upload_failed:{type(e).__name__}"}


def process_upload_queue(limit: int = 5) -> dict:
    """Retry pending user-taught skill uploads.

    This is best-effort and privacy-safe: it reports only counts/reason codes.
    Missing draft folders are dropped because they can never upload correctly.
    """
    if not _orb_token():
        status = queued_upload_status()
        return {**status, "ok": False, "reason": "not_logged_in"}
    try:
        max_items = max(1, int(limit or 5))
    except (TypeError, ValueError):
        max_items = 5
    with _QUEUE_LOCK:
        rows = _read_queue()
    if not rows:
        return {"ok": True, "processed": 0, "uploaded": 0, "remaining": 0}
    kept: list[dict] = []
    processed = uploaded = dropped = 0
    for row in rows:
        skill_dir = str(row.get("skill_dir") or "")
        if processed >= max_items:
            kept.append(row)
            continue
        processed += 1
        if not skill_dir or not Path(skill_dir).is_dir():
            dropped += 1
            continue
        res = upload_skill_dir(skill_dir)
        if res.get("ok"):
            uploaded += 1
            continue
        reason = str(res.get("reason") or "upload_failed")
        if reason.startswith("read_failed:"):
            dropped += 1
            continue
        row["retry_count"] = int(row.get("retry_count") or 0) + 1
        row["last_reason"] = _clean_detail(reason, default="upload_failed")
        row["updated_at"] = time.time()
        kept.append(row)
    with _QUEUE_LOCK:
        _write_queue(kept)
    status = queued_upload_status()
    return {
        "ok": True,
        "processed": processed,
        "uploaded": uploaded,
        "dropped": dropped,
        "remaining": len(kept),
        "reasons": status.get("reasons") or [],
        "privacy": "counts_only_no_token_no_skill_content",
    }


def market_list(limit: int = 200) -> dict:
    """從官網技能市集抓公開技能清單(給球的市集面板顯示)。回 {ok, skills:[...]}。"""
    try:
        req = urllib.request.Request(_site() + "/api/skills", method="GET")
        with urllib.request.urlopen(req, timeout=12) as r:
            d = json.loads(r.read().decode("utf-8"))
        skills = d.get("skills") or []
        safe = [_public_market_skill(row) for row in skills[: max(1, int(limit or 200))]]
        return {"ok": True, "skills": [row for row in safe if row]}
    except urllib.error.HTTPError as e:
        detail = _http_error_detail(e)
        return {"ok": False, "reason": f"market_rejected:{e.code}:{detail}", "status": int(e.code), "skills": []}
    except urllib.error.URLError as e:
        return {"ok": False, "reason": f"market_unreachable:{_url_error_reason(e)}", "skills": []}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"market_unreachable:{type(e).__name__}", "skills": []}


def fetch_market_skill(sid: int | str) -> dict:
    """抓官網某個技能的完整內容(含 skill_md / skill_json)。回官網的 {ok, skill:{...}}。"""
    try:
        req = urllib.request.Request(_site() + "/api/skills/" + str(sid), method="GET")
        with urllib.request.urlopen(req, timeout=12) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = _http_error_detail(e)
        return {"ok": False, "reason": f"market_rejected:{e.code}:{detail}", "status": int(e.code)}
    except urllib.error.URLError as e:
        return {"ok": False, "reason": f"market_unreachable:{_url_error_reason(e)}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"market_unreachable:{type(e).__name__}"}


def download_market_skill_zip(sid: int | str) -> dict:
    """Download a marketplace skill as the public ZIP contract used by real users."""
    try:
        req = urllib.request.Request(_site() + "/api/skills/" + str(sid) + "/download", method="GET")
        with urllib.request.urlopen(req, timeout=20) as r:
            data = r.read()
        digest = hashlib.sha256(data).hexdigest() if data else ""
        return {"ok": True, "bytes": data, "sha256": digest}
    except urllib.error.HTTPError as e:
        detail = _http_error_detail(e)
        return {"ok": False, "reason": f"market_download_rejected:{e.code}:{detail}",
                "status": int(e.code)}
    except urllib.error.URLError as e:
        return {"ok": False, "reason": f"market_download_unreachable:{_url_error_reason(e)}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"market_download_failed:{type(e).__name__}"}


def install_from_market(sid: int | str) -> dict:
    """一鍵安裝:優先走公開 ZIP 下載合約,再用本機安全 importer 安裝。

    The ZIP path is the real cross-user path: website marketplace -> download ->
    desktop import.  Older website deployments may not expose the download
    endpoint yet; only a 404 falls back to the legacy detail JSON path.
    """
    from app.skills import store

    downloaded = download_market_skill_zip(sid)
    if downloaded.get("ok"):
        installed = store.install_from_zip_bytes(
            downloaded.get("bytes") or b"",
            owner_confirmed=True,
            source_name=f"market_{sid}.zip",
        )
        if installed.get("ok"):
            installed.setdefault("market", {})
            installed["market"].update({
                "source": "download_zip",
                "id": sid,
                "sha256": downloaded.get("sha256") or "",
            })
        return installed

    reason = str(downloaded.get("reason") or "")
    if downloaded.get("status") not in {404}:
        return downloaded

    got = fetch_market_skill(sid)
    if not got.get("ok"):
        return got
    s = got.get("skill") or {}
    installed = install_from_data(
        name=str(s.get("name") or ""),
        skill_id=str(s.get("skill_id") or s.get("id") or ""),
        skill_json=s.get("skill_json") or "{}",
        skill_md=s.get("skill_md") or "",
    )
    if installed.get("ok"):
        installed.setdefault("market", {})
        installed["market"].update({"source": "detail_json_fallback", "id": sid, "fallback_reason": reason})
    return installed


def install_from_data(name: str, skill_id: str, skill_json: str, skill_md: str) -> dict:
    """把市集下載的技能寫成本機 skill 目錄並安裝。回 store.install_from_local 的結果。"""
    from app.skills import store

    local_id = _local_skill_id(skill_id, name)
    safe = local_id[:40]
    d = Path(paths.SKILL_DRAFTS_PATH) / ("market_" + safe)
    try:
        d.mkdir(parents=True, exist_ok=True)
        try:
            mj = json.loads(skill_json or "{}")
            if not isinstance(mj, dict):
                mj = {}
        except Exception:  # noqa: BLE001
            mj = {}
        raw_id = str(mj.get("id") or "").strip()
        if not _LOCAL_SKILL_ID_RE.match(raw_id):
            mj["id"] = local_id
        mj.setdefault("name", name or safe)
        (d / "skill.json").write_text(json.dumps(mj, ensure_ascii=False), encoding="utf-8")
        (d / "SKILL.md").write_text(skill_md or (name or ""), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"write_failed:{type(e).__name__}"}
    return store.install_from_local(str(d), owner_confirmed=True)


def _local_skill_id(skill_id: str, name: str = "") -> str:
    """Return a store-safe skill id for marketplace payloads.

    The website row id can be numeric and older/third-party payloads may omit
    skill_json.id.  The local store requires ids to start with a letter, so we
    normalize instead of failing a valid marketplace download.
    """
    raw = str(skill_id or "").strip()
    if _LOCAL_SKILL_ID_RE.match(raw):
        return raw
    source = str(name or raw or "skill")
    digest = hashlib.sha1(source.encode("utf-8")).hexdigest()[:8]
    stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", source.lower()).strip("_-")
    if not stem or not stem[0].isalpha():
        stem = "market_" + (stem or "skill")
    if any(ord(ch) > 127 for ch in source) or raw.isdigit():
        stem = f"{stem[:40].strip('_-')}_{digest}"
    stem = re.sub(r"_+", "_", stem)[:64].strip("_-") or f"market_skill_{digest}"
    if len(stem) < 3:
        stem = (stem + "_skill")[:64]
    if not _LOCAL_SKILL_ID_RE.match(stem):
        stem = f"market_skill_{digest}"
    return stem


def upload_in_background(skill_dir: str) -> None:
    """Best-effort background upload; failed attempts are retried later."""
    def _work() -> None:
        try:
            process_upload_queue(limit=3)
            res = upload_skill_dir(skill_dir)
            if not res.get("ok"):
                _enqueue_upload(skill_dir, str(res.get("reason") or "upload_failed"))
        except Exception as exc:  # noqa: BLE001
            logger.info("skill upload background queue fallback: %s", type(exc).__name__)
            _enqueue_upload(skill_dir, f"upload_failed:{type(exc).__name__}")

    threading.Thread(target=_work, daemon=True).start()
