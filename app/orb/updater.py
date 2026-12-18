"""Desktop updater helpers for the Xiaoyan orb.

The orb UI owns confirmation. This module only downloads, verifies, and launches
the installer the user already approved.
"""

from __future__ import annotations

import hashlib
import base64
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


Progress = Callable[[str], None]
UPDATE_PUBLIC_KEY_ENV = "XIAOYAN_UPDATE_PUBLIC_KEY_B64"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_VERSION_PART_RE = re.compile(r"\d+")
_DOWNLOAD_ATTEMPTS = 3

_FRIENDLY_ERRORS = {
    "update_feed_unavailable": "暫時連不上更新服務",
    "missing_download_url": "更新資料缺少下載網址",
    "missing_sha256": "更新資料缺少檔案驗證碼",
    "missing_signed_sha256": "簽章資料缺少檔案驗證碼",
    "invalid_sha256": "更新檔驗證碼格式錯誤",
    "sha256_mismatch": "下載檔案未通過完整性驗證",
    "bad_public_key": "更新簽章金鑰無效",
    "bad_manifest_signature": "更新資訊簽章驗證失敗",
    "missing_manifest_signature": "更新資訊缺少簽章",
    "installer_not_found": "找不到已下載的安裝檔",
    "update_state_capture_failed": "無法安全保存目前設定",
    "save_failed": "無法把更新檔存到這台電腦（磁碟空間或資料夾權限）",
    "unexpected_error": "更新程序發生未預期錯誤",
}


def _emit(progress: Progress | None, message: str) -> None:
    if progress:
        progress(message)


def friendly_update_error(reason: str) -> str:
    raw = str(reason or "unknown_error")
    key = raw.split(":", 1)[0]
    if key == "download_failed":
        return "更新檔下載失敗，請確認網路後重試"
    if key == "launch_failed":
        return "安裝程式無法啟動"
    if key == "check_failed":
        return "更新檢查暫時失敗"
    return _FRIENDLY_ERRORS.get(key, "更新程序發生未預期錯誤")


def _download_url(info: dict) -> str:
    return str(info.get("installer_url") or info.get("download_url") or "").strip()


def version_key(value: str) -> tuple[int, int, int, int]:
    """Return a comparable numeric key for release versions.

    The updater must compare 0.0.10 as newer than 0.0.9. A plain string compare
    cannot do that reliably, and old release metadata may include a leading "v".
    """
    parts = [int(p) for p in _VERSION_PART_RE.findall(str(value or ""))[:4]]
    if not parts:
        return (0, 0, 0, 0)
    return tuple((parts + [0, 0, 0, 0])[:4])


def is_newer_version(latest: str, current: str) -> bool:
    latest_key = version_key(latest)
    current_key = version_key(current)
    if latest_key == (0, 0, 0, 0):
        return False
    return latest_key > current_key


def verify_manifest(info: dict, public_key_b64: str | None = None) -> dict:
    """Verify a signed update manifest when a public key is configured.

    If no public key is configured, return ok with enforced=False so development
    builds can still use SHA256-only updates. Production should set the public key.
    """
    public_key_b64 = (public_key_b64 if public_key_b64 is not None
                      else os.environ.get(UPDATE_PUBLIC_KEY_ENV, "")).strip()
    if not public_key_b64:
        return {"ok": True, "enforced": False, "reason": "no_public_key_configured"}
    manifest = info.get("manifest") or {}
    sig = str(info.get("signature") or "").strip()
    if not manifest or not sig:
        return {"ok": False, "enforced": True, "reason": "missing_manifest_signature"}
    try:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64, validate=True))
    except Exception:  # noqa: BLE001
        return {"ok": False, "enforced": True, "reason": "bad_public_key"}
    try:
        body = json.dumps(manifest, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":")).encode()
        key.verify(base64.b64decode(sig, validate=True), body)
        return {"ok": True, "enforced": True, "manifest": manifest}
    except Exception:  # noqa: BLE001
        return {"ok": False, "enforced": True, "reason": "bad_manifest_signature"}


def _trusted_update_info(info: dict) -> tuple[dict, dict]:
    sig = verify_manifest(info)
    if not sig.get("ok"):
        return {}, sig
    if sig.get("enforced"):
        return dict(sig.get("manifest") or {}), sig
    return info, sig


def installer_filename(info: dict) -> str:
    url = _download_url(info)
    parsed = urllib.parse.urlparse(url)
    raw_name = os.path.basename(parsed.path) or "XiaoyanAI-Setup.exe"
    name = _SAFE_FILENAME_RE.sub("", raw_name)
    if not name.lower().endswith(".exe"):
        name = "XiaoyanAI-Setup.exe"
    version = "".join(ch for ch in str(info.get("version") or "") if ch.isalnum() or ch in "._-")
    if version and name.lower() == "xiaoyanai-setup.exe":
        return f"XiaoyanAI-Setup-{version}.exe"
    return name


def _normalize_sha256(value: str) -> tuple[str, str]:
    expected = (value or "").strip().lower()
    if expected and not _SHA256_RE.fullmatch(expected):
        return "", "invalid_sha256"
    return expected, ""


def installer_source(info: dict) -> dict:
    """Return trusted installer URL/SHA metadata without downloading."""
    trusted, sig = _trusted_update_info(info)
    if not sig.get("ok"):
        return sig
    url = _download_url(trusted)
    expected, sha_error = _normalize_sha256(str(trusted.get("sha256") or trusted.get("windows_sha256") or ""))
    if not url:
        return {"ok": False, "reason": "missing_download_url"}
    if sha_error:
        return {"ok": False, "reason": sha_error, "enforced": bool(sig.get("enforced"))}
    if sig.get("enforced") and not expected:
        return {"ok": False, "reason": "missing_signed_sha256", "enforced": True}
    if not expected:
        return {"ok": False, "reason": "missing_sha256", "enforced": False}
    return {"ok": True, "url": url, "sha256": expected, "enforced": bool(sig.get("enforced")),
            "filename": installer_filename(trusted)}


def update_plan(info: dict, *, current_version: str = "") -> dict:
    """Build UI-facing update details without downloading or launching anything."""
    trusted, sig = _trusted_update_info(info)
    if not sig.get("ok"):
        return {"ok": False, "can_install": False, "stage": "manifest_rejected",
                "reason": sig.get("reason", "manifest_invalid"),
                "signature_enforced": bool(sig.get("enforced"))}
    src = installer_source(info)
    version = str(trusted.get("version") or info.get("version") or "").strip()
    notes = trusted.get("notes") or trusted.get("release_notes") or ""
    plan = {
        "ok": bool(src.get("ok")),
        "can_install": bool(src.get("ok")),
        "stage": "ready_to_confirm" if src.get("ok") else "not_installable",
        "current_version": current_version,
        "version": version,
        "filename": src.get("filename") or installer_filename(trusted),
        "sha256": src.get("sha256", ""),
        "signature_enforced": bool(src.get("enforced") or sig.get("enforced")),
        "verified_before_download": bool(src.get("sha256")),
        "requires_user_confirmation": True,
        "notes": notes,
        "reason": src.get("reason", ""),
    }
    if current_version and version and not is_newer_version(version, current_version):
        reason = "same_version" if version_key(version) == version_key(current_version) else "older_version"
        plan.update({"can_install": False, "stage": "already_current", "reason": reason})
    return plan


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download_installer(info: dict, dest_dir: str | os.PathLike[str], *,
                       progress: Progress | None = None) -> dict:
    trusted, sig = _trusted_update_info(info)
    if not sig.get("ok"):
        return sig
    url = _download_url(trusted)
    if not url:
        return {"ok": False, "reason": "missing_download_url"}
    expected, sha_error = _normalize_sha256(str(trusted.get("sha256") or trusted.get("windows_sha256") or ""))
    if sha_error:
        return {"ok": False, "reason": sha_error, "enforced": bool(sig.get("enforced"))}
    if sig.get("enforced") and not expected:
        return {"ok": False, "reason": "missing_signed_sha256", "enforced": True}
    dest = Path(dest_dir)
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return {"ok": False, "reason": f"save_failed:{type(e).__name__}"}
    target = dest / installer_filename(trusted)
    tmp = target.with_suffix(target.suffix + ".part")
    last_error = ""
    downloaded = False
    for attempt in range(1, _DOWNLOAD_ATTEMPTS + 1):
        label = "正在下載更新檔..." if attempt == 1 else f"正在重新下載更新檔（第 {attempt} 次）..."
        _emit(progress, label)
        try:
            with urllib.request.urlopen(url, timeout=60) as r, tmp.open("wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                received = 0
                next_percent = 25
                while True:
                    chunk = r.read(1024 * 256)
                    if not chunk:
                        break
                    f.write(chunk)
                    received += len(chunk)
                    if total > 0:
                        percent = min(100, int(received * 100 / total))
                        if percent >= next_percent:
                            _emit(progress, f"更新檔下載 {next_percent}%")
                            next_percent += 25
            if received <= 0:
                raise OSError("empty download")
            downloaded = True
            break
        except Exception as e:  # noqa: BLE001
            last_error = type(e).__name__
            try:
                tmp.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
            if attempt < _DOWNLOAD_ATTEMPTS:
                _emit(progress, "下載連線中斷，我會自動重試。")
    if not downloaded:
        return {"ok": False, "reason": f"download_failed:{last_error or 'unknown'}"}

    try:
        actual = sha256_file(tmp)
    except OSError as e:
        return {"ok": False, "reason": f"save_failed:{type(e).__name__}"}
    if expected and actual.lower() != expected:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass
        return {"ok": False, "reason": "sha256_mismatch", "expected": expected, "actual": actual}

    try:
        tmp.replace(target)
    except OSError as e:
        # The old installer is still open, or the folder is read-only.
        try:
            tmp.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass
        return {"ok": False, "reason": f"save_failed:{type(e).__name__}"}
    _emit(progress, "更新檔已下載並驗證。")
    return {"ok": True, "path": str(target), "sha256": actual, "verified": bool(expected)}


def launch_installer(path: str | os.PathLike[str], *, silent: bool = True) -> dict:
    """Run the verified installer. Silent by default, because the owner already said yes.

    The parameter existed and nothing ever passed it, so 「立即更新」 downloaded the
    file and then handed over an installer wizard to click through - which is not
    updating, it is asking twice. The installer already knows how to do this: it is
    a per-user install (PrivilegesRequired=lowest, under LocalAppData) so there is no
    UAC prompt, and its [Run] entry for an update restarts the new build itself with
    no skipifsilent on it.

    Pass silent=False only to show the wizard deliberately.
    """
    p = Path(path)
    if not p.exists():
        return {"ok": False, "reason": "installer_not_found"}
    try:
        args = [
            str(p),
            "/CLOSEAPPLICATIONS",
            "/RESTARTAPPLICATIONS",
            "/XIAOYANUPDATE=1",
        ]
        if silent:
            # NORESTART: an update to a chat assistant never reboots the machine.
            # SUPPRESSMSGBOXES: nothing may sit waiting behind a hidden window.
            args += ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
        if sys.platform == "win32":
            subprocess.Popen(args, cwd=str(p.parent))  # noqa: S603 - verified user-approved installer
        else:
            subprocess.Popen(args, cwd=str(p.parent))
        return {"ok": True, "launched": True, "path": str(p)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"launch_failed:{type(e).__name__}"}


def download_and_launch(info: dict, dest_dir: str | os.PathLike[str], *,
                        progress: Progress | None = None, silent: bool = True) -> dict:
    dl = download_installer(info, dest_dir, progress=progress)
    if not dl.get("ok"):
        return dl
    try:
        from app import RELEASE_VERSION
        from app.runtime import upgrade_guard

        preserved = upgrade_guard.capture_before_update(
            current_version=RELEASE_VERSION,
            target_version=str(info.get("version") or ""),
        )
        if not preserved.get("ok"):
            return {**dl, "ok": False, "launched": False,
                    "reason": "update_state_capture_failed",
                    "failed_states": preserved.get("failed_states") or []}
    except Exception as exc:  # noqa: BLE001
        return {**dl, "ok": False, "launched": False,
                "reason": f"update_state_capture_failed:{type(exc).__name__}"}
    launched = launch_installer(dl["path"], silent=silent)
    return {**dl, **launched}
