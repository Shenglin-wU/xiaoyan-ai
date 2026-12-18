"""Consent-based, privacy-minimized production problem reports.

Reports are never uploaded implicitly.  This module builds a small structured
payload, strips identity/content twice locally, and keeps failed uploads in a
queue that requires a fresh confirmation after connectivity returns.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import platform
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from app import RELEASE_VERSION, paths


SCHEMA_VERSION = 1
MAX_DESCRIPTION = 1200
MAX_REPORT_BYTES = 96_000
REPORT_DIR = paths.DATA_ROOT / "problem_reports"
QUEUE_DIR = REPORT_DIR / "pending"
INSTALLATION_ID_FILE = REPORT_DIR / "anonymous_installation_id"
RUN_STATE_FILE = REPORT_DIR / "run_state.json"
LAST_CRASH_FILE = REPORT_DIR / "last_crash.json"

_EMAIL_RE = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_URL_RE = re.compile(r"https?://[^\s<>\"']+")
_WIN_PATH_RE = re.compile(r"(?i)(?:[A-Z]:\\|\\\\)[^\r\n<>\"|?*]+")
_HOME_RE = re.compile(r"(?i)(?:/Users|/home)/[^/\s]+(?:/[^\s<>\"']*)?")
_SECRET_RE = re.compile(
    r"(?i)\b(?:bearer\s+)?(?:re_|sk-|AIza|AQ\.)[A-Za-z0-9_./+=-]{12,}\b"
)
_DROP_KEYS = {
    "authorization", "token", "access_token", "refresh_token", "password",
    "secret", "cookie", "cookies", "email", "user_email", "account",
    "conversation", "conversations", "transcript", "transcripts", "prompt",
    "messages", "message", "body", "document", "documents", "clipboard",
    "browser_history", "history", "logs", "local_path", "data_root",
    "logs_path", "query", "url_query",
    "device_id", "device_name", "hostname", "computer_name", "computername",
    "username", "user_name", "ssid", "window_title", "tab_title", "profile_name",
}
_REPORT_ID_RE = re.compile(r"^rpt-[a-f0-9]{32}$")


def _ensure_dirs() -> None:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    QUEUE_DIR.mkdir(parents=True, exist_ok=True)


def _atomic_write(path: Path, content: str, *, encoding: str = "utf-8") -> None:
    """Replace small state files atomically so power loss cannot leave partial JSON."""
    from app.files import atomic

    atomic.write_text(path, content, encoding=encoding)


def anonymous_installation_id() -> str:
    """Return a random installation id unrelated to hardware or account data."""
    _ensure_dirs()
    try:
        value = INSTALLATION_ID_FILE.read_text(encoding="ascii").strip()
        if re.fullmatch(r"xy-[a-f0-9]{32}", value):
            return value
    except Exception:  # noqa: BLE001
        pass
    value = "xy-" + secrets.token_hex(16)
    _atomic_write(INSTALLATION_ID_FILE, value, encoding="ascii")
    return value


def scrub_text(value: str) -> str:
    """Remove identity, secrets, URL parameters, and full local paths."""
    text = str(value or "")[:4000]
    text = _EMAIL_RE.sub("[email removed]", text)
    text = _SECRET_RE.sub("[secret removed]", text)
    for identifier in {
        os.environ.get("USERNAME", ""), os.environ.get("USER", ""),
        os.environ.get("COMPUTERNAME", ""), platform.node(),
    }:
        identifier = str(identifier or "").strip()
        if len(identifier) >= 3:
            text = re.sub(re.escape(identifier), "[local identity removed]", text,
                          flags=re.IGNORECASE)

    def clean_url(match: re.Match[str]) -> str:
        try:
            parsed = urllib.parse.urlsplit(match.group(0))
            path = parsed.path.rstrip("/")
            return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))
        except Exception:  # noqa: BLE001
            return "[url removed]"

    safe_urls: list[str] = []

    def hold_url(match: re.Match[str]) -> str:
        safe_urls.append(clean_url(match))
        return f"<SAFE_URL_{len(safe_urls) - 1}>"

    text = _URL_RE.sub(hold_url, text)
    text = _WIN_PATH_RE.sub("[local path removed]", text)
    text = _HOME_RE.sub("[local path removed]", text)
    for index, safe_url in enumerate(safe_urls):
        text = text.replace(f"<SAFE_URL_{index}>", safe_url)
    return text


def sanitize(value: Any, *, key: str = "", depth: int = 0) -> Any:
    """Defense-in-depth sanitizer shared by preview, queue, and upload."""
    if depth > 8:
        return "[nested data removed]"
    normalized_key = key.lower().strip()
    if normalized_key in _DROP_KEYS or any(
        marker in normalized_key for marker in ("password", "token", "secret", "cookie")
    ):
        return None
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, list):
        return [sanitize(item, depth=depth + 1) for item in value[:100]]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for child_key, child_value in list(value.items())[:120]:
            safe = sanitize(child_value, key=str(child_key), depth=depth + 1)
            if safe is not None:
                out[str(child_key)[:80]] = safe
        return out
    return scrub_text(str(value))


def _diagnostic_snapshot() -> dict[str, Any]:
    from app.runtime import diagnostic_bundle, startup_diagnostics, upgrade_guard
    from app.voice import latency_metrics

    full = diagnostic_bundle.build_payload()
    return {
        "startup": startup_diagnostics.run(),
        "network": full.get("network", {}),
        "voice": full.get("voice", {}),
        "voice_latency": latency_metrics.summary(),
        "voice_latency_events": latency_metrics.events(200),
        "tts": full.get("tts", {}),
        "update": full.get("update", {}),
        "update_preservation": upgrade_guard.verify_after_update(),
    }


def _os_label() -> str:
    system = platform.system()
    if system != "Windows":
        return f"{system} {platform.release()}".strip()
    try:
        build = int((platform.version().split(".") + ["0"] * 3)[2])
        return "Windows 11" if build >= 22000 else "Windows 10"
    except (TypeError, ValueError, IndexError):
        return "Windows"


def prepare_report(category: str, description: str = "", *, crash: bool = False) -> dict[str, Any]:
    allowed = {"install", "login", "stt", "tts", "task", "update", "crash", "other"}
    category = category if category in allowed else "other"
    report = {
        "schema_version": SCHEMA_VERSION,
        "report_id": "rpt-" + uuid.uuid4().hex,
        "installation_id": anonymous_installation_id(),
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "category": "crash" if crash else category,
        "description": scrub_text(description.strip()[:MAX_DESCRIPTION]),
        "app": {"version": RELEASE_VERSION},
        "system": {
            "os": platform.system(),
            "os_label": _os_label(),
            "os_release": platform.release(),
            "os_version": platform.version(),
            "architecture": platform.machine(),
        },
        "diagnostics": _diagnostic_snapshot(),
        "consent": {"previewed": True, "explicit": False},
    }
    if crash:
        report["diagnostics"]["previous_crash"] = last_crash_summary()
    return sanitize(report)


def transmission_payload(report: dict[str, Any]) -> dict[str, Any]:
    """Build the exact JSON body used by upload, excluding local queue bookkeeping."""
    source = {
        key: value for key, value in dict(report or {}).items()
        if key not in {"_queue_path", "queue"}
    }
    safe = sanitize(source)
    safe["consent"] = {"previewed": True, "explicit": True}
    return safe

def preview_summary(report: dict[str, Any]) -> list[str]:
    """Readable Traditional Chinese summary shown before explicit upload consent."""
    latency = ((report.get("diagnostics") or {}).get("voice_latency") or {})
    return [
        f"問題類型：{report.get('category', 'other')}",
        f"小言版本：{(report.get('app') or {}).get('version', '')}",
        f"系統版本：{(report.get('system') or {}).get('os', '')} "
        f"{(report.get('system') or {}).get('os_release', '')}",
        f"匿名安裝 ID：{report.get('installation_id', '')}",
        f"語音辨識樣本：{latency.get('recognition_count', 0)}，失敗率："
        f"{latency.get('recognition_failure_rate', 0)}",
        "會傳送：版本、系統、安裝/登入/語音/STT/TTS/更新狀態、延遲統計與錯誤類型。",
        "不會傳送：對話內容、Email、Token、Cookie、API key、完整本機路徑、完整網址參數或私人文件內容。",
    ]


def preview_text(report: dict[str, Any]) -> str:
    """Show both a readable summary and the exact sanitized report payload."""
    summary = "\n".join(preview_summary(report))
    body = json.dumps(transmission_payload(report), ensure_ascii=False, indent=2)
    return summary + "\n\n以下是即將送出的已清理資料：\n" + body


def queue_report(report: dict[str, Any], *, reason: str = "offline") -> Path:
    _ensure_dirs()
    safe = sanitize(report)
    safe["consent"] = {"previewed": True, "explicit": False}
    safe["queue"] = {
        "reason": scrub_text(reason)[:120],
        "needs_reconfirmation": True,
        "queued_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    report_id = str(safe.get("report_id") or "")
    if not _REPORT_ID_RE.fullmatch(report_id):
        raise ValueError("invalid_report_id")
    path = QUEUE_DIR / f"{report_id}.json"
    _atomic_write(path, json.dumps(safe, ensure_ascii=False, indent=2))
    return path


def pending_reports() -> list[dict[str, Any]]:
    _ensure_dirs()
    reports = []
    for path in sorted(QUEUE_DIR.glob("rpt-*.json")):
        try:
            data = sanitize(json.loads(path.read_text(encoding="utf-8")))
            if not isinstance(data, dict) or not _REPORT_ID_RE.fullmatch(str(data.get("report_id") or "")):
                continue
            data["consent"] = {"previewed": True, "explicit": False}
            data.setdefault("queue", {})["needs_reconfirmation"] = True
            data["_queue_path"] = str(path)
            reports.append(data)
        except Exception:  # noqa: BLE001
            continue
    return reports


def delete_queued(report: dict[str, Any]) -> None:
    report_id = str((report or {}).get("report_id") or "")
    if not _REPORT_ID_RE.fullmatch(report_id):
        return
    try:
        (QUEUE_DIR / f"{report_id}.json").unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


def _upload_url() -> str:
    from app.orb import auth
    return auth.SITE.rstrip("/") + "/api/desktop/problem-reports"


def upload_report(report: dict[str, Any], *, token: str, timeout: float = 12.0) -> dict[str, Any]:
    if not token:
        return {"ok": False, "reason": "not_logged_in", "retryable": False}
    safe = transmission_payload(report)
    encoded = json.dumps(safe, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_REPORT_BYTES:
        return {"ok": False, "reason": "report_too_large", "retryable": False}
    request = urllib.request.Request(
        _upload_url(), data=encoded, method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return payload if isinstance(payload, dict) else {"ok": False, "reason": "bad_response"}
    except urllib.error.HTTPError as exc:
        return {"ok": False, "reason": f"http_{exc.code}", "retryable": exc.code >= 500}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"ok": False, "reason": type(exc).__name__, "retryable": True}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": type(exc).__name__, "retryable": False}


def site_reachable(timeout: float = 3.0) -> bool:
    try:
        request = urllib.request.Request(_upload_url(), method="OPTIONS")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(getattr(response, "status", 0) or 0) < 500
    except urllib.error.HTTPError as exc:
        return exc.code in {400, 401, 403, 405}
    except Exception:  # noqa: BLE001
        return False


def begin_run() -> bool:
    """Mark this run active and return whether the previous run was unclean."""
    _ensure_dirs()
    previous_crash = False
    try:
        previous = json.loads(RUN_STATE_FILE.read_text(encoding="utf-8"))
        previous_crash = bool(previous.get("active") and not previous.get("clean_shutdown"))
        if previous_crash:
            _atomic_write(LAST_CRASH_FILE, json.dumps(sanitize(previous), ensure_ascii=False))
    except Exception:  # noqa: BLE001
        pass
    state = {
        "active": True,
        "clean_shutdown": False,
        "started_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "pid": os.getpid(),
    }
    _atomic_write(RUN_STATE_FILE, json.dumps(state))
    return previous_crash


def record_crash(error: BaseException | None = None) -> None:
    """Persist only a sanitized exception type/message, never a traceback or memory dump."""
    _ensure_dirs()
    try:
        state = json.loads(RUN_STATE_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        state = {"active": True, "clean_shutdown": False}
    if error is not None:
        state["last_error_type"] = type(error).__name__
        state["last_error_message"] = scrub_text(str(error))[:300]
    state["error_recorded_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    _atomic_write(RUN_STATE_FILE, json.dumps(sanitize(state), ensure_ascii=False))


def last_crash_summary() -> dict[str, Any]:
    try:
        data = json.loads(LAST_CRASH_FILE.read_text(encoding="utf-8"))
        return sanitize({
            "started_at": data.get("started_at", ""),
            "error_recorded_at": data.get("error_recorded_at", ""),
            "error_type": data.get("last_error_type", ""),
            "error_message": data.get("last_error_message", ""),
        })
    except Exception:  # noqa: BLE001
        return {"available": False}


def mark_clean_shutdown() -> None:
    _ensure_dirs()
    state = {
        "active": False,
        "clean_shutdown": True,
        "closed_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    _atomic_write(RUN_STATE_FILE, json.dumps(state))
