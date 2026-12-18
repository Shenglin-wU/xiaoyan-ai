"""API-key storage on the local machine. Ported from the legacy keystore, which
had an excellent security posture; only the path resolution is rewired to
``app.paths`` so nothing touches the legacy project.

Public API:
    save_api_key(provider, key) -> None
    get_api_key(provider) -> str | None     # internal callers only, never via HTTP
    delete_api_key(provider) -> None
    has_api_key(provider) -> bool

Strategy: prefer the OS keyring (Windows Credential Manager / macOS Keychain /
Linux Secret Service). Fall back to a Fernet-encrypted file only when keyring is
unavailable, enforcing that (1) the key and the ciphertext live in different
folders and (2) neither sits in a cloud-sync folder.

Iron rules: keys never go to the DB, never to logs, never to any API response.
``has_api_key`` returns only a bool.
"""

from __future__ import annotations

import json
import os
import stat
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional

from app import paths
from app.logging_setup import get_logger

logger = get_logger("app.security.keystore")

KEYRING_SERVICE = "xiaoyan-ai"

_CLOUD_SYNC_MARKERS = [
    "onedrive", "google drive", "googledrive", "dropbox",
    "icloud drive", "mobile documents", "com~apple~clouddocs",
    "creative cloud files",
]


class KeystoreError(Exception):
    """General keystore error."""


class KeystoreSecurityError(KeystoreError):
    """Keystore safety rule violated (path separation / cloud-sync)."""


class KeystoreCorruptError(KeystoreError):
    """The fallback ciphertext exists but cannot be decrypted or parsed.

    Distinct from an I/O error: this does not heal by retrying. A read reports it
    honestly; a write moves the unreadable file aside and starts a fresh store."""


# The Fernet file is read-modify-written. Two concurrent saves each read the old
# dict and the later write dropped the earlier key (30 of 30 in a stress run), so
# every read-modify-write holds this lock. Process-wide because a reset_backend()
# can leave two backend objects pointing at the same file.
_FILE_LOCK = threading.RLock()


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write via a temp file in the same folder + os.replace, so a crash or a
    concurrent reader never sees a half-written ciphertext or key."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        try:
            os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)  # 0o600
        except (OSError, NotImplementedError):
            pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def detect_cloud_sync(path: Path) -> Optional[str]:
    try:
        resolved = path.expanduser().resolve()
    except Exception:  # noqa: BLE001
        resolved = path
    joined = "/".join(part.lower() for part in resolved.parts)
    for marker in _CLOUD_SYNC_MARKERS:
        if marker in joined:
            return marker
    return None


class FernetFileBackend:
    name = "fernet-file"

    def __init__(self, secrets_path: Path, key_path: Path):
        self.secrets_path = secrets_path.expanduser().resolve()
        self.key_path = key_path.expanduser().resolve()
        self._validate_paths()

    def _validate_paths(self) -> None:
        if self.secrets_path.parent == self.key_path.parent:
            raise KeystoreSecurityError(
                "Unsafe fallback: encryption key must not share a folder with secrets.enc."
            )
        for label, p in (("secrets.enc", self.secrets_path), ("encryption key", self.key_path)):
            hit = detect_cloud_sync(p)
            if hit:
                raise KeystoreSecurityError(
                    f"Unsafe fallback: {label} is inside a cloud-sync folder (matched '{hit}')."
                )

    def _load_or_create_key(self) -> bytes:
        from cryptography.fernet import Fernet

        with _FILE_LOCK:
            if self.key_path.exists():
                return self.key_path.read_bytes()
            self.key_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(self.key_path.parent, stat.S_IRWXU)  # 0o700
            except (OSError, NotImplementedError):
                pass
            key = Fernet.generate_key()
            _atomic_write_bytes(self.key_path, key)
            logger.info("Created fallback encryption key (stored apart from ciphertext).")
            return key

    def _fernet(self):
        from cryptography.fernet import Fernet

        return Fernet(self._load_or_create_key())

    def _read_all(self) -> dict:
        with _FILE_LOCK:
            if not self.secrets_path.exists():
                return {}
            try:
                token = self.secrets_path.read_bytes()
            except OSError as exc:
                logger.error("Failed to read fallback ciphertext: %s", type(exc).__name__)
                raise KeystoreError("Fallback ciphertext could not be read.")
            try:
                raw = self._fernet().decrypt(token)
                data = json.loads(raw.decode("utf-8"))
            except Exception as exc:  # noqa: BLE001
                logger.error("Failed to decrypt fallback ciphertext: %s", type(exc).__name__)
                raise KeystoreCorruptError("Fallback ciphertext could not be decrypted.")
            if not isinstance(data, dict):
                raise KeystoreCorruptError("Fallback ciphertext is not a key table.")
            return data

    def _quarantine_corrupt(self) -> Optional[Path]:
        """Move an undecryptable ciphertext aside (still encrypted, never decoded)
        so the store can start fresh. Without this, one bad file made every later
        save raise KeystoreError forever."""
        target = self.secrets_path.with_name(
            f"{self.secrets_path.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}")
        n = 1
        while target.exists():
            target = target.with_name(f"{target.name}-{n}")
            n += 1
        try:
            os.replace(self.secrets_path, target)
        except OSError as exc:
            logger.error("Could not move the unreadable keystore aside: %s", type(exc).__name__)
            raise KeystoreError("Fallback ciphertext is unreadable and could not be moved aside.")
        logger.error(
            "Keystore file could not be decrypted (wrong or missing encryption key). "
            "Moved it aside to %s and started a fresh store; saved API keys must be "
            "entered again.", target.name)
        return target

    def _read_for_write(self) -> dict:
        try:
            return self._read_all()
        except KeystoreCorruptError:
            self._quarantine_corrupt()
            return {}

    def _write_all(self, data: dict) -> None:
        with _FILE_LOCK:
            token = self._fernet().encrypt(json.dumps(data).encode("utf-8"))
            _atomic_write_bytes(self.secrets_path, token)

    def save(self, provider: str, key: str) -> None:
        with _FILE_LOCK:
            data = self._read_for_write()
            data[provider] = key
            self._write_all(data)

    def get(self, provider: str) -> Optional[str]:
        return self._read_all().get(provider)

    def delete(self, provider: str) -> None:
        with _FILE_LOCK:
            data = self._read_for_write()
            if provider in data:
                del data[provider]
                self._write_all(data)

    def has(self, provider: str) -> bool:
        return provider in self._read_all()


class KeyringBackend:
    name = "os-keyring"

    @staticmethod
    def _username(provider: str) -> str:
        return f"{provider}_api_key"

    def save(self, provider: str, key: str) -> None:
        import keyring

        keyring.set_password(KEYRING_SERVICE, self._username(provider), key)

    def get(self, provider: str) -> Optional[str]:
        import keyring

        return keyring.get_password(KEYRING_SERVICE, self._username(provider))

    def delete(self, provider: str) -> None:
        import keyring

        try:
            keyring.delete_password(KEYRING_SERVICE, self._username(provider))
        except Exception:  # noqa: BLE001
            pass

    def has(self, provider: str) -> bool:
        return self.get(provider) is not None


def _keyring_available() -> bool:
    if os.environ.get("XIAOYAN_FORCE_FERNET") == "1":
        return False
    try:
        import keyring
        from keyring.backends import fail

        return not isinstance(keyring.get_keyring(), fail.Keyring)
    except Exception:  # noqa: BLE001
        return False


def _default_fernet_paths() -> tuple[Path, Path]:
    """secrets.enc under SECRETS_ROOT; key in a *different* sibling folder."""
    secrets_path = Path(
        os.environ.get("XIAOYAN_SECRETS_PATH", str(paths.SECRETS_ROOT / "secrets.enc"))
    )
    default_key_dir = paths.DATA_ROOT / "secrets_keys"
    key_path = Path(
        os.environ.get("XIAOYAN_FERNET_KEY_PATH", str(default_key_dir / "fernet.key"))
    )
    return secrets_path, key_path


_backend = None


def get_backend():
    global _backend
    if _backend is not None:
        return _backend
    if _keyring_available():
        _backend = KeyringBackend()
        logger.info("Keystore backend: OS keyring.")
    else:
        secrets_path, key_path = _default_fernet_paths()
        _backend = FernetFileBackend(secrets_path, key_path)
        logger.info("OS keyring unavailable; using Fernet file fallback.")
    return _backend


def reset_backend() -> None:
    global _backend, _APP_SECRET_FALLBACK
    _backend = None
    with _APP_SECRET_LOCK:
        _APP_SECRET_FALLBACK = None


def save_api_key(provider: str, key: str) -> None:
    if not key or not key.strip():
        raise KeystoreError("API key must not be empty.")
    get_backend().save(provider, key.strip())
    logger.info("Saved API key for provider=%s (backend: %s).", provider, get_backend().name)


def get_api_key(provider: str) -> Optional[str]:
    """Internal callers only. Never exposed over HTTP."""
    return get_backend().get(provider)


def delete_api_key(provider: str) -> None:
    get_backend().delete(provider)
    logger.info("Deleted API key for provider=%s.", provider)


def has_api_key(provider: str) -> bool:
    return bool(get_backend().has(provider))


_APP_SECRET_NAME = "__app_signing_secret__"
_APP_SECRET_LOCK = threading.Lock()
# The unpersisted secret, once one had to be made. The old code returned a NEW
# random value on every call when the backend could not persist it, so a token
# signed a moment ago failed bad_signature on the very next check.
_APP_SECRET_FALLBACK: Optional[str] = None


def get_or_create_app_secret() -> str:
    """Persistent high-entropy secret for signing LOCAL tokens (mobile session,
    artifact download). Stored in the SAME secure backend as API keys (OS keyring or
    the encrypted Fernet file), created once. NOT derived from a guessable path — so a
    known install path can no longer forge tokens.

    If the backend can neither read nor keep it, one process-lifetime secret is
    made and reused, so tokens stay valid until restart (logged once)."""
    import secrets as _secrets

    global _APP_SECRET_FALLBACK
    with _APP_SECRET_LOCK:
        if _APP_SECRET_FALLBACK is not None:
            return _APP_SECRET_FALLBACK
        try:
            existing = get_backend().get(_APP_SECRET_NAME)
            if existing and len(existing) >= 32:
                return existing
        except Exception as exc:  # noqa: BLE001
            logger.warning("App signing secret could not be read (%s).", type(exc).__name__)
        val = _secrets.token_hex(32)
        try:
            get_backend().save(_APP_SECRET_NAME, val)
            return val
        except Exception as exc:  # noqa: BLE001
            _APP_SECRET_FALLBACK = val
            logger.warning(
                "App signing secret could not be saved (%s); using a per-process secret. "
                "Phone sessions and download links will need renewing after a restart.",
                type(exc).__name__)
            return val
